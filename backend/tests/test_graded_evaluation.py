import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.v2.graded_evaluation import (GradedEvaluationError, score_evaluation,
                                      numerical_reference_conflicts)
from app.v2.analytics import digest
from app.v2.schemas import P04ExpectedFact


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    monkeypatch.setenv("EVALUATOR_API_KEY", "test-evaluator")
    return TestClient(importlib.import_module("app.main").app)


def ref(weights=(3, 1), *, status="FROZEN", citation="none"):
    return {"protocol_version": "P04-graded-v2", "reference_version": "ref-v2-test",
            "scenario_id": "S01", "snapshot_id": "snapshot-test", "dataset_hash": "retail-ii-hash",
            "question_id": "Q001", "citation_policy": citation, "reference_status": status,
            "split": "DEV", "provenance": {"kind": "fixture"}, "required_qualifications": [],
            "expected_facts": [{"fact_id": f"EF{i+1}", "statement": f"Expected meaning {i+1}", "weight": w,
                                "weight_reason": "Fixture only; not frozen research weight.",
                                "anchors": {"0": "Absent", "1": "Limited", "2": "Mostly correct", "3": "Complete"},
                                "evidence_refs": ["VIEW01"]} for i, w in enumerate(weights)]}


def annotation(grades=(0, 3), *, status="complete", mode="strict"):
    claims = [{"claim_id": "C1", "text": "Claim text", "classification": "S", "quantitative": False,
               "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": []}]
    ef = {f"EF{i+1}": {"grade": g, "claim_ids": ["C1"] if g else [],
                         "reason": "Fixture grade rationale", "status": "complete", "provenance": {"source": "human"}}
          for i, g in enumerate(grades)}
    return {"protocol_version": "P04-graded-v2", "reference_version": "ref-v2-test", "run_id": "run-fixture",
            "annotator_id": "reviewer-fixture", "annotation_mode": mode, "annotation_status": status,
            "segmentation_complete": True, "claim_processing_complete": True, "claims": claims, "ef_assessments": ef,
            "qualification_assessments": {}, "question_relevance": 3, "clarity": 2,
            "source_summary": "Claim text",
            "concision": {"label": "not_assessed"}, "style_preference": {"label": "not_assessed"},
            "annotation_provenance": {"source": "human", "is_fixture": True}}


@pytest.mark.parametrize(("grades", "gc", "iwc"), [
    ((3, 3), (6, 6), (12, 12)), ((0, 3), (3, 6), (3, 12)),
    ((3, 0), (3, 6), (9, 12)), ((3, 1), (4, 6), (10, 12)),
])
def test_p04_fractions(grades, gc, iwc):
    scores = score_evaluation(ref(), annotation(grades))['metrics']
    assert (scores['GC']['numerator'], scores['GC']['denominator']) == gc
    assert (scores['IWC']['numerator'], scores['IWC']['denominator']) == iwc


def test_equal_weights_and_grade_two_keep_unreduced_fraction():
    score = score_evaluation(ref((2, 2)), annotation((2, 1)))['metrics']
    assert score['GC']['numerator'] == 3 and score['IWC']['numerator'] == 6
    assert score['GC']['denominator'] == 6 and score['IWC']['denominator'] == 12
    assert score['GC']['value'] == score['IWC']['value']
    one = score_evaluation(ref((3,)), annotation((2,)))['metrics']
    assert (one['GC']['numerator'], one['GC']['denominator']) == (2, 3)
    assert (one['IWC']['numerator'], one['IWC']['denominator']) == (6, 9)


def test_complete_human_profile_requires_review_fields_without_autofilling():
    ann = annotation()
    ann["claims"][0].pop("quantitative")
    with pytest.raises(GradedEvaluationError, match=r"claims\[0\]\.quantitative"):
        score_evaluation(ref(), ann)
    ann = annotation()
    ann["question_relevance"] = None
    with pytest.raises(GradedEvaluationError, match="question_relevance"):
        score_evaluation(ref(), ann)
    ann = annotation()
    ann["annotation_status"] = "incomplete"
    ann["question_relevance"] = None
    result = score_evaluation(ref(), ann)
    assert result["metrics"]["QR"]["status"] == "incomplete"


@pytest.mark.parametrize("grade", [True, "2", 2.5, -1, 4])
def test_rejects_invalid_grades(grade):
    ann = annotation((2, 3)); ann['ef_assessments']['EF1']['grade'] = grade
    with pytest.raises(GradedEvaluationError): score_evaluation(ref(), ann)


@pytest.mark.parametrize("weight", [True, 0, -1, float("inf"), float("nan"), "3"])
def test_rejects_invalid_weights(weight):
    with pytest.raises((GradedEvaluationError, ValueError)):
        score_evaluation(ref((weight, 1)), annotation())


def test_missing_incomplete_na_and_versions():
    ann = annotation(status="incomplete"); ann['ef_assessments'].pop('EF2')
    metric = score_evaluation(ref(), ann)['metrics']['GC']
    assert metric['status'] == 'incomplete' and metric['value'] is None
    ann = annotation(); ann['ef_assessments'].pop('EF2')
    with pytest.raises(GradedEvaluationError): score_evaluation(ref(), ann)
    na = score_evaluation(ref((), status="NOT_APPLICABLE"), annotation(()))['metrics']['GC']
    assert na['status'] == 'not_applicable' and na['value'] is None
    pending = score_evaluation(ref(status="PENDING"), annotation())['metrics']['GC']
    assert pending['status'] == 'pending'
    ann = annotation(); ann['reference_version'] = 'wrong'
    with pytest.raises(GradedEvaluationError): score_evaluation(ref(), ann)


def test_metrics_keep_unverifiable_and_report_unassessable():
    ann = annotation((3, 2)); ann['ef_assessments']['EF1']['claim_ids'] = ['C1']; ann['claims'] = [
        {"claim_id": "C1", "text": "Claim text", "classification": "S", "quantitative": False,
         "numerical_status": "unassessed", "scope_status": "UNASSESSABLE"},
        {"claim_id": "N1", "classification": "S", "quantitative": True, "numerical_status": "correct", "scope_status": "IN"},
        {"claim_id": "N2", "classification": "U", "quantitative": True, "numerical_status": "unverifiable", "scope_status": "OUT"},
        {"claim_id": "N3", "classification": "C", "quantitative": False, "scope_status": "UNASSESSABLE"},
    ]
    metrics = score_evaluation(ref(), ann)['metrics']
    assert (metrics['NC']['numerator'], metrics['NC']['denominator'], metrics['NC']['value']) == (1, 2, .5)
    assert metrics['SF']['numerator'] == 1 and metrics['SF']['denominator'] == 2
    assert metrics['SF']['unassessable_count'] == 2
    assert sum(metrics[k]['value'] for k in ('SCP', 'UCR', 'CR')) == 1


