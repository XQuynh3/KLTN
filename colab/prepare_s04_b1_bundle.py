"""Build a minimal, offline Colab bundle from the project's production B1 path."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
ISOLATED = BACKEND / "runtime_data" / "writer_contract_smokes" / "writer_contract_smoke_20261128T090531Z_fd0776a7"
OUT = ROOT / "colab" / "s04_ministral3_b1"
SNAPSHOT_ID = "snap_cc72cdfc3fad41dc"
DATASET_ID = "dataset_d13bef9e256b4656"
MODEL_REPO = "mistralai/Ministral-3-14B-Instruct-2512-GGUF"
MODEL_REVISION = "74fac473c43357d7fb2671713608183cc72496d0"
MODEL_FILE = "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
MODEL_SHA256 = "824e0f3373e69b84f2cae46fdcb9bd1ebc6ab3bfc7acc125d818b7b8178cc613"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def extracted_source() -> str:
    """Extract the production prompt/binder/parser AST nodes without rewriting them."""
    paths = [BACKEND / "app" / "v2" / "generation.py", BACKEND / "app" / "providers" / "provider_a.py"]
    wanted = {
        paths[0]: {"PROMPT_VERSION", "ANSWER_CONTRACT_VERSION", "INSTRUCTION", "build_writer_prompt", "visible_refs", "_bind_claim_proposals"},
        paths[1]: {"_OutputContractError", "SUMMARY_RESPONSE_SCHEMA", "_completion_text", "_parse_summary"},
    }
    pieces = ["import json\nimport re\nfrom typing import Any\n"]
    for path in paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        selected = [node for node in tree.body if getattr(node, "name", None) in wanted[path]
                    or isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in wanted[path] for t in node.targets)]
        found = set()
        for node in selected:
            if isinstance(node, ast.Assign):
                found.update(t.id for t in node.targets if isinstance(t, ast.Name))
            else:
                found.add(node.name)
            pieces.append(ast.get_source_segment(source, node) + "\n")
        missing = wanted[path] - found
        if missing:
            raise RuntimeError(f"Failed to extract production source nodes from {path}: {sorted(missing)}")
    return "\n".join(pieces)


def make_notebook() -> dict:
    cells = []

    def md(s):
        cells.append({"cell_type": "markdown", "metadata": {}, "source": s.splitlines(True)})

    def code(s):
        cells.append({"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": s.splitlines(True)})

    md("""# Ministral 3 14B Instruct 2512 — S04 B1 Colab smoke

Local GGUF inference only. This notebook executes one short runtime check and exactly one B1 generation request; it does not call any paid LLM API, evaluator, B2/B3, or expose an endpoint/tunnel. Run top-to-bottom once. If a preflight/load/generation step fails, the error is saved and there is no retry. The bundle contains S04's frozen generation input and extracted production prompt/parser/binder code, not Human labels, evaluation references, or old outputs.

The expected result is a technical writer-contract observation, not a benchmark result. No claim binding result establishes content correctness.
""")
    md("## 1. Upload and verify the bundle")
    code("""from google.colab import files
uploaded = files.upload()  # Select s04_ministral3_b1_bundle.zip
assert len(uploaded) == 1 and next(iter(uploaded)).endswith("s04_ministral3_b1_bundle.zip"), "Upload only the provided bundle ZIP."
""")
    code("""import hashlib, json, os, platform, shutil, subprocess, sys, time, zipfile
from pathlib import Path

ROOT = Path('/content/s04_ministral3_b1_bundle')
if ROOT.exists():
    raise RuntimeError('Bundle destination already exists. Do not rerun this notebook in the same runtime; keep the first result and inspect its saved error.')
ROOT.mkdir()
zip_name = next(iter(uploaded))
with zipfile.ZipFile(zip_name) as zf:
    names = zf.namelist()
    assert all(not name.startswith('/') and '..' not in Path(name).parts for name in names), 'Unsafe archive path.'
    zf.extractall(ROOT)
manifest = json.loads((ROOT/'bundle_manifest.json').read_text(encoding='utf-8'))
for name, expected in manifest['bundle_sha256'].items():
    actual = hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    assert actual == expected, f'Bundle file hash mismatch: {name}'
