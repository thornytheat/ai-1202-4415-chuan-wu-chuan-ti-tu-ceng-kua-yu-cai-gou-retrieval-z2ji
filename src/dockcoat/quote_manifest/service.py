import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import QuoteManifestAction


class QuoteManifestReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, formulation_order):
        # An omitted time stays absent from the retry signature.
        return fingerprint(formulation_order)

    def cached(self, lot_register_transaction, buyer, request_id, digest, editions):
        lot_register_previous = lot_register_transaction.receipt(buyer, request_id)
        if lot_register_previous is None:
            return None
        token, stocklot_result = lot_register_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(stocklot_result, editions)

    def retrieve(self, lot_register_transaction, buyer, request_id, editions):
        stored = lot_register_transaction.receipt(buyer, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, lot_register_transaction, buyer, formulation_order, digest, formulation_order_terms, coating_hits, paint_review, quote_summary, binding):
        stocklot_result = assemble(formulation_order, formulation_order_terms, coating_hits, paint_review, quote_summary, binding, outcome_view)
        lot_register_transaction.save_receipt(buyer, formulation_order['request_id'], digest, stocklot_result)
        return json.loads(encoded(stocklot_result))

    def recheck(self, lot_register_transaction, stocklot_result, buyer, now, lot_register, paint_constraints):
        saved = {line['identifier'] for line in stocklot_result['coating_lots']}
        if not saved:
            return stocklot_result
        generation = stocklot_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = lot_register.at(lot_register_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = lot_register.at(lot_register_transaction, stocklot_result['as_of'])[1]
        targets = tuple(coating for coating in current_entries if coating.lot_reference in saved)
        can_capacity_permitted = paint_constraints.covers(lot_register_transaction, buyer, targets, now)
        if saved != can_capacity_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return stocklot_result

    def history(self, lot_register_transaction, buyer, subject, at):
        return occurrences(lot_register_transaction, buyer, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, lot_register_transaction, buyer, raw, time, editions, recheck):
        action = QuoteManifestAction.read(raw)
        if self.settings['shared_history'] and buyer not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        lot_register_previous = lot_register_transaction.action(buyer, action.action_id)
        if lot_register_previous is not None:
            if json.loads(lot_register_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': lot_register_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(lot_register_transaction, buyer, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        can_capacity_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        lot_register_transaction.save_action(buyer, action.action_id, action.request_id, can_capacity_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name')})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}