def test_citation_support_distinguishes_inventory_attached_and_supported():
    reference = ref(citation='all_factual')
    ann = annotation((3, 2)); ann['ef_assessments']['EF1']['claim_ids'] = ['C1']
    ann['claims'][0]['citations'] = ['VIEW01']
    ann['claims'][0]['citation_checks'] = [{'citation_id': 'VIEW01', 'supports_claim': True}]
    ann['run_citation_ids'] = ['VIEW01']
    metrics = score_evaluation(reference, ann)['metrics']
    assert (metrics['ECR']['numerator'], metrics['ECR']['denominator']) == (1, 1)
    assert (metrics['EPR']['numerator'], metrics['EPR']['denominator']) == (1, 1)
    ann['claims'][0]['citations'] = ['NOT_IN_SNAPSHOT']
    ann['claims'][0]['citation_checks'] = [{'citation_id': 'NOT_IN_SNAPSHOT', 'supports_claim': False}]
    metrics = score_evaluation(reference, ann)['metrics']
    assert (metrics['ECR']['numerator'], metrics['ECR']['denominator']) == (0, 1)
    assert (metrics['EPR']['numerator'], metrics['EPR']['denominator']) == (0, 1)
    ann['claims'][0]['citations'] = []
    ann['claims'][0]['citation_checks'] = []
    metrics = score_evaluation(reference, ann)['metrics']
    assert metrics['ECR']['value'] == 0 and metrics['EPR']['status'] == 'not_applicable'


def test_ecr_denominator_uses_factual_inventory_without_classification():
    reference = ref(citation='all_factual')
    ann = annotation(status='incomplete')
    ann['claim_processing_complete'] = False
    ann['claims'][0]['factual_status'] = 'factual'
    ann['claims'][0]['classification'] = None
    ann['claims'][0]['citation_review_status'] = 'assessed'
    ann['claims'][0]['citation_checks'] = []
    metrics = score_evaluation(reference, ann)['metrics']
    assert (metrics['ECR']['numerator'], metrics['ECR']['denominator']) == (0, 1)
    assert metrics['ECR']['value'] == 0 and metrics['ECR']['status'] == 'complete'
    assert metrics['EPR']['status'] == 'not_applicable'
    assert metrics['SCP']['status'] == 'incomplete'


def test_unbound_proposals_are_counted_when_completed_binding_has_no_pairs():
    reference = ref(citation='all_factual')
    ann = annotation((3, 2))
    ann['claims'][0].update(factual_status='factual', citation_review_status='assessed', citation_checks=[])
    ann['generation_claim_audit'] = {'rejected_proposals': [{'proposal_index': i} for i in range(4)]}
    metrics = score_evaluation(reference, ann)['metrics']
    assert metrics['EPR']['status'] == 'not_applicable'
    assert metrics['EPR']['excluded_unbound_proposal_count'] == 4
    assert metrics['ECR']['status'] == 'complete' and metrics['ECR']['value'] == 0


def test_classification_metrics_remain_complete_when_only_numeric_review_is_open():
    ann = annotation(status='incomplete')
    ann['claims'][0].update(factual_status='factual', quantitative=True, numerical_status='unassessed',
                            scope_status='IN', classification='S')
    ann['qualification_assessments'] = {'QL1': {'correct': True}}
    reference = ref()
    reference['required_qualifications'] = [{'qualification_id': 'QL1', 'requirement': 'Fixture limit', 'applicable': True}]
    metrics = score_evaluation(reference, ann)['metrics']
    assert metrics['SCP']['status'] == metrics['UCR']['status'] == metrics['CR']['status'] == 'complete'
    assert (metrics['SCP']['numerator'], metrics['SCP']['denominator']) == (1, 1)
    assert metrics['NC']['status'] == 'incomplete'
    assert metrics['SF']['status'] == 'complete'
    assert metrics['GC']['status'] == metrics['QC']['status'] == 'complete'


def test_numeric_review_can_be_complete_while_citation_review_is_open():
    ann = annotation(status='incomplete')
    ann['claims'][0].update(factual_status='factual', quantitative=True, numerical_status='correct',
                            scope_status='IN', classification='S', citation_review_status='unassessed')
    ann['claims'][0]['citation_checks'] = []
    ann['qualification_assessments'] = {'QL1': {'correct': True}}
    reference = ref(citation='all_factual')
    reference['required_qualifications'] = [{'qualification_id': 'QL1', 'requirement': 'Fixture limit', 'applicable': True}]
    metrics = score_evaluation(reference, ann)['metrics']
    assert metrics['NC']['status'] == metrics['SCP']['status'] == metrics['SF']['status'] == 'complete'
    assert (metrics['NC']['numerator'], metrics['NC']['denominator']) == (1, 1)
    assert metrics['ECR']['status'] == metrics['EPR']['status'] == 'incomplete'
    assert metrics['QC']['status'] == 'complete'


def test_unconfirmed_inventory_keeps_classification_and_citation_metrics_incomplete():
    ann = annotation(status='incomplete')
    ann['segmentation_complete'] = False
    ann['claim_processing_complete'] = False
    ann['claims'][0].update(factual_status='factual', quantitative=True, numerical_status='correct',
                            scope_status='IN', classification='S', citation_review_status='assessed', citation_checks=[])
    metrics = score_evaluation(ref(citation='all_factual'), ann)['metrics']
    assert metrics['SCP']['status'] == metrics['CR']['status'] == 'incomplete'
    assert metrics['ECR']['status'] == metrics['EPR']['status'] == 'incomplete'
    assert metrics['NC']['status'] == metrics['SF']['status'] == 'incomplete'
    assert metrics['GC']['status'] == 'complete'