assert manifest['case']['scenario_id'] == 'S04' and manifest['case']['snapshot_id'] == 'snap_cc72cdfc3fad41dc'
assert manifest['case']['dataset_id'] == 'dataset_d13bef9e256b4656'
assert manifest['model']['revision'] != 'main' and manifest['model']['sha256']
assert not any(x in names for x in ('.env','human_export.json','reference.json','old_run.json'))
INPUT = json.loads((ROOT/'generation_input.json').read_text(encoding='utf-8'))
snapshot_doc = json.loads((ROOT/'frozen_snapshot.json').read_text(encoding='utf-8'))
dataset_meta = json.loads((ROOT/'dataset_meta.json').read_text(encoding='utf-8'))
snapshot_for_hash = json.loads(json.dumps(snapshot_doc, ensure_ascii=False))
expected_snapshot_hash = snapshot_for_hash['provenance'].pop('snapshot_hash')
actual_snapshot_hash = hashlib.sha256(json.dumps(snapshot_for_hash, sort_keys=True, ensure_ascii=False,
    allow_nan=False, default=str).encode()).hexdigest()
assert actual_snapshot_hash == expected_snapshot_hash == manifest['case']['snapshot_hash'], 'Frozen snapshot hash/identity mismatch.'
assert snapshot_doc['identity']['dataset_id'] == dataset_meta['dataset_id'] == manifest['case']['dataset_id']
assert dataset_meta['sha256'] == snapshot_doc['identity']['dataset_hash'] == manifest['case']['dataset_hash']
assert snapshot_doc['generation_scenario']['question'] == INPUT['question']
assert snapshot_doc['frozen_scope'] == INPUT['scope']
sys.path.insert(0, str(ROOT))
import writer_core
assert INPUT['answer_contract_version'] == writer_core.ANSWER_CONTRACT_VERSION
assert hashlib.sha256(writer_core.build_writer_prompt(INPUT).encode()).hexdigest() == manifest['prompt']['prompt_sha256']
print(json.dumps({'identity': manifest['case'], 'prompt_version': writer_core.PROMPT_VERSION,
                  'contract_version': writer_core.ANSWER_CONTRACT_VERSION,
                  'generation_input_sha256': manifest['generation_input_sha256']}, indent=2))
""")
    md("## 2. Runtime, hardware, and storage preflight")
    code("""def run_readonly(args):
    return subprocess.run(args, text=True, capture_output=True, check=False)

gpu = run_readonly(['nvidia-smi','--query-gpu=name,memory.total,memory.free,driver_version','--format=csv,noheader'])
print('nvidia-smi status:', gpu.returncode)
print(gpu.stdout.strip() or gpu.stderr.strip())
print('Python:', platform.python_version(), platform.platform())
print('RAM (/proc/meminfo):')
mem = Path('/proc/meminfo')
print('\\n'.join(mem.read_text().splitlines()[:5]) if mem.exists() else 'unknown')
print('Disk:', shutil.disk_usage('/content'))
nvcc = run_readonly(['bash','-lc','command -v nvcc && nvcc --version'])
print('CUDA toolkit (nvcc):', nvcc.stdout.strip() or 'not found; nvidia-smi CUDA label is driver capability, not toolkit proof')
assert gpu.returncode == 0, 'No readable NVIDIA GPU; stopping before installing runtime or downloading model.'
py = tuple(sys.version_info[:2])
assert py in {(3,10),(3,11),(3,12)}, f'Pinned CUDA wheel supports Python 3.10–3.12; found {py}. Stop without building/installing another runtime.'
gpu_lines = [x.strip() for x in gpu.stdout.splitlines() if x.strip()]
assert len(gpu_lines) == 1, f'Expected one GPU for this single-device smoke; found {len(gpu_lines)}.'
assert 'T4' in gpu_lines[0], f'Expected the assigned Tesla T4; found {gpu_lines[0]!r}. Stop before model download.'
gpu_free_match = __import__('re').search(r'([0-9]+)[ ]*MiB', gpu_lines[0].split(',')[2])
assert gpu_free_match and int(gpu_free_match.group(1)) >= 12000, f'Need at least 12,000 MiB free VRAM; found {gpu_lines[0]!r}.'
assert shutil.disk_usage('/content').free >= 13_000_000_000, 'Need at least 13 GB free for one 8.24 GB GGUF plus runtime/output.'
""")
    md("## 3. Install the pinned CUDA runtime and download one model file")
    code("""# Exact release/tag and CUDA 13.0 wheel index. No source build or CPU fallback.
%pip install --no-cache-dir --index-url https://abetlen.github.io/llama-cpp-python/whl/cu130 --extra-index-url https://pypi.org/simple llama-cpp-python==0.3.36 huggingface_hub==0.36.0
""")
    code("""import importlib.metadata as im
