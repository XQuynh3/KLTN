"""CPU-only provider contract tests against pinned upstream Python source.

No native llama library, weights, GPU, inference or external API is used.
The mocks deliberately follow the real API: a chat handler returns a completion
dictionary, not a formatter response. This catches the earlier hidden-inference bug.
"""
from __future__ import annotations
import ast, ctypes, dataclasses, datetime, hashlib, importlib, json, os, sys, tempfile, types, typing, unittest
from pathlib import Path
from unittest.mock import patch

from app.providers import local_gguf
from app.v2.local_experiment import reusable_generation_record, reusable_auto_record
from fastapi import HTTPException

FIXTURES = Path(__file__).parent/'fixtures/local_gguf_v036'


def load_formatter_module():
    import jinja2
    from jinja2.ext import Extension
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    module = types.ModuleType('llama_cpp.llama_chat_format')
    module.__dict__.update({k:v for k,v in vars(typing).items() if not k.startswith('__')})
    module.__dict__.update(dataclasses=dataclasses, datetime=datetime.datetime, json=json,
        jinja2=jinja2, Extension=Extension, ImmutableSandboxedEnvironment=ImmutableSandboxedEnvironment,
        llama=types.SimpleNamespace(StoppingCriteriaList=list),
        chat_formatter_to_chat_completion_handler=lambda fmt: lambda **kw: fmt(messages=kw['messages']))
    nodes = ast.parse((FIXTURES/'llama_chat_format.py').read_text(encoding='utf-8')).body
    selected = [n for n in nodes if isinstance(n,ast.ClassDef) and n.name in {'ChatFormatter','ChatFormatterResponse','Jinja2ChatFormatter'}]
    tree = ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),*selected],type_ignores=[])
    # Register only while defining dataclasses; callers control its later lifetime.
    with patch.dict(sys.modules,{module.__name__:module}):
        exec(compile(ast.fix_missing_locations(tree),'pinned_formatter','exec'),module.__dict__)
    return module


def real_callback_type():
    nodes=ast.parse((FIXTURES/'llama_cpp.py').read_text(encoding='utf-8')).body
    node=next(n for n in nodes if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='llama_log_callback' for t in n.targets))
    namespace={'ctypes':ctypes}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'pinned_callback_type','exec'),namespace)
    return namespace['llama_log_callback']