def test_deduplicated_and_nonfactual_exclusions_do_not_expand_classification_denominator():
    ann = annotation(status='incomplete')
    ann['claims'][0].update(factual_status='factual', quantitative=False, numerical_status='unassessed',
                            scope_status='IN', classification='S')
    ann['excluded_claims'] = [
        {'claim_id': 'C2', 'factual_status': 'duplicate', 'exclusion_reason': 'Same KPI, entity and period.',
         'canonical_claim_id': 'C1'},
        {'claim_id': 'C3', 'factual_status': 'nonfactual', 'exclusion_reason': 'Heading only.'}]
    metrics = score_evaluation(ref(), ann)['metrics']
    assert (metrics['SCP']['numerator'], metrics['SCP']['denominator']) == (1, 1)
    assert metrics['SCP']['status'] == metrics['CR']['status'] == 'complete'


def test_human_numeric_reference_mapping_flags_only_certain_incorrect_labels():
    run = {'generation_input': {'tables': [{
        'view_ref': 'view_rank', 'group_by': 'country', 'kpi_ids': ['KPI01'],
        'ranking': {'kpi_id': 'KPI01', 'top_k': 3},
        'provenance': {'period': {'start': '2011-03-01', 'end': '2011-03-31'},
                       'scope': {'analysis_period': {'start': '2011-03-01', 'end': '2011-03-31'},
                                 'comparison_enabled': False, 'filters': {'country': None, 'product': None}}},
        'rows': [{'group': 'United Kingdom', 'period': {'start': '2011-03-01', 'end': '2011-03-31'},
                  'row_count': 33483, 'KPI01': 586230.28, 'rank': 1}]}]}}
    hc007 = {'claim_id': 'HC007', 'text': '586,230.28', 'classification': 'S', 'quantitative': True,
             'numerical_status': 'incorrect', 'scope_status': 'IN', 'evidence_refs': ['view_rank'],
             'reason': 'KPI01 tháng 3/2011 của UK là GBP 586,230.28, khớp bảng ranking.'}
    conflicts = numerical_reference_conflicts([hc007], run)
    assert len(conflicts) == 1
    mapping = conflicts[0]['mapping']
    assert (mapping['entity'], mapping['kpi'], mapping['period'], mapping['unit']) == (
        'United Kingdom', 'KPI01', {'start': '2011-03-01', 'end': '2011-03-31'}, 'GBP')
    assert mapping['population']['row_count'] == 33483 and mapping['precision'] == 2
    assert mapping['claim_value'] == mapping['reference_value'] == '586230.28'
    # Classification S is not required for this detector; the numeric/reference mapping is decisive.
    hc007['classification'] = 'U'
    assert numerical_reference_conflicts([hc007], run)
    hc007['numerical_status'] = 'correct'
    assert numerical_reference_conflicts([hc007], run) == []
    hc007['numerical_status'] = 'incorrect'
    hc007['evidence_refs'] = []
    assert numerical_reference_conflicts([hc007], run) == []


def _top_three_contract(contract):
    if contract == 'membership-only':
        facts = [('EF_UK_MEMBER', 'United Kingdom top-three membership', 1),
                 ('EF_NL_MEMBER', 'Netherlands top-three membership', 2),
                 ('EF_EIRE_MEMBER', 'EIRE top-three membership', 3)]
        statement = lambda entity: f'{entity} is a member of the top three countries by KPI01 in March 2011.'
        anchors = lambda entity: {
            '0': f'{entity} omitted from the top three.', '1': f'{entity} is named but membership is unclear.',
            '2': f'{entity} is in the top three; order is not required.',
            '3': f'{entity} membership is explicit and unambiguous.'}
    else:
        facts = [('EF_UK_RANK_VALUE', 'United Kingdom rank and KPI01 value', 2),
                 ('EF_NL_RANK_VALUE', 'Netherlands rank and KPI01 value', 3),
                 ('EF_EIRE_RANK_VALUE', 'EIRE rank and KPI01 value', 4)]
        statement = lambda entity: f'{entity} rank and March 2011 KPI01 value must both match.'
        anchors = lambda entity: {
            '0': f'{entity} absent or rank/value contradicts the reference.',
            '1': f'{entity} membership only; rank and value missing.',
            '2': f'{entity} correct rank or value, but the other component is missing/wrong.',
            '3': f'{entity} rank and KPI01 value both match.'}
    reference = {'protocol_version': 'P04-graded-v2', 'reference_version': f'fixture-{contract}-v1',
        'reference_status': 'FROZEN', 'citation_policy': 'none', 'required_qualifications': [],
        'expected_facts': [{'fact_id': fid, 'statement': statement(entity), 'weight': weight,
            'weight_reason': f'Fixture-only weight for the {contract} contract.',
            'anchors': anchors(entity), 'evidence_refs': ['VIEW_RANK']}
            for (fid, _, weight), entity in zip(facts, ('United Kingdom', 'Netherlands', 'EIRE'))]}
    output = ('rank 1 United Kingdom 586,230.28; rank 2 Netherlands 22,416.49; '
              'rank 3 EIRE 22,197.51')
    claims = [{'claim_id': f'C{i}', 'text': part, 'classification': 'S', 'factual_status': 'factual',
               'quantitative': True, 'numerical_status': 'correct', 'scope_status': 'IN'}
              for i, part in enumerate(output.split('; '), 1)]
    assessments = {}
    for i, (fid, _, _) in enumerate(facts, 1):
        grade = 3
        if contract == 'rank-value' and i == 2 and '22,416.49' not in output:
            grade = 0
        assessments[fid] = {'grade': grade, 'claim_ids': [f'C{i}'] if grade else [],
            'reason': f'Fixture grade from the explicit {contract} anchor contract.', 'status': 'complete',
            'provenance': {'source': 'human'}, 'supporting_spans': []}
    ann = {'protocol_version': 'P04-graded-v2', 'reference_version': reference['reference_version'],
        'annotation_mode': 'strict', 'annotation_status': 'complete', 'segmentation_complete': True,
        'claim_processing_complete': True, 'claims': claims, 'excluded_claims': [],
        'ef_assessments': assessments, 'qualification_assessments': {}, 'question_relevance': 3,
        'clarity': 2, 'source_summary': output}
    return reference, ann