from huggingface_hub import hf_hub_download
import llama_cpp
assert im.version('llama-cpp-python') == '0.3.36'
assert llama_cpp.llama_supports_gpu_offload(), 'Installed runtime does not report GPU offload; stop.'
MODEL = manifest['model']
MODEL_DIR = Path('/content/ministral_model')
MODEL_DIR.mkdir(exist_ok=False)
model_path = Path(hf_hub_download(repo_id=MODEL['repo_id'], filename=MODEL['filename'], revision=MODEL['revision'],
                                 local_dir=str(MODEL_DIR), local_dir_use_symlinks=False))
assert model_path.name == MODEL['filename']
h = hashlib.sha256()
with model_path.open('rb') as f:
    for chunk in iter(lambda: f.read(8*1024*1024), b''): h.update(chunk)
assert h.hexdigest() == MODEL['sha256'], 'GGUF SHA-256 mismatch; do not load.'
print({'runtime': im.version('llama-cpp-python'), 'model_file': model_path.name,
       'bytes': model_path.stat().st_size, 'sha256': h.hexdigest(), 'revision': MODEL['revision']})
""")
    md("## 4. Count the actual chat request, choose context, and load with GPU offload")
    code("""# Load tokenizer metadata from the GGUF without inference; the model chat template renders the same user message.
from llama_cpp import Llama
tok = Llama(model_path=str(model_path), vocab_only=True, n_ctx=256, n_gpu_layers=0, verbose=False)
prompt = writer_core.build_writer_prompt(INPUT)
messages = [{'role':'user','content':prompt}]
# llama.cpp's chat-template application is used to count the rendered prompt, including control tokens.
import llama_cpp.llama_chat_format as chat_formats
handler = tok.chat_handler or tok._chat_handlers.get(tok.chat_format) or chat_formats.get_chat_completion_handler(tok.chat_format)
formatted = handler(llama=tok, messages=messages)
rendered = formatted.prompt
input_tokens = len(tok.tokenize(rendered.encode('utf-8'), add_bos=not formatted.added_special, special=True))
selected_chat_format = tok.chat_format
max_output_tokens = 700
reserve = 128
required = input_tokens + max_output_tokens + reserve
context_limit = 8192
if required > context_limit:
    raise RuntimeError(f'Input {input_tokens} + output reserve {max_output_tokens} + safety {reserve} exceeds chosen context {context_limit}; no truncation was applied.')
n_ctx = max(2048, 1 << (required - 1).bit_length())
if n_ctx > context_limit:
    raise RuntimeError(f'Required context {n_ctx} exceeds allowed {context_limit}; stop without truncating.')
print({'rendered_input_tokens': input_tokens, 'rendered_prompt': rendered, 'output_reserve': max_output_tokens,
       'safety_reserve': reserve, 'selected_n_ctx': n_ctx,
       'chat_format': selected_chat_format,
       'chat_template': tok.metadata.get('tokenizer.chat_template','unknown')[:160]})
del tok

gpu_before = run_readonly(['nvidia-smi','--query-gpu=name,memory.used,memory.free','--format=csv,noheader']).stdout.strip()
load_started = time.perf_counter()
load_log_path = Path('/content/llama_cpp_model_load.log')
saved_stderr = os.dup(2)
try:
    with load_log_path.open('w',encoding='utf-8') as load_log_file:
        os.dup2(load_log_file.fileno(),2)
        llm = Llama(model_path=str(model_path), n_ctx=n_ctx, n_batch=512, n_ubatch=256,
                    n_gpu_layers=-1, seed=0, verbose=True)
finally:
    os.dup2(saved_stderr,2)
    os.close(saved_stderr)
load_seconds = round(time.perf_counter()-load_started, 3)
load_log = load_log_path.read_text(encoding='utf-8',errors='replace')
gpu_after = run_readonly(['nvidia-smi','--query-gpu=name,memory.used,memory.free','--format=csv,noheader']).stdout.strip()
assert llm.n_ctx() >= n_ctx
def used_mib(line):
    import re
    match = re.search(r'([0-9]+)[ ]*MiB', line)
    return int(match.group(1)) if match else None
before_mib, after_mib = used_mib(gpu_before), used_mib(gpu_after)
if before_mib is None or after_mib is None or after_mib - before_mib < 512:
    raise RuntimeError(f'GPU VRAM increase does not verify meaningful model offload: before={gpu_before!r}, after={gpu_after!r}')