class LocalAdapterContract(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='gguf_offline_contract_')
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        self.path=self.root/local_gguf.MODEL_FILENAME
        self.path.write_bytes(b'OFFLINE TEST PLACEHOLDER; NOT MODEL WEIGHTS')
        self.callback_type=real_callback_type()
        self.callbacks=[]
        def log_set(callback,user):
            self.assertIsInstance(callback,self.callback_type)
            self.callbacks[:]=[callback]
        backend=types.SimpleNamespace(llama_log_callback=self.callback_type,llama_log_set=log_set)
        case=self
        class TokenModel:
            def token_get_text(self,token):return {1:'<s>',2:'</s>'}[token]
        class Model:
            loads=0
            calls=[]
            def __init__(self,**kwargs):
                type(self).loads+=1
                self._model=TokenModel()
                self.metadata={'tokenizer.chat_template':"{{ bos_token }}{% for m in messages %}{{ '[INST]' + m['content'] + '[/INST]' }}{% endfor %}"}
                # Real chat handlers return a generation dictionary.
                self.chat_handler=lambda **kw:self.create_chat_completion(**kw)
                self.chat_format='fixture'
                case.callbacks[0](4,b'fixture: offloaded 41/41 layers to GPU\n',None)
            def token_eos(self):return 2
            def token_bos(self):return 1
            def tokenize(self,data,**kwargs):
                return list(range(9000)) if b'OVERFLOW_FIXTURE' in data else list(range(max(1,len(data)//4)))
            def reset(self):pass
            def create_chat_completion(self,**kwargs):
                self.calls.append(kwargs)
                raw=json.dumps({'summary':'United Kingdom.','claims':[{'text':'United Kingdom','supporting_refs':['fixture-view']}]} ) if 'schema' in kwargs.get('response_format',{}) else '{}'
                return {'choices':[{'message':{'content':raw},'finish_reason':'stop'}],
                    'usage':{'prompt_tokens':10,'completion_tokens':10,'total_tokens':20}}
        self.Model=Model
        fake=types.ModuleType('llama_cpp');fake.__path__=[]
        fake.llama_cpp=backend;fake.Llama=Model
        fake.llama_supports_gpu_offload=lambda:True
        fake.llama_print_system_info=lambda:b'OFFLINE MOCK, no CUDA executed'
        self.fake=fake
        formatter=load_formatter_module()
        self.stack=[]
        def start(context):
            value=context.start();self.stack.append(context);return value
        self.addCleanup(lambda:[c.stop() for c in reversed(self.stack)])
        start(patch.dict(sys.modules,{'llama_cpp':fake,'llama_cpp.llama_chat_format':formatter}))
        start(patch.dict(os.environ,{'LOCAL_GGUF_MODEL_PATH':str(self.path),
            'LOCAL_GGUF_REVISION':local_gguf.MODEL_REVISION,'LOCAL_GGUF_SHA256':local_gguf.MODEL_SHA256,
            'LOCAL_GGUF_CONTEXT':'8192','LOCAL_GGUF_SEED':'0','LOCAL_GGUF_LOAD_LOG_PATH':str(self.root/'load.log'),
            'GENERATION_MAX_OUTPUT_TOKENS':'700','GENERATION_TEMPERATURE':'0',
            'LOCAL_PLANNER_MAX_OUTPUT_TOKENS':'512','LOCAL_PLANNER_TEMPERATURE':'0',
            'GENERATION_PROVIDER':'local_gguf','AUTO_EVALUATOR_PROVIDER':'local_gguf',
            'AUTO_EVALUATOR_MAX_OUTPUT_TOKENS':'2400'}))

        start(patch.object(local_gguf,'_runtime',None))
        start(patch.object(local_gguf,'_runtime_signature',None))
        start(patch.object(local_gguf,'_sha256',return_value=local_gguf.MODEL_SHA256))
        start(patch.object(local_gguf,'_gpu_memory_mib',side_effect=[3,9161]))
        start(patch.object(local_gguf.importlib.metadata,'version',return_value='0.3.36'))

    def test_registry_and_auto_configuration_choose_local(self):
        from app.providers.registry import get_provider
        from app.v2.auto_evaluation import _evaluator_config
        self.assertIsInstance(get_provider(),local_gguf.LocalGGUFProvider)
        config=_evaluator_config()
        self.assertEqual(config['provider'],'local_gguf')
        self.assertEqual(config['model'],local_gguf.MODEL_ID)

    def test_token_count_is_render_only(self):
        runtime=local_gguf._load_runtime()
        result=local_gguf._chat_format(runtime,[{'role':'user','content':'Hello tháng 3'}])
        self.assertEqual(result.prompt,'<s>[INST]Hello tháng 3[/INST]')
        self.assertEqual(self.Model.calls,[])
        self.assertIn('chat_formatter',runtime)

    def test_writer_planner_and_two_auto_stages_share_one_runtime(self):
        provider=local_gguf.LocalGGUFProvider()
        for prompt in ['fixture B1','fixture B2','fixture B3 final writer']:
            self.assertEqual(provider.generate(prompt,{}).claims[0]['text'],'United Kingdom')
        provider.generate_planner('fixture B3 planner')
        for prompt in ['fixture extraction','fixture judgment']:
            provider.generate_evaluator(prompt,{'temperature':0,'max_output_tokens':2400,'version':'fixture'})
        self.assertEqual(self.Model.loads,1)
        self.assertEqual(len(self.Model.calls),6)
        self.assertEqual([c['max_tokens'] for c in self.Model.calls],[700,700,700,512,2400,2400])
        self.assertTrue(all(c['temperature']==0 for c in self.Model.calls))
        self.assertIn('offloaded 41/41', (self.root/'load.log').read_text())

    def test_context_overflow_causes_zero_inference_calls(self):
        with self.assertRaises(HTTPException) as caught:
            local_gguf.LocalGGUFProvider().generate('OVERFLOW_FIXTURE',{})
        self.assertEqual(caught.exception.status_code,413)
        self.assertEqual(caught.exception.detail['code'],'LOCAL_CONTEXT_LIMIT_EXCEEDED')
        self.assertEqual(self.Model.calls,[])

    def test_runtime_failure_never_calls_a_paid_provider(self):
        with patch.object(local_gguf,'_load_runtime',side_effect=RuntimeError('fixture CUDA unavailable')):
            with self.assertRaises(HTTPException) as caught:
                local_gguf.LocalGGUFProvider().generate('fixture',{})
        self.assertEqual(caught.exception.detail['code'],'LOCAL_GGUF_RUNTIME_LOAD_FAILED')
        self.assertEqual(self.Model.calls,[])

    def test_callback_cleanup_uses_the_real_api_type(self):
        local_gguf._load_runtime()
        null=self.callback_type()
        self.fake.llama_cpp.llama_log_set(null,None)
        self.assertFalse(bool(self.callbacks[0]))


class ResumeContract(unittest.TestCase):
    def test_generation_resume_rejects_wrong_identity_or_partial(self):
        expected={'identity_hash':'fixture','snapshot_id':'snap','snapshot_hash':'hash','method':'B3',
            'provider':'local_gguf','model':'model','prompt_version':'prompt','answer_contract_version':'contract',
            'planner_prompt_version':'planner','generation_config':{'context_size':8192,'model_sha256':'weights'}}
        checkpoint={'status':'completed','identity_hash':'fixture','run_id':'run'}
        run={'status':'completed','run_id':'run','snapshot_id':'snap','source_snapshot_hash':'hash',
            'method':'B3','provider':'local_gguf','model':'model','prompt_version':'prompt',
            'method_manifest':{'answer_contract_version':'contract','planner_prompt_version':'planner'},
            'generation_config':{'context_size':8192,'model_sha256':'weights'}}
        self.assertTrue(reusable_generation_record(checkpoint,run,expected))
        for key,value in [('status','partial'),('model','other'),('source_snapshot_hash','other')]:
            with self.subTest(key=key):self.assertFalse(reusable_generation_record(checkpoint,{**run,key:value},expected))
        self.assertFalse(reusable_generation_record(checkpoint,{**run,'generation_config':{'context_size':4096,'model_sha256':'weights'}},expected))

    def test_auto_resume_rejects_another_reference_or_scorer(self):
        expected={'identity_hash':'fixture','run_id':'run','reference_hash':'ref','model':'model','model_sha256':'weights',
            'auto_report_version':'report-v1','evaluator_versions':{'extraction_prompt':'extract-v1'},'scorer_version':'score-v1',
            'provider_config':{'max_output_tokens':2400,'temperature':0}}
        log={'provider':'local_gguf','model':'model','provider_config':{'model_sha256':'weights','max_output_tokens':2400,'temperature':0}}
        report={'evaluation_id':'eval','execution_status':'completed','run_id':'run','reference_identity':{'reference_hash':'ref'},
            'auto_evaluation_version':'report-v1','evaluator_versions':{'extraction_prompt':'extract-v1'},'score':{'scorer_version':'score-v1'},
            'evaluator_log':log,'auto_judgment_log':log}
        checkpoint={'status':'completed','identity_hash':'fixture','evaluation_id':'eval'}
        self.assertTrue(reusable_auto_record(checkpoint,report,expected))
        self.assertFalse(reusable_auto_record(checkpoint,{**report,'reference_identity':{'reference_hash':'other'}},expected))
        self.assertFalse(reusable_auto_record(checkpoint,{**report,'score':{'scorer_version':'other'}},expected))
        self.assertFalse(reusable_auto_record(checkpoint,{**report,'execution_status':'partial'},expected))


if __name__=='__main__':unittest.main(verbosity=2)