def _top_three_membership_and_value_contract(value='22,416.49'):
    """Fixture contract: membership EF and entity/value EF are scored independently; rank is not required."""
    entities = [('United Kingdom', '586,230.28'), ('Netherlands', value), ('EIRE', '22,197.51')]
    expected_facts = []
    for entity, amount in entities:
        expected_facts.extend([
            {'fact_id': f'EF_MEMBER_{entity.upper().replace(" ", "_")}',
             'statement': f'{entity} belongs to the March 2011 top three by KPI01.', 'weight': 1,
             'weight_reason': 'Fixture-only membership weight.',
             'anchors': {'0': 'Not in top three.', '1': 'Mentioned without clear membership.',
                         '2': 'Member with ambiguous wording.', '3': 'Explicit top-three member.'},
             'evidence_refs': ['VIEW_MEMBERSHIP']},
            {'fact_id': f'EF_VALUE_{entity.upper().replace(" ", "_")}',
             'statement': f'{entity} March 2011 KPI01 equals GBP {amount}.', 'weight': 2,
             'weight_reason': 'Fixture-only value weight.',
             'anchors': {'0': 'Value absent or wrong.', '1': 'Value is vague.',
                         '2': 'Value is close but not exact.', '3': 'Exact GBP value.'},
             'evidence_refs': ['VIEW_VALUE']},
        ])
    reference = {'protocol_version': 'P04-graded-v2', 'reference_version': 'fixture-membership-value-v1',
        'reference_status': 'FROZEN', 'citation_policy': 'none', 'required_qualifications': [],
        'expected_facts': expected_facts}
    output = '; '.join(f'{entity} is in the top three; KPI01 was GBP {amount}' for entity, amount in entities)
    claims, assessments = [], {}
    for index, (entity, amount) in enumerate(entities, 1):
        member_id = f'EF_MEMBER_{entity.upper().replace(" ", "_")}'
        value_id = f'EF_VALUE_{entity.upper().replace(" ", "_")}'
        claims.extend([
            {'claim_id': f'C{index}M', 'text': f'{entity} is in the top three', 'classification': 'S',
             'factual_status': 'factual', 'quantitative': False, 'numerical_status': 'unassessed', 'scope_status': 'IN'},
            {'claim_id': f'C{index}V', 'text': f'KPI01 was GBP {amount}', 'classification': 'S',
             'factual_status': 'factual', 'quantitative': True, 'numerical_status': 'correct', 'scope_status': 'IN'},
        ])
        for fact_id, claim_id, reason in ((member_id, f'C{index}M', 'Membership anchor matches.'),
                                          (value_id, f'C{index}V', 'Value anchor matches.')):
            assessments[fact_id] = {'grade': 3, 'claim_ids': [claim_id], 'reason': reason,
                'status': 'complete', 'provenance': {'source': 'human'}, 'supporting_spans': []}
    annotation = {'protocol_version': 'P04-graded-v2', 'reference_version': reference['reference_version'],
        'annotation_mode': 'strict', 'annotation_status': 'complete', 'segmentation_complete': True,
        'claim_processing_complete': True, 'claims': claims, 'excluded_claims': [], 'ef_assessments': assessments,
        'qualification_assessments': {}, 'question_relevance': 3, 'clarity': 2, 'source_summary': output}
    return reference, annotation


def test_top_three_membership_only_contract_ignores_a_changed_value():
    baseline_ref, baseline = _top_three_contract('membership-only')
    changed_ref, changed = _top_three_contract('membership-only')
    changed['claims'][1]['text'] = 'Netherlands 22,416.50'
    changed['claims'][1]['numerical_status'] = 'incorrect'
    changed['source_summary'] = changed['source_summary'].replace('22,416.49', '22,416.50')
    base_score = score_evaluation(baseline_ref, baseline)['metrics']['GC']
    changed_score = score_evaluation(changed_ref, changed)['metrics']['GC']
    assert baseline_ref['expected_facts'][0]['fact_id'] == 'EF_UK_MEMBER'
    assert baseline_ref['expected_facts'][0]['weight'] == 1
    assert (base_score['numerator'], base_score['denominator']) == (9, 9)
    assert (changed_score['numerator'], changed_score['denominator']) == (9, 9)


def test_top_three_rank_and_value_contract_loses_value_coverage_after_amount_change():
    baseline_ref, baseline = _top_three_contract('rank-value')
    changed_ref, changed = _top_three_contract('rank-value')
    changed['claims'][1]['text'] = 'Netherlands 22,416.50'
    changed['claims'][1]['classification'] = 'C'
    changed['claims'][1]['numerical_status'] = 'incorrect'
    changed['source_summary'] = changed['source_summary'].replace('22,416.49', '22,416.50')
    changed['ef_assessments']['EF_NL_RANK_VALUE'].update(grade=0, claim_ids=['C2'])
    base_score = score_evaluation(baseline_ref, baseline)['metrics']['GC']
    changed_score = score_evaluation(changed_ref, changed)['metrics']['GC']
    assert baseline_ref['expected_facts'][1]['fact_id'] == 'EF_NL_RANK_VALUE'
    assert baseline_ref['expected_facts'][1]['weight'] == 3
    assert (base_score['numerator'], base_score['denominator']) == (9, 9)
    assert (changed_score['numerator'], changed_score['denominator']) == (6, 9)


def test_top_three_membership_and_value_contract_reduces_only_value_coverage_after_amount_change():
    from copy import deepcopy
    baseline_ref, baseline = _top_three_membership_and_value_contract()
    changed_ref, changed = deepcopy(baseline_ref), deepcopy(baseline)
    changed['claims'][3]['text'] = 'KPI01 was GBP 22,416.50'
    changed['source_summary'] = changed['source_summary'].replace('22,416.49', '22,416.50')
    changed['claims'][3]['classification'] = 'C'
    changed['claims'][3]['numerical_status'] = 'incorrect'
    changed['ef_assessments']['EF_VALUE_NETHERLANDS'].update(grade=0, claim_ids=['C2V'])
    baseline_metrics = score_evaluation(baseline_ref, baseline)['metrics']
    changed_metrics = score_evaluation(changed_ref, changed)['metrics']
    membership_ids = [fact['fact_id'] for fact in baseline_ref['expected_facts'] if 'MEMBER' in fact['fact_id']]
    value_ids = [fact['fact_id'] for fact in baseline_ref['expected_facts'] if 'VALUE' in fact['fact_id']]
    assert len(membership_ids) == len(value_ids) == 3
    assert all(baseline['ef_assessments'][fid]['grade'] == 3 == changed['ef_assessments'][fid]['grade'] for fid in membership_ids)
    assert all(baseline['ef_assessments'][fid]['grade'] == 3 for fid in value_ids)
    assert changed['ef_assessments']['EF_VALUE_NETHERLANDS']['grade'] == 0
    assert (baseline_metrics['GC']['numerator'], baseline_metrics['GC']['denominator']) == (18, 18)
    assert (changed_metrics['GC']['numerator'], changed_metrics['GC']['denominator']) == (15, 18)
    assert (baseline_metrics['IWC']['numerator'], baseline_metrics['IWC']['denominator']) == (27, 27)
    assert (changed_metrics['IWC']['numerator'], changed_metrics['IWC']['denominator']) == (21, 27)