print({'gpu_before':gpu_before, 'gpu_after':gpu_after, 'load_seconds':load_seconds,
       'runtime_gpu_offload_support':llama_cpp.llama_supports_gpu_offload(), 'n_ctx':llm.n_ctx(),
       'gpu_layer_offload_log':next((line.strip() for line in load_log.splitlines() if 'offload' in line.lower()),'unknown')})
""")
    md("## 5. One short local generation check")
    code("""# This is a separate local runtime check; the B1 call below is still exactly one call.
short_started = time.perf_counter()
short_response = llm.create_chat_completion(messages=[{'role':'user','content':'Reply with the single word READY.'}],
    temperature=0, max_tokens=8, seed=0)
short_seconds = round(time.perf_counter()-short_started, 3)
short_check = {'response':short_response, 'elapsed_seconds':short_seconds}
print({'short_text':short_response.get('choices',[{}])[0].get('message',{}).get('content'), 'elapsed_seconds':short_seconds})
llm.reset()  # Keep the independent runtime check out of the B1 conversation state.
""")
    md("## 6. Exactly one B1 S04 generation and project validation")
    code("""from datetime import datetime, timezone
RESULT_DIR = Path('/content/ministral3_s04_b1_smoke_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
RESULT_DIR.mkdir(exist_ok=False)
CALL_MARKER = RESULT_DIR/'.b1_request_started'
GLOBAL_CALL_MARKER = Path('/content/.s04_ministral3_b1_called_once.json')
shutil.copy2(load_log_path,RESULT_DIR/'llama_cpp_model_load.log')
result = {'schema_version':'s04-b1-local-smoke-v1', 'identity':manifest['case'],
 'model':{**manifest['model'], 'runtime':'llama-cpp-python', 'runtime_version':im.version('llama-cpp-python'),
          'runtime_wheel':'cu130', 'runtime_system_info':llama_cpp.llama_print_system_info().decode('utf-8',errors='replace'),
          'chat_format':selected_chat_format, 'n_ctx':n_ctx, 'n_gpu_layers':-1, 'temperature':0, 'seed':0, 'max_output_tokens':700},
 'request':{'prompt_version':writer_core.PROMPT_VERSION,'answer_contract_version':writer_core.ANSWER_CONTRACT_VERSION,
            'messages':messages,'rendered_prompt':rendered,'response_format':{'type':'json_object','schema':writer_core.SUMMARY_RESPONSE_SCHEMA},
            'generation_input':INPUT,'input_tokens':input_tokens},
 'hardware':{'gpu_before_load':gpu_before,'gpu_after_load':gpu_after,'load_seconds':load_seconds},
 'short_runtime_check':short_check,'external_api_calls':0,'paid_api_cost':0,
 'b1_request_count':0,'usage':'unknown','finish_reason':'unknown','error':None}
(RESULT_DIR/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
started = time.perf_counter()
try:
    if CALL_MARKER.exists() or GLOBAL_CALL_MARKER.exists():
        raise RuntimeError('B1 single-request guard exists: refusing to repeat the smoke request in this Colab runtime.')
    CALL_MARKER.write_text(datetime.now(timezone.utc).isoformat(),encoding='utf-8')
    GLOBAL_CALL_MARKER.write_text(json.dumps({'snapshot_id':manifest['case']['snapshot_id'],
        'timestamp_utc':datetime.now(timezone.utc).isoformat()}),encoding='utf-8')
    result['b1_request_count'] = 1
    # One and only one B1 generation call. No retry loop/fallback exists in this notebook.
    response = llm.create_chat_completion(messages=messages, temperature=0, max_tokens=700, seed=0,
       response_format={'type':'json_object','schema':writer_core.SUMMARY_RESPONSE_SCHEMA})
    elapsed = round(time.perf_counter()-started,3)
    choice = response['choices'][0]
    raw = choice['message'].get('content')
    result.update(raw_response=response, elapsed_seconds=elapsed,
        usage=response.get('usage') or 'unknown', finish_reason=choice.get('finish_reason') or 'unknown')
    parsed, raw_output = writer_core._parse_summary(raw)
    summary, proposals = parsed['summary'], parsed['claims']
    accepted, binding = writer_core._bind_claim_proposals(summary, proposals, writer_core.visible_refs(INPUT))
    binding_counts={'proposals':len(proposals),
        'bound':sum(x.get('status')=='bound' for x in binding['bindings']),
        'not_found':sum(x.get('reason')=='not_verbatim_in_summary' for x in binding['bindings']),
        'ambiguous':sum(x.get('reason')=='ambiguous_exact_quote' for x in binding['bindings'])}
    result.update(raw_output=raw_output, parsed_response=parsed, summary=summary, raw_claim_proposals=proposals,
        accepted_claims=accepted, binding_records=binding, binding_counts=binding_counts,
        reference_id_validation=[{'proposal_index':i,'refs':p.get('supporting_refs',[]),
          'all_ids_in_evidence':all(r in writer_core.visible_refs(INPUT) for r in p.get('supporting_refs',[]))}
          for i,p in enumerate(proposals)], evidence_support_assessed='not_assessed')
    for claim in accepted:
        assert summary[claim['start']:claim['end']] == claim['text']
except Exception as exc:
    result['elapsed_seconds'] = round(time.perf_counter()-started,3)
    result['error'] = {'type':type(exc).__name__,'message':str(exc)}
    for field in ('location','error_type','errors'):
        if hasattr(exc,field): result['error'][field] = getattr(exc,field)
finally:
    (RESULT_DIR/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print({'b1_request_count':result['b1_request_count'], 'elapsed_seconds':result.get('elapsed_seconds'),
       'error':result['error'], 'proposal_count':len(result.get('raw_claim_proposals',[])),
       'accepted_count':len(result.get('accepted_claims',[])),
       'binding_status':(result.get('binding_records') or {}).get('status'),
       'finish_reason':result.get('finish_reason'), 'usage':result.get('usage')})
""")
    md("## 7. Export the smoke result")
    code("""# Include full input, request, response and logs as available; no old run data is modified.
import shutil
(RESULT_DIR/'bundle_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
OUT_ZIP = Path('/content')/(RESULT_DIR.name + '.zip')
with zipfile.ZipFile(OUT_ZIP,'w',compression=zipfile.ZIP_DEFLATED) as zf:
    for p in RESULT_DIR.rglob('*'):
        if p.is_file(): zf.write(p,p.relative_to(RESULT_DIR))
print('Saved:', RESULT_DIR, 'Bundle:', OUT_ZIP)
files.download(str(OUT_ZIP))
""")
    return {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python", "version": "3.10.12"}}, "nbformat": 4, "nbformat_minor": 5}


def validate_outputs(notebook: dict, core_text: str, payload: dict, prompt: str):
    namespace = {}
    exec(compile(core_text, "writer_core.py", "exec"), namespace)
    assert namespace["build_writer_prompt"](payload) == prompt
    sample = {"summary": "**UK** sales were GBP 22,416.49.",
              "claims": [{"text": "**UK** sales were GBP 22,416.49.", "supporting_refs": ["view_ref"]}]}
    parsed, raw = namespace["_parse_summary"](json.dumps(sample))
    accepted, validation = namespace["_bind_claim_proposals"](parsed["summary"], parsed["claims"], {"view_ref"})
    assert raw == json.dumps(sample) and len(accepted) == 1
    assert parsed["summary"][accepted[0]["start"]:accepted[0]["end"]] == accepted[0]["text"]
    rejected, failures = namespace["_bind_claim_proposals"](parsed["summary"],
        [{"text": "UK sales were GBP 22,416.49.", "supporting_refs": ["view_ref"]}], {"view_ref"})
    assert not rejected and failures["bindings"][0]["reason"] == "not_verbatim_in_summary"
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            source = "".join(cell["source"])
            source = "\n".join(line for line in source.splitlines() if not line.startswith("%pip "))
            compile(source, "notebook-cell", "exec")


def main():
    if not ISOLATED.is_dir():
        raise RuntimeError(f"Expected isolated S04 DEV snapshot storage not found: {ISOLATED}")
    os.environ["DATA_DIR"] = str(ISOLATED)
    sys.path.insert(0, str(BACKEND))
    from app.storage import get_dataset, get_json
    from app.v2.analytics import frozen_source, prepared_views, quality_signals
    from app.v2.generation import ANSWER_CONTRACT_VERSION, PROMPT_VERSION, build_writer_prompt
    from app.v2.schemas import FrozenScope

    snapshot = get_json("snapshots_v2", SNAPSHOT_ID)
    snapshot_body = json.loads(json.dumps(snapshot, ensure_ascii=False))
    expected_snapshot_hash = snapshot_body["provenance"].pop("snapshot_hash")
    actual_snapshot_hash = hashlib.sha256(json.dumps(snapshot_body, sort_keys=True, ensure_ascii=False,
        allow_nan=False, default=str).encode()).hexdigest()
    if actual_snapshot_hash != expected_snapshot_hash:
        raise RuntimeError("S04 frozen snapshot hash validation failed.")
    assert snapshot["identity"]["dataset_id"] == DATASET_ID
    df = frozen_source(snapshot)  # validates the processed source SHA against frozen snapshot provenance
    scenario = snapshot["generation_scenario"]
    scope = FrozenScope.model_validate(snapshot["frozen_scope"])
    data_quality = snapshot["data_quality"] or quality_signals(df, scope, DATASET_ID, scenario["preparation"]["kpi_ids"])
    tables = snapshot["queryable_views"] or prepared_views(snapshot, df)
    payload = {"question": scenario["question"], "question_type": scenario["question_type"],
               "role_goal": scenario["role_goal"], "scope": snapshot["frozen_scope"],
               "data_quality": data_quality, "tables": tables,
               "baseline_preparation": "Directly use this run's prepared analytical input.",
               "answer_contract_version": ANSWER_CONTRACT_VERSION, "run_status": "completed"}
    prompt = build_writer_prompt(payload)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "generation_input.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    core_text = extracted_source()
    (OUT / "writer_core.py").write_text(core_text, encoding="utf-8")
    generation_source = BACKEND / "app" / "v2" / "generation.py"
    provider_source = BACKEND / "app" / "providers" / "provider_a.py"
    (OUT / "project_source_hashes.json").write_text(json.dumps({
        "backend/app/v2/generation.py": sha(generation_source),
        "backend/app/providers/provider_a.py": sha(provider_source),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
    }, indent=2), encoding="utf-8")
    meta = get_json("dataset_meta", DATASET_ID)
    (OUT / "frozen_snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "dataset_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    model = {"repo_id": MODEL_REPO, "revision": MODEL_REVISION, "filename": MODEL_FILE,
             "sha256": MODEL_SHA256, "size_bytes": None, "precision": "GGUF Q4_K_M"}
    case = {"scenario_id": scenario["scenario_id"], "question_id": scenario["question_id"],
            "snapshot_id": SNAPSHOT_ID, "snapshot_hash": snapshot["provenance"]["snapshot_hash"],
            "dataset_id": DATASET_ID, "dataset_hash": snapshot["identity"]["dataset_hash"],
            "processed_source_hash": snapshot["provenance"]["processed_source_hash"],
            "question": scenario["question"], "scope": snapshot["frozen_scope"],
            "preparation": snapshot["analytical_primitives"]["preparation"],
            "dataset_processed_sha256_verified_by_production_frozen_source": True,
            "dataset_meta_sha256": meta["sha256"]}
    files = ["generation_input.json", "writer_core.py", "project_source_hashes.json", "frozen_snapshot.json", "dataset_meta.json"]
    manifest = {"schema_version": "s04-colab-bundle-v1", "case": case,
                "prompt": {"prompt_version": PROMPT_VERSION, "answer_contract_version": ANSWER_CONTRACT_VERSION,
                           "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()},
                "model": model,
                "runtime": {"package": "llama-cpp-python", "version": "0.3.36", "release_tag": "v0.3.36-cu130",
                            "wheel_index": "https://abetlen.github.io/llama-cpp-python/whl/cu130",
                            "huggingface_hub": "0.36.0", "python_supported": "3.10-3.12"},
                "payload_excludes": ["expected facts", "evaluation references", "EF/QL", "grades", "Human labels", "old outputs", ".env", "API keys"],
                "bundle_sha256": {name: sha(OUT / name) for name in files},
                "generation_input_sha256": sha(OUT / "generation_input.json")}
    (OUT / "bundle_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    notebook = make_notebook()
    validate_outputs(notebook, core_text, payload, prompt)
    notebook_path = OUT / "s04_ministral3_b1_colab.ipynb"
    notebook_path.write_text(json.dumps(notebook, ensure_ascii=False, indent=1), encoding="utf-8")
    zip_path = OUT / "s04_ministral3_b1_bundle.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in files + ["bundle_manifest.json"]:
            zf.write(OUT / name, name)
    print(json.dumps({"output": str(OUT), "notebook": str(notebook_path), "bundle": str(zip_path),
                      "prompt_version": PROMPT_VERSION, "contract_version": ANSWER_CONTRACT_VERSION,
                      "prompt_sha256": manifest["prompt"]["prompt_sha256"],
                      "input_sha256": manifest["generation_input_sha256"],
                      "tables": len(tables), "data_quality_conditions": len(data_quality),
                      "source_rows": len(df), "files": files}, indent=2))


if __name__ == "__main__":
    main()
