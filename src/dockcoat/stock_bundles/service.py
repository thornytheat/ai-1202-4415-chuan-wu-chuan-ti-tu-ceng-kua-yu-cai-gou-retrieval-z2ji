from math import isfinite

from ..storage import Problem
from .contracts import StockBundlesCandidate, StockBundlesDecisionInput
from .selection import explain, plan


class StockBundlesDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, coating_entries, coating_hits, freight_eta_signals, inquiry, formulation_order_demand, formulation_order, at, batch_events, control=None, endorsements=()):
        by_identifier = {coating.lot_reference: coating for coating in coating_entries}
        coating_candidates = []
        for match in coating_hits:
            item = by_identifier.get(match.lot_reference)
            freight_eta_feature = freight_eta_signals.get(match.lot_reference)
            if item is None or freight_eta_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            coating_candidates.append(StockBundlesCandidate(item, match, freight_eta_feature))
        environment = StockBundlesDecisionInput(inquiry, formulation_order_demand, at, formulation_order['limit'], formulation_order['subject'],
                                    formulation_order['request_id'], tuple(batch_events), control or {}, tuple(endorsements))
        quote_summary_selection = plan(tuple(coating_candidates), environment, self.settings)
        self.validate(quote_summary_selection, by_identifier, environment)
        quote_summary_selection.details['allocation_notes'] = explain(quote_summary_selection, coating_candidates, environment)
        return quote_summary_selection

    def validate(self, plan_result, indexed, formulation_order):
        line_refs = [line.candidate.lot_reference for line in plan_result.lines]
        if len(line_refs) > formulation_order.limit or len(line_refs) > len(set(line_refs)):
            raise Problem('invalid_selection_count','invalid or repeated line count',409)
        limit = formulation_order.demand.amount if self.settings.get('collective_amount') else sum(indexed[key].stocked_litres for key in line_refs)
        for stocklot_result in plan_result.lines:
            if stocklot_result.quantity <= 0 or stocklot_result.quantity > indexed[stocklot_result.candidate.lot_reference].stocked_litres:
                raise Problem('invalid_selection_quantity','supply is outside catalog bounds',409)
            if not isfinite(stocklot_result.candidate.feature.value):
                raise Problem('invalid_selection_quantity','invalid feature',409)
            limit -= stocklot_result.quantity
        if limit < 0:
            raise Problem('invalid_selection_quantity','inventory allocation above demand',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.lot_reference for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            coating_ref = span['identifier']
            coating = indexed.get(coating_ref)
            if coating is None or coating.material_certificate[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(coating_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