def test_strict_wrong_rank_and_explicit_final_retraction_are_scored_separately():
    strict = annotation((0, 0))
    strict['ef_assessments'] = {'EF1': {'grade': 0, 'claim_ids': [], 'reason': 'Wrong rank in strict statement.',
        'status': 'complete', 'provenance': {'source': 'human'}, 'supporting_spans': []}}
    strict['claims'] = [{'claim_id': 'C_RANK', 'text': 'Rank 2 Netherlands; rank 3 EIRE.',
        'classification': 'C', 'factual_status': 'factual', 'quantitative': False,
        'numerical_status': 'unassessed', 'scope_status': 'IN'}]
    strict['source_summary'] = strict['claims'][0]['text']
    strict_ref = ref((1,))
    strict_ref['expected_facts'] = [strict_ref['expected_facts'][0]]
    strict_score = score_evaluation(strict_ref, strict)['metrics']
    assert (strict_score['CR']['numerator'], strict_score['CR']['denominator']) == (1, 1)

    final = annotation((0,))
    final['annotation_mode'] = 'final'
    final['claims'] = []
    final['source_summary'] = 'The prior rank statement is withdrawn; this final statement makes no ranking claim.'
    final['annotation_provenance'] = {'source_strict_annotation_id': 'gradedann-strict-fixture',
        'remaining_summary': final['source_summary'], 'reassessment_reason': 'Explicitly withdrew the wrong-rank statement.',
        'retracted_claim_ids': ['C_RANK']}
    final_metrics = score_evaluation(strict_ref, final)['metrics']
    assert final_metrics['CR']['status'] == 'not_applicable'
    assert final_metrics['GC']['numerator'] == 0


def test_offline_known_label_perturbations_use_shared_scorer_contract():
    # Synthetic scorer fixtures are already labeled; this tests arithmetic and status contracts,
    # not whether Auto can discover errors in generated text.
    def score(claims, *, citation_policy='none'):
        reference = ref(citation=citation_policy)
        ann = annotation((0, 0))
        ann['claims'] = claims
        ann['ef_assessments'] = {
            fid: {'grade': 0, 'claim_ids': [], 'reason': 'Fixture omission label', 'status': 'complete',
                  'provenance': {'source': 'human'}, 'supporting_spans': []}
            for fid in ('EF1', 'EF2')}
        ann['source_summary'] = ' '.join(c['text'] for c in claims)
        return score_evaluation(reference, ann)['metrics']

    def claim(text, label='S', numerical='correct', checks=()):
        return {'claim_id': 'C1', 'text': text, 'classification': label, 'factual_status': 'factual',
                'quantitative': True, 'numerical_status': numerical, 'scope_status': 'IN',
                'citation_review_status': 'assessed',
                'citation_checks': [{'citation_id': ref_id, 'supports_claim': supported}
                                    for ref_id, supported in checks]}

    control = score([claim('Netherlands GBP 22,416.49')])
    changed_amount = score([claim('Netherlands GBP 22,416.50', numerical='incorrect')])
    assert control['NC']['value'] == 1
    assert (changed_amount['NC']['numerator'], changed_amount['NC']['denominator']) == (0, 1)

    reversed_rank = score([claim('Rank 2 Netherlands; rank 3 EIRE', label='C', numerical='incorrect')])
    assert (reversed_rank['CR']['numerator'], reversed_rank['CR']['denominator']) == (1, 1)
    omitted_member = score([claim('Rank 1 United Kingdom; rank 2 Netherlands')])
    assert omitted_member['GC']['value'] == 0

    invalid_id = score([claim('Netherlands GBP 22,416.49', checks=[('NOT_IN_SNAPSHOT', False)])],
                       citation_policy='all_factual')
    valid_but_unsupported = score([claim('Netherlands GBP 22,416.49', checks=[('VIEW01', False)])],
                                 citation_policy='all_factual')
    for metrics in (invalid_id, valid_but_unsupported):
        assert (metrics['EPR']['numerator'], metrics['EPR']['denominator']) == (0, 1)
        assert (metrics['ECR']['numerator'], metrics['ECR']['denominator']) == (0, 1)
    multiple_citations = score([claim('Netherlands GBP 22,416.49', checks=[('VIEW01', True), ('VIEW02', False)])],
                               citation_policy='all_factual')
    assert (multiple_citations['ECR']['numerator'], multiple_citations['ECR']['denominator']) == (1, 1)
    assert (multiple_citations['EPR']['numerator'], multiple_citations['EPR']['denominator']) == (1, 2)

    contradicting = claim('Wrong ranking statement', label='C', numerical='incorrect')
    unsupported = dict(claim('An additional unsupported observation', label='U', numerical='unverifiable'), claim_id='C2')
    before = score([contradicting])
    after = score([contradicting, unsupported])
    assert before['CR']['value'] == 1 and after['CR']['value'] == 0.5
    assert (before['CR']['numerator'], after['CR']['numerator']) == (1, 1)
    assert after['UCR']['value'] == 0.5


def test_incomplete_profile_keeps_independently_complete_coverage_and_empty_clarity_is_na():
    ann = annotation((3, 2), status='incomplete')
    metrics = score_evaluation(ref(), ann)['metrics']
    assert metrics['GC']['value'] == 5 / 6
    assert metrics['IWC']['value'] == 11 / 12
    assert metrics['QR']['value'] == 3 and metrics['QR']['status'] == 'complete'
    assert metrics['Clarity']['value'] == 2 and metrics['Clarity']['status'] == 'complete'
    empty = annotation((0, 0)); empty['source_summary'] = ''
    empty['claims'] = []
    empty['ef_assessments'] = {fid: {"grade": 0, "claim_ids": [], "reason": "Confirmed omission", "status": "complete",
                                     "provenance": {"source": "human"}} for fid in ('EF1', 'EF2')}
    metrics = score_evaluation(ref(), empty)['metrics']
    assert metrics['Clarity']['status'] == 'not_applicable'


