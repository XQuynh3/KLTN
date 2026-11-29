"""Exercise the reference guard on copied code/data; never invokes generation."""
from __future__ import annotations
import argparse,json,os,sys
from pathlib import Path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--backend-dir',type=Path,required=True)
    parser.add_argument('--data-dir',type=Path,required=True)
    parser.add_argument('--snapshot',required=True)
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--result',type=Path,required=True)
    parser.add_argument('--all-dev',action='store_true')
    args=parser.parse_args()
    sys.path.insert(0,str(args.backend_dir.resolve()))
    os.environ['DATA_DIR']=str(args.data_dir.resolve())
    try:
        from app.storage import get_json,list_json
        from app.v2.api import _prepare_reference_readiness,prepare_experiment
        from app.v2.analytics import load_snapshot,digest
        from app.v2.catalogue import catalogue,resolve
        from app.v2.schemas import PrepareExperimentRequest
        from app.v2.graded_evaluation import _validate_reference
        package_manifest=json.loads((args.bundle/'manifest.json').read_text())
        versions={row['reference_version'] for row in package_manifest['cases'] if row['registered']}
        refs=[r for r in list_json('graded_references_v2') if r.get('reference_version') in versions]
        actual={r['scenario_id'] for r in refs}
        expected={f'D{i:02}' for i in range(1,11)}
        if actual!=expected:
            raise ValueError('Expected the ten DEV reference cases in the temporary store.')
        for ref in refs:
            _validate_reference(ref)
            body={k:v for k,v in ref.items() if k not in {'reference_hash','storage_id','created_at'}}
            if digest(body)!=ref['reference_hash']:
                raise ValueError('Reference hash mismatch.')
            source=load_snapshot(ref['snapshot_id'])
            ids=[q['condition_id'] for q in source['data_quality']]
            if len(ids)!=len(set(ids)):
                raise ValueError('Duplicate quality-condition IDs remain in a source snapshot.')
        pending=[]
        for number in range(1,7):
            cid=f'H{number:02}'
            ref=json.loads((args.bundle/'heldout_pending'/cid/'reference.json').read_text())
            descriptor=next(row for row in package_manifest['cases'] if row['case_id']==cid)
            if ref['split']!='HELD-OUT' or ref['reference_status']!='PENDING':
                raise ValueError('A HELD-OUT candidate was relabeled or frozen.')
            body={k:v for k,v in ref.items() if k not in {'reference_hash','storage_id','created_at'}}
            if digest(body)!=ref['reference_hash']:
                raise ValueError('HELD-OUT candidate hash mismatch.')
            if ref['reference_hash']!=descriptor['reference_hash'] or ref['reference_version']!=descriptor['reference_version']:
                raise ValueError('HELD-OUT descriptor does not match its candidate reference.')
            pending_snapshot=json.loads((args.bundle/'heldout_pending'/cid/'snapshot.json').read_text())
            snapshot_body=json.loads(json.dumps(pending_snapshot))
            snapshot_hash=snapshot_body['provenance'].pop('snapshot_hash')
            if digest(snapshot_body)!=snapshot_hash or ref['snapshot_id']!=pending_snapshot['identity']['snapshot_id']:
                raise ValueError('HELD-OUT snapshot integrity or reference identity mismatch.')
            try:
                resolve(cid,catalogue()['catalogue_hash'])
            except Exception as exc:
                if getattr(exc,'status_code',None)!=409:
                    raise
            else:
                raise ValueError('HELD-OUT generation was not blocked.')
            pending.append(cid)
        target=load_snapshot(args.snapshot)
        readiness=_prepare_reference_readiness(target)
        result={'status':'ready' if readiness['status']=='ready' else 'blocked',
                'reference_readiness':readiness,'dev_reference_count':len(refs),
                'heldout_candidates_kept_pending':pending,'model_calls':0,'api_calls':0}
        if args.all_dev and result['status']=='ready':
            runs=[]
            for number in range(1,11):
                cid=f'D{number:02}'
                response=prepare_experiment(PrepareExperimentRequest(
                    dataset_id=target['identity']['dataset_id'],scenario_id=cid,
                    catalogue_hash=catalogue()['catalogue_hash'],evaluation_mode=True))
                state=response['reference_readiness']
                runs.append({'case_id':cid,'status':state['status'],
                             'differences':state.get('differences',{}),
                             'checks':state.get('validation',{})})
                print(cid,state['status'],flush=True)
                if state['status']!='ready':result['status']='blocked'
            result['web_prepare_results']=runs
    except Exception as exc:
        result={'status':'error','error_type':type(exc).__name__,'error':str(exc),'model_calls':0,'api_calls':0}
    args.result.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('REFERENCE_VERIFICATION:',result['status'],flush=True)
    return 0 if result['status']=='ready' else 1


if __name__=='__main__':raise SystemExit(main())
