from dataclasses import replace
from time import time

from .storage import CoatingLedger, Problem, as_object, fingerprint, key, number, whole
from .coating_lexicon.service import CoatingLexiconRewriter
from .lot_registry.service import LotRegistryCatalog
from .substrate_gate.contracts import SubstrateGateDemand
from .substrate_gate.service import SubstrateGateRestrictions
from .coating_recall.service import CoatingRecallFinder
from .delivery_forecast.service import DeliveryForecastObservations, freshness, selection_counts
from .stock_bundles.service import StockBundlesDeskDecision
from .quote_manifest.contracts import QuoteManifestBinding
from .quote_manifest.service import QuoteManifestReceipts
from .quote_manifest.contracts import QuoteManifestAction
from .endorsement.service import EndorsementService
from .endorsement.contracts import (EndorsementRequest, WithdrawalRequest,
                                    is_endorsement_kind, is_withdrawal_kind)



class CoatingDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = CoatingLedger(path)
        self.rewrite = CoatingLexiconRewriter()
        self.catalog = LotRegistryCatalog()
        self.policies = SubstrateGateRestrictions(settings)
        self.finder = CoatingRecallFinder(settings)
        self.features = DeliveryForecastObservations(settings)
        self.decider = StockBundlesDeskDecision(settings)
        self.receipts = QuoteManifestReceipts(settings)
        self.endorsements = EndorsementService(settings, self.catalog)
        self.experiments = None
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, quote_summary_form):
        paint_endpoint = self.commands.get(action)
        if paint_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as lot_register_transaction:
            return paint_endpoint(lot_register_transaction, as_object(quote_summary_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as lot_register_transaction:
            now = self.clock()
            return {coating_name: {'active': lot_register_transaction.edition(coating_name, at=now).marker, 'head': lot_register_transaction.edition(coating_name).marker}
                    for coating_name in self.streams}

    def _live(self, lot_register_transaction, now):
        live = {coating_name: lot_register_transaction.edition(coating_name, at=now).marker for coating_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, quote_summary_form, now):
        lot_register_data = as_object(quote_summary_form, 'query')
        can_capacity_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'litres', 'from_request', 'experiment'}
        unknown = sorted(lot_register_data.keys() - can_capacity_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        stocklot_result = {coating_name: key(lot_register_data[coating_name], coating_name) for coating_name in ('scope', 'district', 'category', 'from_request', 'experiment') if coating_name in lot_register_data}
        stocklot_result['request_id'] = key(lot_register_data.get('request_id'), 'request_id')
        stocklot_result['subject'] = key(lot_register_data.get('subject', stocklot_result['request_id']), 'subject')
        stocklot_result['text'] = key(lot_register_data.get('text'), 'text', 420)
        stocklot_result['limit'] = whole(lot_register_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        stocklot_result['amount'] = whole(lot_register_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'litres' in lot_register_data:
            stocklot_result['litres'] = number(lot_register_data['litres'], 'litres')
        if 'at' in lot_register_data:
            stocklot_result['at'] = whole(lot_register_data['at'], 'at', high=now)
        return stocklot_result

    def search(self, quote_summary_form, buyer):
        buyer = key(buyer, 'actor')
        with self.ledger.transaction(writing=True) as lot_register_transaction:
            now = self.clock()
            formulation_order = self._request(quote_summary_form, now)
            digest = self.receipts.request_key(formulation_order)
            formulation_order.setdefault('at', now)
            live = self._live(lot_register_transaction, now)
            existing = self.receipts.cached(lot_register_transaction, buyer, formulation_order['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(lot_register_transaction, existing, buyer, now, self.catalog, self.policies)
            return self.execute(lot_register_transaction, buyer, formulation_order, now, live, digest)

    def candidates_at(self, lot_register_transaction, formulation_order_demand, as_of, now):
        lot_register_version, coating_entries = self.catalog.at(lot_register_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(lot_register_transaction, formulation_order_demand.actor, coating_entries, now)
            coating_entries = tuple(item for item in coating_entries if item.lot_reference in permitted)
            if self.settings['citations']:
                coating_cycle_current = {item.lot_reference: item for item in self.catalog.at(lot_register_transaction, now)[1]}
                coating_entries = tuple(item for item in coating_entries if coating_cycle_current.get(item.lot_reference) == item)
        return lot_register_version, coating_entries

    def execute(self, lot_register_transaction, buyer, formulation_order, now, live, digest):
        requested_at = formulation_order['at']
        formulation_order_demand = SubstrateGateDemand.read(formulation_order, buyer)
        memory = []
        if formulation_order.get('from_request'):
            lot_register_previous = self.receipts.retrieve(lot_register_transaction, buyer, formulation_order['from_request'], live)
            self.receipts.recheck(lot_register_transaction, lot_register_previous, buyer, now, self.catalog, self.policies)
            if (lot_register_previous['subject'], lot_register_previous['as_of'] <= requested_at) != (formulation_order['subject'], True):
                raise Problem('invalid_conversation','turn cannot reference an unrelated request',409)
            memory.extend(lot_register_previous['context_terms'])
        rewritten = self.rewrite.prepare(lot_register_transaction, formulation_order, requested_at, memory)
        head, published = self.candidates_at(lot_register_transaction,formulation_order_demand,requested_at,now)
        gates = self.policies.apply(lot_register_transaction,published,rewritten,formulation_order_demand,requested_at)
        revisions = dict(lexicon=rewritten.edition,restrictions=gates.edition,catalog=head)
        recall = self.finder.search(rewritten,gates.accepted,revisions)
        recalled = {hit.lot_reference for hit in recall.matches}
        usable = [quote_summary_form for quote_summary_form in gates.accepted if quote_summary_form.lot_reference in recalled]
        freight_eta_observed, values = self.features.at(lot_register_transaction,usable,requested_at)
        revisions['observations'] = freight_eta_observed
        endorsement_report = self.endorsements.adjudicate(
            lot_register_transaction, buyer, formulation_order['subject'], requested_at, published, revisions['catalog'])
        quote_summary_selection = self.decide_live(lot_register_transaction, formulation_order_demand, formulation_order, live, revisions, now, rewritten, recall, usable, values, endorsement_report)
        revisions_used = QuoteManifestBinding(revisions,live,recall.context_key)
        return self.receipts.write(lot_register_transaction,buyer,formulation_order,digest,rewritten,recall,gates,quote_summary_selection,revisions_used)

    def decide_live(self, lot_register_transaction, formulation_order_demand, formulation_order, live, revisions, now, words, recall, coating_entries, values, endorsement_report=None):
        when = formulation_order['at']
        batch_events = self.receipts.history(lot_register_transaction, formulation_order_demand.actor, formulation_order['subject'], when)
        trial = self.experiments
        control = trial.assignment(lot_register_transaction, formulation_order, formulation_order_demand, when, now) if trial else None
        effective_endorsements = endorsement_report.effective_signals() if endorsement_report is not None else ()
        picked = self.decider.choose(coating_entries,recall.matches,values,words,formulation_order_demand,formulation_order,when,batch_events,control,
                                     endorsements=effective_endorsements)
        if trial and picked.lines:
            revisions['experiments'] = live['experiments']
            trial.log_display(lot_register_transaction,control,picked.details['routing'],now)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        if endorsement_report is not None:
            picked.details['endorsement_adjudication'] = endorsement_report.describe()
        return picked

    def receipt(self, buyer, request_id):
        with self.ledger.transaction() as lot_register_transaction:
            now = self.clock()
            stocklot_result = self.receipts.retrieve(lot_register_transaction, buyer, key(request_id, 'request_id'), self._live(lot_register_transaction, now))
            return self.receipts.recheck(lot_register_transaction, stocklot_result, buyer, now, self.catalog, self.policies)

    def feedback(self, buyer, quote_summary_form):
        buyer = key(buyer, 'actor')
        kind = quote_summary_form.get('kind') if isinstance(quote_summary_form, dict) else None
        if isinstance(kind, str) and is_withdrawal_kind(kind):
            return self.withdraw_endorsement(buyer, quote_summary_form)
        if isinstance(kind, str) and is_endorsement_kind(kind) and kind != 'acknowledge':
            return self.endorse(buyer, quote_summary_form)
        with self.ledger.transaction(writing=True) as lot_register_transaction:
            now = self.clock()
            live = self._live(lot_register_transaction, now)
            answer = self.receipts.feedback(lot_register_transaction, buyer, quote_summary_form, now, live,
                                          lambda stocklot_result: self.receipts.recheck(lot_register_transaction, stocklot_result, buyer, now, self.catalog, self.policies))
            if isinstance(kind, str) and is_endorsement_kind(kind):
                action = QuoteManifestAction.read(quote_summary_form)
                if answer.get('duplicate'):
                    endorsement = self.endorsements.get_view(lot_register_transaction, buyer, action.action_id)
                else:
                    receipt = self.receipts.retrieve(lot_register_transaction, buyer, action.request_id, live)
                    receipt = self.receipts.recheck(lot_register_transaction, receipt, buyer, now, self.catalog, self.policies)
                    request = EndorsementRequest(action.action_id, action.request_id, action.item_id or '', action.note, now)
                    endorsement = self.endorsements.record(lot_register_transaction, buyer, request, receipt, now)
                answer['endorsement'] = endorsement
            return answer

    def endorse(self, buyer, quote_summary_form):
        """在已签发的涂层询价回执上认可一个批次，并固化选批依据。"""
        buyer = key(buyer, 'actor')
        with self.ledger.transaction(writing=True) as lot_register_transaction:
            now = self.clock()
            request = EndorsementRequest.read(quote_summary_form)
            live = self._live(lot_register_transaction, now)
            receipt = self.receipts.retrieve(lot_register_transaction, buyer, request.request_id, live)
            receipt = self.receipts.recheck(lot_register_transaction, receipt, buyer, now, self.catalog, self.policies)
            view = self.endorsements.record(lot_register_transaction, buyer, request, receipt, request.happened or now)
            return {'endorsement': view, 'action_id': request.endorsement_id,
                    'endorsement_id': request.endorsement_id, 'basis': view['basis'],
                    'selection_basis': view['basis'], 'reason': view['basis'].get('basis_text'),
                    'recorded_at': view['recorded_at'], 'duplicate': bool(view.get('duplicate'))}

    # 语义别名，方便不同调用方按领域语言命名。
    approve_batch = endorse
    approve = endorse
    record_endorsement = endorse

    def withdraw_endorsement(self, buyer, quote_summary_form):
        """撤回一笔误认；同一撤回键的并发/重复重试只生效一次。"""
        buyer = key(buyer, 'actor')
        with self.ledger.transaction(writing=True) as lot_register_transaction:
            now = self.clock()
            request = WithdrawalRequest.read(quote_summary_form)
            return self.endorsements.withdraw(lot_register_transaction, buyer, request, request.happened or now)

    revoke_endorsement = withdraw_endorsement
    withdraw_acknowledgement = withdraw_endorsement
    withdraw = withdraw_endorsement
    revoke = withdraw_endorsement

    def endorsement_list(self, buyer, request_id=None, subject=None):
        buyer = key(buyer, 'actor')
        with self.ledger.transaction() as lot_register_transaction:
            views = self.endorsements.list_views(
                lot_register_transaction, buyer,
                request_id=key(request_id, 'request_id') if request_id else None, subject=subject)
            return {'endorsements': views, 'count': len(views)}

    endorsement_history = endorsement_list
    list_endorsements = endorsement_list
    endorsements_list = endorsement_list
    get_endorsements = endorsement_list