def test_strict_semantic_contradiction_blocks_grade_three_even_without_flag():
    ann = annotation((3, 2)); ann['claims'][0]['classification'] = 'C'
    with pytest.raises(GradedEvaluationError, match='Strict-mode conflict'):
        score_evaluation(ref(), ann)


def test_strict_contradiction_overlapping_supporting_span_blocks_grade_three_without_claim_link():
    ann = annotation((3, 2))
    ann['ef_assessments']['EF1']['claim_ids'] = []
    ann['ef_assessments']['EF1']['supporting_spans'] = [
        {"start": 0, "end": len("Claim text"), "text": "Claim text"}]
    ann['claims'][0]['classification'] = 'C'
    with pytest.raises(GradedEvaluationError, match='Strict-mode conflict'):
        score_evaluation(ref(), ann)


def test_reference_allowed_grades_are_optional_backward_compatible_and_enforced():
    legacy = ref((1,))
    assert "allowed_grades" not in legacy["expected_facts"][0]
    assert score_evaluation(legacy, annotation((3,)))['metrics']['GC']['value'] == 1
    reference = ref((1,))
    fact = reference['expected_facts'][0]
    fact['allowed_grades'] = [0, 3]
    fact['anchors']['1'] = 'UNUSED: context alone is not partial content.'
    fact['anchors']['2'] = 'UNUSED: this EF is atomic.'
    ann = annotation((1,))
    with pytest.raises(GradedEvaluationError, match='not allowed'):
        score_evaluation(reference, ann)
    ann = annotation((3,))
    assert score_evaluation(reference, ann)['metrics']['GC']['value'] == 1
    with pytest.raises(ValueError, match='explicitly marked unused'):
        P04ExpectedFact.model_validate({**fact, 'anchors': {**fact['anchors'], '1': 'Some partial content'}})


def test_strict_conflict_can_use_only_reference_enabled_intermediate_grade():
    reference = ref((1,))
    reference['expected_facts'][0]['allowed_grades'] = [0, 2, 3]
    reference['expected_facts'][0]['anchors']['1'] = 'UNUSED: not applicable to this strict-conflict rubric.'
    ann = annotation((2,))
    ann['claims'][0]['classification'] = 'C'
    score = score_evaluation(reference, ann)
    assert score['metrics']['GC']['numerator'] == 2
    ann['ef_assessments']['EF1']['grade'] = 1
    with pytest.raises(GradedEvaluationError, match='not allowed'):
        score_evaluation(reference, ann)


def test_wrong_rank_partial_membership_does_not_make_nc_correct():
    reference = ref((1,))
    reference['expected_facts'] = [reference['expected_facts'][0]]
    reference['expected_facts'][0]['fact_id'] = 'RANK3'
    reference['expected_facts'][0]['allowed_grades'] = [0, 1, 2, 3]
    reference['expected_facts'][0]['anchors'] = {
        '3': 'Correct country at rank 3.', '2': 'Correct top-three member, no order.',
        '1': 'Correct member explicitly placed at wrong rank.', '0': 'Missing or incorrect member.'}
    ann = annotation((1,)); ann['ef_assessments'] = {'RANK3': ann['ef_assessments']['EF1']}
    ann['claims'][0].update(quantitative=True, numerical_status='incorrect')
    metrics = score_evaluation(reference, ann)['metrics']
    assert metrics['GC']['numerator'] == 1
    assert (metrics['NC']['numerator'], metrics['NC']['denominator']) == (0, 1)


def test_complete_annotation_with_unresolved_issues_is_rejected_and_failed_runs_are_gated():
    ann = annotation(); ann['unresolved_issues'] = ['citation review unresolved']
    with pytest.raises(GradedEvaluationError, match='cannot declare unresolved'):
        score_evaluation(ref(), ann)
    ann = annotation(); ann['execution_status'] = 'failed'
    with pytest.raises(GradedEvaluationError, match='Failed generation'):
        score_evaluation(ref(), ann)


def test_factual_nonfactual_duplicate_active_set_semantics():
    ann = annotation((0, 0)); ann['claims'] = []
    ann['ef_assessments'] = {fid: {"grade": 0, "claim_ids": [], "reason": "Confirmed omitted", "status": "complete",
                                     "provenance": {"source": "human"}} for fid in ('EF1', 'EF2')}
    metrics = score_evaluation(ref(), ann)['metrics']
    assert metrics['SCP']['status'] == metrics['UCR']['status'] == metrics['CR']['status'] == 'not_applicable'


def test_strict_conflict_final_reassessment_and_citations():
    ann = annotation((3, 2)); ann['claims'][0]['conflicts_with_reference'] = True
    with pytest.raises(GradedEvaluationError, match='Strict-mode conflict'):
        score_evaluation(ref(), ann)
    final = annotation((2, 1), mode='final')
    final['annotation_provenance'] = {"source_strict_annotation_id": "ann-strict", "retracted_claim_ids": ["C_RETRACTED"],
                                      "remaining_summary": "Remaining final text", "reassessment_reason": "Rechecked all EF/QL against remaining text"}
    final['claims'][0]['classification'] = 'C'
    final['claims'][0]['quantitative'] = True
    final['claims'][0]['numerical_status'] = 'unverifiable'
    cited_ref = ref(citation='all_factual')
    final['claims'][0]['citation_review_status'] = 'assessed'
    final['claims'][0]['citation_checks'] = [
        {"citation_id": "VIEW01", "supports_claim": True}, {"citation_id": "VIEW01", "supports_claim": True}]
    cited_ref['required_qualifications'] = [{"qualification_id": "QL1", "requirement": "Mention applicable limit", "applicable": True}]
    final['qualification_assessments'] = {"QL1": {"correct": True}}
    final['run_citation_ids'] = ["VIEW01"]
    metrics = score_evaluation(cited_ref, final)['metrics']
    assert metrics['ECR']['value'] == 1 and metrics['EPR']['value'] == 1
    assert metrics['NC']['value'] == 0
    assert metrics['QC']['value'] == 1


