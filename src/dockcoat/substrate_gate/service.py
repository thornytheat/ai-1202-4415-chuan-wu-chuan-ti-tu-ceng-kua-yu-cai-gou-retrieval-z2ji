from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import SubstrateGateGate, SubstrateGateReview
from .eligibility import prefilter


def compiled_gates(lot_register_rows):
    warnings = []
    parsed = []
    for position, lot_register_row in enumerate(many(lot_register_rows, 'rules'), 1):
        try:
            gate = SubstrateGateGate.read(lot_register_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    from dataclasses import replace

    rules = {}
    for item in parsed:
        signature = item.kind,item.selector,item.subject,item.reason
        rules.setdefault(signature, []).append(item)
    stocklot_result = []
    for _, similar in sorted(rules.items()):
        last = None
        for batch_detail in sorted(similar, key=lambda coating_record:(coating_record.salable_from, -coating_record.salable_until)):
            if last is None or last.salable_until < batch_detail.salable_from:
                stocklot_result.append(batch_detail)
            elif batch_detail.salable_until > last.salable_until:
                stocklot_result[-1] = replace(last,salable_until=batch_detail.salable_until)
            last = stocklot_result[-1]
    return stocklot_result,warnings



class SubstrateGateRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, lot_register_transaction, quote_summary_form):
        rules = quote_summary_form.get('rules')
        parsed, quote_summary_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if quote_summary_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {quote_summary_rejects}')
        lot_register_edition = lot_register_transaction.append('restrictions', quote_summary_form.get('expected_generation'), quote_summary_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': lot_register_edition.marker, 'rules': len(parsed), 'rejected': quote_summary_rejects}

    def apply(self, lot_register_transaction, coating_entries, formulation_order_terms, formulation_order_demand, at):
        lot_register_edition = lot_register_transaction.edition('restrictions', at=at)
        gates = tuple(SubstrateGateGate(**rule) for rule in lot_register_edition.value or ())
        quote_summary_issued, quote_summary_rejects = prefilter(coating_entries, gates, formulation_order_terms, formulation_order_demand, at, self.settings)
        return SubstrateGateReview(quote_summary_issued, quote_summary_rejects, lot_register_edition.marker)

    def covers(self, lot_register_transaction, buyer_principal, coating_entries, at):
        from .eligibility import active_policy, blocked

        stored = lot_register_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(SubstrateGateGate(**lot_register_row) for lot_register_row in stored.value or ()), at, buyer_principal)
        return {coating.lot_reference for coating in coating_entries if coating.salable_from <= at < coating.salable_until and
                grants.intersection(coating.purchase_roles) and not blocked(coating, suspended)}
