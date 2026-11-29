"""Install the complete reviewed reference handoff after an isolated production check."""
from __future__ import annotations
import argparse,hashlib,json,os,shutil,subprocess,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(8*1024*1024),b''):h.update(block)
    return h.hexdigest()


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def equivalent(left,right,category):
    if category=='datasets':return sha(left)==sha(right)
    a,b=read(left),read(right)
    if category=='graded_references_v2':
        body={k:v for k,v in a.items() if k not in {'reference_hash','storage_id','created_at'}}
        digest=hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False,allow_nan=False,default=str).encode()).hexdigest()
        return a.get('reference_hash')==b.get('reference_hash')==digest
    return a==b


def stage_file(source,destination):
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        if sha(source)!=sha(destination):raise ValueError('Conflicting temporary input: '+destination.name)
        return
    try:os.link(source,destination)
    except OSError:shutil.copy2(source,destination)


def publish_new(source,destination):
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.reference-input-',dir=destination.parent)
    os.close(fd)
    temporary=Path(name)
    try:
        shutil.copyfile(source,temporary)
        if sha(source)!=sha(temporary):raise ValueError('Copy verification failed: '+destination.name)
        try:os.link(temporary,destination)
        except FileExistsError:
            if not equivalent(destination,source,destination.parent.name):
                raise ValueError('An existing record changed during install: '+destination.name)
            return False
        return True
    finally:temporary.unlink(missing_ok=True)


def replace_code(source,destination,backup):
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        backup.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(destination,backup)
    fd,name=tempfile.mkstemp(prefix='.reference-code-',dir=destination.parent)
    os.close(fd)
    temporary=Path(name)
    try:
        shutil.copyfile(source,temporary)
        if sha(source)!=sha(temporary):raise ValueError('Code copy verification failed.')
        os.chmod(temporary,0o644)
        os.replace(temporary,destination)
    finally:temporary.unlink(missing_ok=True)