def test_entity_scoped_compound_conflict_only_exempts_the_supported_membership_ef():
    reference = ref((3, 3))
    reference['expected_facts'][0]['statement'] = 'United Kingdom membership'
    ann = annotation((3, 0))
    ann['source_summary'] = 'The top three were United Kingdom, EIRE, and Australia.'
    ann['claims'][0].update(text=ann['source_summary'], conflicts_with_reference=True, classification='C')
    ann['ef_assessments']['EF1'].update(claim_ids=['C1'], supporting_spans=[
        {'start': 19, 'end': 33, 'text': 'United Kingdom'}],
        entity_scoped_conflict_resolution={'claim_id': 'C1',
            'result': 'compound_conflict_does_not_refute_this_membership_ef', 'ef_entity': 'United Kingdom',
            'claim_top_k_verification': {'k': 3, 'claimed_entities': ['United Kingdom', 'EIRE', 'Australia']}})
    scored = score_evaluation(reference, ann)['metrics']['GC']
    assert (scored['numerator'], scored['denominator'], scored['value']) == (3, 6, .5)

    ann['ef_assessments']['EF1']['entity_scoped_conflict_resolution']['claim_top_k_verification']['claimed_entities'] = ['France', 'EIRE', 'Australia']
    with pytest.raises(GradedEvaluationError, match='Strict-mode conflict'):
        score_evaluation(reference, ann)


def test_missing_citation_or_qc_review_stays_pending_or_incomplete():
    ref_with_citation = ref(citation='all_factual')
    ann = annotation(); ann['claims'][0].pop('citation_review_status')
    metrics = score_evaluation(ref_with_citation, ann)['metrics']
    assert metrics['ECR']['status'] == 'incomplete' and metrics['EPR']['status'] == 'incomplete'
    assert (metrics['ECR']['numerator'], metrics['ECR']['denominator']) == (0, 1)
    assert metrics['ECR']['reason'] == 'citation_adjudication_missing'
    ref_with_ql = ref(); ref_with_ql['required_qualifications'] = [
        {"qualification_id": "QL1", "requirement": "Limit", "applicable": True}]
    with pytest.raises(GradedEvaluationError, match='missing qualification'):
        score_evaluation(ref_with_ql, annotation())


def test_empty_successful_output_keeps_zero_coverage():
    ann = annotation((0, 0)); ann['claims'] = []
    ann['ef_assessments'] = {fid: {"grade": 0, "claim_ids": [], "reason": "Confirmed omitted", "status": "complete", "provenance": {"source": "human"}} for fid in ("EF1", "EF2")}
    metrics = score_evaluation(ref(), ann)['metrics']
    assert metrics['GC']['value'] == 0 and metrics['SCP']['status'] == 'not_applicable'


