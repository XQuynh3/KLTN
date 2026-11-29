"""Verify pinned table and quality-condition anchors for multi-view DEV rubrics."""
from __future__ import annotations

from .analytics import comparison_view, digest, quality_signals
from .schemas import FrozenScope

ANCHOR_VERSION = 'casebook16-evidence-anchors-v2'


def evidence_map(snapshot, frame, views, *, quality=None):
    scope = FrozenScope.model_validate(snapshot['frozen_scope'])
    kpis = snapshot['analytical_primitives']['preparation']['kpi_ids']
    tables = list(views)
    if scope.comparison_enabled:
        tables.append(comparison_view(frame, scope, kpis, snapshot['identity']['dataset_hash']))
    result = {}
    for table in tables:
        key = table['view_ref']
        value = {'kind': 'table', 'result_hash': table['provenance']['result_hash'],
                 'evidence_hash': digest(table)}
        if key in result and result[key] != value:
            raise ValueError('The same table ID identifies different evidence.')
        result[key] = value
    if quality is None:
        quality = quality_signals(frame, scope, snapshot['identity']['dataset_id'], kpis)
    ids = [row['condition_id'] for row in quality]
    if len(ids) != len(set(ids)):
        raise ValueError('Quality-condition IDs must be unique before reference binding.')
    for row in quality:
        key = row['condition_id']
        if key in result:
            raise ValueError('A condition ID collides with a table ID.')
        result[key] = {'kind': 'quality_condition', 'evidence_hash': digest(row)}
    return result, quality


def required_anchor_ids(reference):
    return {key for item in [*reference.get('expected_facts', []),
                             *reference.get('required_qualifications', [])]
            for key in item.get('evidence_refs', [])}


def make_anchor_manifest(reference, snapshot, frame, views, *, quality=None):
    evidence, _ = evidence_map(snapshot, frame, views, quality=quality)
    ids = required_anchor_ids(reference)
    if not ids or not ids <= evidence.keys():
        raise ValueError('Some required reference anchors do not resolve to recomputed evidence.')
    return {'version': ANCHOR_VERSION,
            'anchors': {key: evidence[key] for key in sorted(ids)}}


def verify_anchor_manifest(reference, source_snapshot, source_frame, source_views,
                           target_snapshot, target_frame, target_views):
    manifest = reference.get('provenance', {}).get('evidence_anchor_manifest')
    if not isinstance(manifest, dict) or manifest.get('version') != ANCHOR_VERSION:
        return False, ['Unsupported evidence-anchor manifest.']
    try:
        source_evidence, source_quality = evidence_map(source_snapshot, source_frame, source_views)
        target_evidence, target_quality = evidence_map(target_snapshot, target_frame, target_views)
        ids = required_anchor_ids(reference)
        checks = {
            'exact_anchor_inventory': bool(ids) and set(manifest.get('anchors', {})) == ids,
            'source_views_recomputed': source_snapshot.get('queryable_views') == source_views,
            'source_quality_recomputed': source_snapshot.get('data_quality') == source_quality,
            'target_quality_equivalent': source_quality == target_quality,
            'all_anchor_ids_resolve': ids <= source_evidence.keys() and ids <= target_evidence.keys(),
            'pinned_evidence_matches_source': all(manifest.get('anchors', {}).get(key) == source_evidence.get(key) for key in ids),
            'pinned_evidence_matches_target': all(manifest.get('anchors', {}).get(key) == target_evidence.get(key) for key in ids),
        }
        return all(checks.values()), [key for key, ok in checks.items() if not ok]
    except (KeyError, TypeError, ValueError) as exc:
        return False, [str(exc)]