def install(repo,expected_snapshot,data_dir=None):
    repo=Path(repo).resolve();backend=repo/'backend'
    if not (backend/'app/storage.py').is_file():raise ValueError('--repo must contain backend/ and frontend/.')
    os.chdir(backend);sys.path.insert(0,str(backend))
    from dotenv import load_dotenv
    load_dotenv(backend/'.env',override=False)
    if data_dir is not None:os.environ['DATA_DIR']=str(Path(data_dir).resolve())
    from app.storage import base_dir
    store=base_dir()
    print('DATA_DIR:',store,flush=True)
    manifest=read(ROOT/'manifest.json')
    if manifest.get('package_type')!='casebook16-full-reference-handoff-v2':raise ValueError('Unrecognized full reference package.')
    if manifest['dev_cases']!=[f'D{i:02}' for i in range(1,11)]:raise ValueError('Expected exactly ten DEV cases.')
    if manifest['heldout_candidates']!=[f'H{i:02}' for i in range(1,7)]:raise ValueError('Expected exactly six pending H candidates.')
    target_path=store/'snapshots_v2'/f'{expected_snapshot}.json'
    if not target_path.is_file():
        raise ValueError('The D01 snapshot shown in the UI was not found in this DATA_DIR. Use the same DATA_DIR as the running BE; no installation was started.')
    target=read(target_path)
    if target['identity']['scenario_id']!='D01':raise ValueError('The expected snapshot must be D01.')
    target_dataset=target['identity']['dataset_id']
    target_meta=store/'dataset_meta'/f'{target_dataset}.json'
    target_csv=store/'datasets'/f'{target_dataset}.csv'
    if not target_meta.is_file() or not target_csv.is_file():raise ValueError('The current D01 dataset or metadata is missing.')

    code_records=read(ROOT/'code_manifest.json');code_plan=[]
    allowed_code={'app/v2/api.py','app/v2/analytics.py','app/v2/reference_evidence.py'}
    if {r['path'] for r in code_records}!=allowed_code:raise ValueError('Unexpected code patch scope.')
    for record in code_records:
        source=ROOT/'code'/record['path'];destination=backend/record['path']
        if sha(source)!=record['sha256']:raise ValueError('Package code checksum mismatch.')
        current=sha(destination) if destination.exists() else None
        if current not in {record['original_sha256'],record['sha256']}:
            raise ValueError('Unrecognized/newer code: '+record['path']+'. Nothing was installed; send this result to Quynh instead of overwriting it.')
        if current!=record['sha256']:code_plan.append((source,destination,record))
    items=[];planned=[]
    categories={'datasets':'.csv','dataset_meta':'.json','snapshots_v2':'.json','graded_references_v2':'.json'}
    for item in manifest['files']:
        relative=Path(item['path'])
        if len(relative.parts)!=2 or relative.parts[0] not in categories or relative.suffix!=categories[relative.parts[0]]:
            raise ValueError('Unexpected payload path.')
        source=ROOT/'payload'/relative;destination=store/relative
        if not source.is_file() or sha(source)!=item['sha256']:raise ValueError('Payload checksum mismatch: '+str(relative))
        if relative.parts[0]=='graded_references_v2':
            ref=read(source)
            if ref.get('split')!='DEV' or ref.get('reference_status')!='FROZEN' or ref.get('scenario_id') not in manifest['dev_cases']:
                raise ValueError('Only approved DEV references can enter the active store.')
        if destination.exists():
            if not equivalent(destination,source,relative.parts[0]):raise ValueError('Existing immutable record differs: '+str(relative)+'. No installation was started.')
        else:planned.append((source,destination))
        items.append((source,destination,relative))
    counts={k:sum(relative.parts[0]==k for _,_,relative in items) for k in categories}
    if counts!={'datasets':1,'dataset_meta':1,'snapshots_v2':10,'graded_references_v2':10}:raise ValueError('The active payload must contain ten DEV snapshot/reference pairs and one source.')

    print('Checking copied code, all reference records and the current D01 in temporary storage...',flush=True)
    with tempfile.TemporaryDirectory(prefix='kltn-full-reference-') as temporary:
        temp=Path(temporary);stage_backend=temp/'backend';shadow=temp/'store'
        shutil.copytree(backend/'app',stage_backend/'app',ignore=shutil.ignore_patterns('__pycache__'))
        for record in code_records:
            destination=stage_backend/record['path'];destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(ROOT/'code'/record['path'],destination)
        for source,_,relative in items:stage_file(source,shadow/relative)
        stage_file(target_path,shadow/'snapshots_v2'/target_path.name)
        stage_file(target_meta,shadow/'dataset_meta'/target_meta.name)
        stage_file(target_csv,shadow/'datasets'/target_csv.name)
        result_path=temp/'stage_result.json'
        process=subprocess.run([sys.executable,str(ROOT/'verify_stage.py'),'--backend-dir',str(stage_backend),
            '--data-dir',str(shadow),'--snapshot',expected_snapshot,'--bundle',str(ROOT),'--result',str(result_path)],
            text=True,capture_output=True,check=False)
        validation=read(result_path) if result_path.exists() else {'status':'error','error':process.stderr[-2000:]}
    if process.returncode or validation.get('status')!='ready':
        return {'status':'blocked','installed_records':0,'code_files_changed':0,'validation':validation,
                'next_step':'Send install_result.json to Quynh; no live code or input records were changed.'}

    # Recheck every source file before the first live mutation.
    for source,destination,record in code_plan:
        current=sha(destination) if destination.exists() else None
        if current!=record['original_sha256']:raise ValueError('Code changed while checking; no installation was started.')
    installed=[]
    planned.sort(key=lambda pair:pair[1].parent.name=='graded_references_v2')
    for source,destination in planned:
        if publish_new(source,destination):installed.append(str(destination.relative_to(store)))
    backup=ROOT/'backups'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    code_plan.sort(key=lambda pair: {'app/v2/reference_evidence.py':0,'app/v2/analytics.py':1,'app/v2/api.py':2}[pair[2]['path']])
    for source,destination,record in code_plan:replace_code(source,destination,backup/record['path'])
    return {'status':'installed','data_dir':str(store),'reference_files_in_package':16,'active_dev_references':10,
            'heldout_pending_not_registered':6,'installed_records':len(installed),'reused_records':len(items)-len(installed),
            'code_files_changed':len(code_plan),'code_backup':str(backup) if code_plan else None,
            'd01_preflight':'ready','historical_records_overwritten':0,'configuration_changes':0,'model_calls':0,'api_calls':0,
            'next_step':'Let BE --reload load the patch, or restart BE once. In the web UI, prepare D01 again and check Reference readiness: ready.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--expected-snapshot',default='snap_c65dfad37e1545ca')
    parser.add_argument('--data-dir',type=Path)
    args=parser.parse_args()
    try:result=install(args.repo,args.expected_snapshot,args.data_dir)
    except Exception as exc:
        result={'status':'error','error_type':type(exc).__name__,'error':str(exc),
                'next_step':'Send install_result.json to Quynh; do not force overwrite or disable the reference guard.'}
    (ROOT/'install_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    print('Result file:',ROOT/'install_result.json')
    return 0 if result.get('status')=='installed' else 1


if __name__=='__main__':raise SystemExit(main())