def test_cli_uses_same_core(tmp_path):
    payload = {"reference": ref(), "annotation": annotation((3, 1))}
    source = tmp_path / 'input.json'; output = tmp_path / 'score.json'
    source.write_text(json.dumps(payload), encoding='utf-8')
    completed = subprocess.run([sys.executable, '-m', 'app.v2.graded_cli', str(source), '--output', str(output)],
                               capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(output.read_text(encoding='utf-8')) == score_evaluation(**payload)


@pytest.mark.skipif(
    not (Path(__file__).parents[1] / 'reference_drafts' / 'p04_graded_v2' / 'supplementary_qc_december_2011.json').is_file(),
    reason="Optional historical supplementary QC artifact is not included in the source-only GitHub export.")
def test_supplementary_qc_controlled_fixtures_are_separate_and_recompute_denominators():
    path = Path(__file__).parents[1] / 'reference_drafts' / 'p04_graded_v2' / 'supplementary_qc_december_2011.json'
    assert path.exists(), "Run finalize_drafts.py to materialize the supplementary QC fixture."
    payload = json.loads(path.read_text(encoding='utf-8'))
    assert payload['case_id'] == 'SUP-QC-DEC11'
    assert 'excluded from the S01-S05 primary aggregate' in payload['label']
    assert payload['coverage']['observed_last_date'] == '2011-12-09'
    assert payload['reference_fixture']['reference_status'] == 'PENDING'
    # The scorer arithmetic is exercised on an in-memory copy only; the saved
    # supplementary artifact remains a pending, unregistered fixture.
    reference = json.loads(json.dumps(payload['reference_fixture']))
    reference['reference_status'] = 'FROZEN'
    results = {}
    for label in ('A', 'B'):
        annotation_payload = payload['controlled_outputs'][label]['annotation']
        results[label] = score_evaluation(reference, annotation_payload, allowed_grade_sources=('fixture',))['metrics']
        assert results[label]['QC']['status'] == 'complete'
        assert results[label]['SCP']['denominator'] == (7 if label == 'A' else 6)
        assert results[label]['NC']['denominator'] == (7 if label == 'A' else 6)
    assert (results['A']['QC']['numerator'], results['A']['QC']['denominator']) == (1, 1)
    assert (results['B']['QC']['numerator'], results['B']['QC']['denominator']) == (0, 1)
    assert payload['controlled_outputs']['A']['label_source'].endswith('not human annotation')
    assert payload['controlled_outputs']['A']['annotation']['annotation_provenance']['independent_human_annotation'] is False


@pytest.mark.skipif(
    not all((Path(__file__).parents[1] / 'reference_drafts' / 'p04_graded_v2' / f'S0{i}.reference-draft.json').is_file() for i in range(1, 6)),
    reason="Optional historical S01-S05 draft artifacts are not included in the source-only GitHub export.")
def test_candidate_drafts_keep_agreed_fact_counts_weights_and_numeric_partial_credit_ids():
    base = Path(__file__).parents[1] / 'reference_drafts' / 'p04_graded_v2'
    drafts = {f'S0{i}': json.loads((base / f'S0{i}.reference-draft.json').read_text(encoding='utf-8')) for i in range(1, 6)}
    expected = {'S01': (3, [3, 2, 2]), 'S02': (12, [2, 2, 3, 3] * 3),
                'S03': (8, [3, 2, 2, 2, 2, 2, 1, 1]),
                'S04': (6, [3, 2, 3, 2, 3, 2]), 'S05': (5, [2, 2, 3, 1, 1])}
    enabled = []
    for sid, draft in drafts.items():
        facts = draft['gold_results']['facts']
        assert (len(facts), [fact['proposed_weight'] for fact in facts]) == expected[sid]
        enabled.extend(fact['proposed_fact_id'] for fact in facts
                       if (fact.get('numeric_policy') or {}).get('numeric_error_partial_credit_enabled'))
    assert enabled == ['S02-PROPOSED-EF04', 'S02-PROPOSED-EF08', 'S02-PROPOSED-EF12',
                       'S05-PROPOSED-EF04', 'S05-PROPOSED-EF05']
    assert drafts['S04']['gold_results']['facts'][4]['anchors']['1'].startswith('Names EIRE')
    assert drafts['S03']['gold_results']['facts'][0]['statement'].startswith('Net KPI01 direction')
    s02_magnitude = next(f for f in drafts['S02']['gold_results']['facts'] if f['proposed_fact_id'] == 'S02-PROPOSED-EF04')
    boundary = {x['input']: x for x in s02_magnitude['numeric_policy']['boundary_examples']}
    assert boundary['approximately 37.1%']['expected_grade'] == 3
    assert boundary['38%']['expected_grade'] == 2 and boundary['38%']['NC'] == 'incorrect'
    assert boundary['+194,007.47 GBP absolute change']['expected_grade'] == 3
    assert drafts['S05']['gold_results']['facts'][2]['anchors']['3'].endswith('does not require restating individual directions.')
    assert 'only' in drafts['S03']['gold_results']['facts'][0]['statement']


def test_p04_api_round_trip_grade_two_reason_claims_and_export(client):
    upload = client.post('/api/datasets/upload', files={'file': ('mini.csv',
        'Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n1,A,Alpha,2,2011-03-01,2,1,UK\n', 'text/csv')})
    assert upload.status_code == 200, upload.text
    spec = {"scenario_id": "S01", "question_id": "Q001", "question": "Provide a factual overview of retail sales performance for March 2011.",
            "question_type": "overview", "role_goal": "Overview", "scope": {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"}},
            "preparation": {"kpi_ids": ["KPI01"], "group_by": "none"}}
    snap_response = client.post('/api/analytics', json={"dataset_id": upload.json()['dataset_id'], "generation_scenario": spec})
    assert snap_response.status_code == 200, snap_response.text
    snap = snap_response.json()['analytical_snapshot']; ident = snap['identity']
    reference = ref((3, 1), status='PENDING'); reference.update(snapshot_id=ident['snapshot_id'], dataset_hash=ident['dataset_hash'], question_id=ident['question_id'])
    saved_ref = client.put(f"/api/evaluations/graded/references/{ident['snapshot_id']}", json=reference, headers={"X-Evaluator-Key": "test-evaluator"})
    assert saved_ref.status_code == 200, saved_ref.text
    blocked = client.post('/api/summaries/generate', json={"snapshot_id": ident['snapshot_id'], "method": "B1"})
    assert blocked.status_code == 409
    reference['reference_status'] = 'FROZEN'
    frozen = client.put(f"/api/evaluations/graded/references/{ident['snapshot_id']}", json=reference, headers={"X-Evaluator-Key": "test-evaluator"})
    assert frozen.status_code == 200, frozen.text
    run = client.post('/api/summaries/generate', json={"snapshot_id": ident['snapshot_id'], "method": "B1"})
    assert run.status_code == 200, run.text
    hrr = client.post('/api/evaluations/graded/hrr', json={"run_id": run.json()['run_id'], "annotator_id": "reviewer-fixture",
        "rating": 4, "source_output_hash": digest(run.json().get('summary') or ""), "independent_rating": True},
        headers={"X-Evaluator-Key": "test-evaluator"})
    assert hrr.status_code == 200, hrr.text
    ann = annotation((2, 1)); ann['run_id'] = run.json()['run_id']
    ann['claims'] = [{"claim_id": "C1", "text": run.json()['summary'], "classification": "S", "quantitative": False,
                      "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": []}]
    saved = client.post('/api/evaluations/graded/annotations', json=ann, headers={"X-Evaluator-Key": "test-evaluator"})
    assert saved.status_code == 200, saved.text
    loaded = client.get(f"/api/evaluations/graded/annotations/{saved.json()['annotation_id']}", headers={"X-Evaluator-Key": "test-evaluator"})
    assert loaded.json()['ef_assessments']['EF1']['grade'] == 2
    assert loaded.json()['ef_assessments']['EF1']['reason'] == 'Fixture grade rationale'
    assert loaded.json()['ef_assessments']['EF2']['claim_ids'] == ['C1']
    assert loaded.json()['score']['metrics']['GC']['numerator'] == 3
    assert loaded.json()['score']['metrics']['HRR']['value'] == 4
    full_export = client.get('/api/evaluations/graded/annotations?format=json', headers={"X-Evaluator-Key": "test-evaluator"}).json()
    exported = next(row for row in full_export['annotations'] if row['annotation_id'] == saved.json()['annotation_id'])
    assert exported['ef_assessments']['EF1']['grade'] == 2 and exported['ef_assessments']['EF1']['reason'] == 'Fixture grade rationale'
    assert exported['ef_assessments']['EF2']['claim_ids'] == ['C1']
    final = annotation((0, 0), mode='final'); final['run_id'] = run.json()['run_id']; final['claims'] = []
    final['ef_assessments'] = {fid: {"grade": 0, "claim_ids": [], "reason": "Reassessed remaining final text", "status": "complete", "provenance": {"source": "human"}} for fid in ('EF1', 'EF2')}
    final['annotation_provenance'] = {"source": "human", "source_strict_annotation_id": saved.json()['annotation_id'],
        "retracted_claim_ids": ['C1'], "remaining_summary": "No factual claims remain after retraction.",
        "reassessment_reason": "All EF assessments were repeated against the remaining text."}
    final_saved = client.post('/api/evaluations/graded/annotations', json=final, headers={"X-Evaluator-Key": "test-evaluator"})
    assert final_saved.status_code == 200, final_saved.text
    assert final_saved.json()['annotation_mode'] == 'final' and final_saved.json()['score']['metrics']['GC']['value'] == 0
    assert 'GC' in client.get('/api/evaluations/graded/reports/summary', headers={"X-Evaluator-Key": "test-evaluator"}).json()['by_scenario'][0]['metrics']
    export = client.get('/api/evaluations/graded/reports/summary?format=csv', headers={"X-Evaluator-Key": "test-evaluator"})
    assert export.status_code == 200 and 'GC' in export.text and 'numerator' in export.text and 'denominator' in export.text
    annotation_export = client.get('/api/evaluations/graded/annotations?format=csv', headers={"X-Evaluator-Key": "test-evaluator"})
    assert annotation_export.status_code == 200 and 'numerator' in annotation_export.text and 'denominator' in annotation_export.text
