from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import QuoteManifestBinding


OUTPUT = 'coating_lots'


def assemble(formulation_order, formulation_order_terms, coating_hits, paint_review, quote_summary, binding, lookup):
    stocklot_result = quote_summary.describe()
    coating_candidates = stocklot_result.pop('items')
    endorsement_report = stocklot_result.pop('endorsement_adjudication', None)
    response = {'coating_lots':coating_candidates,'outcome':stocklot_result.pop('status'),'details':stocklot_result}
    response.update(request_id=formulation_order['request_id'],subject=formulation_order['subject'],as_of=formulation_order['at'])
    response['binding'] = binding.describe()
    response['rejected'] = paint_review.reasons
    response['eligible_count'] = len(paint_review.accepted)
    response['retrieval'] = dict(channels=coating_hits.channels,fallback=coating_hits.reason,diagnostics=coating_hits.diagnostics)
    response['query'] = dict(normalized=formulation_order_terms.text,replacements=formulation_order_terms.replacements,anchors=formulation_order_terms.anchors)
    response['referenced_receipt'] = formulation_order.get('from_request') if formulation_order_terms.continuation else None
    response['context_terms'] = tuple(dict.fromkeys((*formulation_order_terms.terms,*formulation_order_terms.context_terms)))
    response['selection'] = lookup(coating_candidates,formulation_order,stocklot_result)
    if endorsement_report is not None:
        response['endorsements'] = endorsement_report
        applied = list(endorsement_report.get('applied', ()))
        response['endorsed_lots'] = applied
        response['approved_lots'] = applied
    else:
        response['endorsed_lots'] = []
        response['approved_lots'] = []
    return response


def verified(stocklot_result, versions):
    quote_summary_form = stocklot_result['binding']
    holder = QuoteManifestBinding(quote_summary_form['query_editions'], quote_summary_form['live_editions'], quote_summary_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return stocklot_result


def event_target(stocklot_result, item, kind):
    if kind == 'zero_results':
        if item or stocklot_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in stocklot_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return stocklot_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(lot_register_transaction, buyer, subject, at, window, kinds, global_events):
    lower = max(0, at - window)
    rules = 'happened > ? AND happened <= ?'
    values = [lower, at]
    if not global_events:
        rules += ' AND principal=?'
        values.append(buyer)
    batch_events = []
    for lot_register_row in lot_register_transaction.sql.execute(f'SELECT * FROM actions WHERE {rules} ORDER BY happened DESC, action_id LIMIT 4000', values):
        if lot_register_row['kind'] not in kinds:
            continue
        lot_register_data = json.loads(lot_register_row['extra'])
        if lot_register_data['subject'] == subject or global_events:
            batch_events.append({'kind': lot_register_row['kind'], 'item_id': lot_register_row['item_id'], 'happened': lot_register_row['happened']})
    return tuple(batch_events)


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    quote_summary_chosen = Counter()
    allocated = 0
    for item in picks:
        quote_summary_chosen[item['source']] += 1
        allocated += item['quantity']
    return quote_summary_chosen, allocated


def outcome_view(picks, formulation_order, lot_register_data):
    _, stock = pick_totals(picks)
    return {'coat_litres': stock, 'shortfall_litres': max(0, formulation_order['amount'] - stock),
            'earliest_lot_expiry': min((item['until'] for item in picks), default=None)}
