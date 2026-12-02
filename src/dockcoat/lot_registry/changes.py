from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import LotRegistryChange, LotRegistryEntry


def change_feed(lot_register_rows):
    accepted = defaultdict(list)
    quote_summary_rejects = []
    for line, raw in enumerate(many(lot_register_rows, 'changes'), 1):
        try:
            lot_register_row = as_object(raw, 'change')
            coating_reference = key(lot_register_row.get('identifier'), 'identifier')
            operation = lot_register_row.get('operation')
            sequence = whole(lot_register_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            coating = LotRegistryEntry.read(lot_register_row) if operation == 'upsert' else None
            accepted[coating_reference].append(LotRegistryChange(line, coating_reference, sequence, coating))
        except Problem as error:
            quote_summary_rejects.append({'row': line, 'reason': error.code})
    return accepted, quote_summary_rejects


def consolidate(lot_register_rows, lot_register_previous):
    from heapq import heapify, heappop

    incoming, issues = change_feed(lot_register_rows)
    stocklot_result = lot_register_previous.copy()
    signed = []
    for coating_ref in sorted(incoming):
        queue = [(-delta.sequence, delta.row, delta.entry) for delta in incoming[coating_ref]]
        heapify(queue)
        clock, origin, coating = heappop(queue)
        colliding = [(origin, coating)]
        while queue and clock == queue[0][0]:
            _, source, coating_candidate = heappop(queue)
            colliding.append((source, coating_candidate))
        unmatched = any(coating != coating_candidate for _, coating_candidate in colliding)
        if unmatched:
            for source, _ in colliding:
                issues.append({'row': source, 'reason': 'conflicting_change'})
            continue
        new_head = -clock
        earlier = lot_register_previous.get(coating_ref)
        if earlier and new_head <= earlier['sequence']:
            stored_entry = earlier['entry']
            restored = LotRegistryEntry.from_snapshot(stored_entry) if stored_entry else None
            if restored != coating or new_head < earlier['sequence']:
                issues.append({'row': origin, 'reason': 'stale_row_sequence'})
            continue
        stocklot_result[coating_ref] = {'sequence': new_head, 'entry': None if coating is None else asdict(coating)}
        signed.append(coating_ref)
    issues.sort(key=lambda review: review['row'])
    return stocklot_result, issues, signed


def restore_heads(prior, latest):
    reset = {coating_ref: {'sequence': lot_register_row['sequence'], 'entry': None} for coating_ref, lot_register_row in latest.items()}
    for coating_ref, coating in prior.items():
        seq = max(coating['sequence'], reset.get(coating_ref, {}).get('sequence', 0))
        reset[coating_ref] = {'sequence':seq, 'entry':coating['entry']}
    return reset


def visible_entries(lot_register_version):
    source = lot_register_version.value or {}
    return tuple(LotRegistryEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
