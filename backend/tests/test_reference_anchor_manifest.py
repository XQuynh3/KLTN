"""Small deterministic anchor-integrity fixtures, not benchmark annotations."""
from copy import deepcopy
import pytest
from app.v2 import reference_evidence as evidence
from app.v2.analytics import digest


@pytest.fixture
def fixture(monkeypatch):
    scope={'analysis_period':{'start':'2011-07-01','end':'2011-07-31'},
           'comparison_enabled':True,'comparison_period':{'start':'2011-06-01','end':'2011-06-30'},
           'filters':{'country':'Austria','product':None},'permitted_groupings':['none']}
    def table(key,value):
        rows=[{'KPI01':value}]
        return {'view_ref':key,'rows':rows,'provenance':{'result_hash':digest(rows)}}
    views=[table('view_current',12),table('view_prior',0)]
    comparison=table('view_comparison',12)
    quality=[{'condition_id':'RC01','type':'zero_baseline','details':{'value':0}}]
    snapshots=[]
    for ident in ['source','target']:
        snapshots.append({'identity':{'dataset_id':ident,'dataset_hash':'fixture'},
            'frozen_scope':scope,'analytical_primitives':{'preparation':{'kpi_ids':['KPI01']}},
            'queryable_views':deepcopy(views),'data_quality':deepcopy(quality)})
    qualities={'source':deepcopy(quality),'target':deepcopy(quality)}
    monkeypatch.setattr(evidence,'quality_signals',lambda _frame,_scope,ident,_kpis:deepcopy(qualities[ident]))
    monkeypatch.setattr(evidence,'comparison_view',lambda *_:deepcopy(comparison))
    ref={'expected_facts':[{'evidence_refs':['view_current','view_prior','view_comparison']}],
         'required_qualifications':[{'evidence_refs':['RC01']}],'provenance':{}}
    ref['provenance']['evidence_anchor_manifest']=evidence.make_anchor_manifest(ref,snapshots[0],None,views)
    return ref,snapshots,views,qualities


def verify(values,target_views=None):
    ref,snapshots,views,_=values
    return evidence.verify_anchor_manifest(ref,snapshots[0],None,views,
                                          snapshots[1],None,target_views or views)


def test_multiple_tables_and_a_qualification_are_valid(fixture):
    assert verify(fixture)==(True,[])


def test_changed_table_is_rejected_even_if_claimed_result_hash_is_unchanged(fixture):
    views=deepcopy(fixture[2]);views[0]['rows'][0]['KPI01']=13
    ok,issues=verify(fixture,views)
    assert not ok and 'pinned_evidence_matches_target' in issues


def test_wrong_condition_content_is_rejected(fixture):
    fixture[3]['target'][0]['details']['value']=7
    ok,issues=verify(fixture)
    assert not ok and 'target_quality_equivalent' in issues


def test_unknown_anchor_is_rejected_even_with_an_added_manifest_entry(fixture):
    ref=fixture[0]
    ref['expected_facts'][0]['evidence_refs'].append('view_unknown')
    ref['provenance']['evidence_anchor_manifest']['anchors']['view_unknown']={
        'kind':'table','result_hash':'fixture','evidence_hash':'fixture'}
    ok,issues=verify(fixture)
    assert not ok and 'all_anchor_ids_resolve' in issues


def test_duplicate_condition_ids_are_rejected(fixture):
    fixture[3]['source'].append({'condition_id':'RC01','type':'other','details':{}})
    ok,issues=verify(fixture)
    assert not ok and any('unique' in issue for issue in issues)


def test_missing_required_manifest_entry_is_rejected(fixture):
    fixture[0]['provenance']['evidence_anchor_manifest']['anchors'].pop('RC01')
    ok,issues=verify(fixture)
    assert not ok and 'exact_anchor_inventory' in issues


def test_stale_frozen_quality_witness_is_rejected(fixture):
    fixture[1][0]['data_quality'][0]['details']['value']=5
    ok,issues=verify(fixture)
    assert not ok and 'source_quality_recomputed' in issues


def test_quality_filter_does_not_reuse_an_existing_condition_id(monkeypatch):
    import pandas as pd
    from app.v2 import analytics
    from app.v2.schemas import FrozenScope
    frame = pd.DataFrame([{
        'invoice_no': '1', 'stock_code': 'A', 'description': 'A', 'quantity': 2,
        'invoice_date': pd.Timestamp('2011-07-10'), 'unit_price': 6.0,
        'customer_id': None, 'country': 'Austria',
    }])
    existing = [
        {'condition_id': 'RC01', 'type': 'missing_customer_id'},
        {'condition_id': 'RC02', 'type': 'sparse_subset'},
        {'condition_id': 'RC03', 'type': 'observed_qualification'},
    ]
    monkeypatch.setattr(analytics, 'conditions', lambda *_: deepcopy(existing))
    scope = FrozenScope.model_validate({
        'analysis_period': {'start': '2011-07-01', 'end': '2011-07-31'},
        'filters': {'country': 'Austria', 'product': None}, 'permitted_groupings': ['none'],
    })
    rows = analytics.quality_signals(frame, scope, 'dataset_0000000000000001', ['KPI01'])
    ids = [row['condition_id'] for row in rows]
    assert ids[:2] == ['RC02', 'RC03']
    assert len(ids) == len(set(ids))
    assert not any(row['type'] == 'missing_customer_id' for row in rows)
