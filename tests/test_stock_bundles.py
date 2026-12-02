from dataclasses import replace
import unittest

from dockcoat.fixtures import load_scenario, load_settings
from dockcoat.lot_registry.contracts import LotRegistryEntry
from dockcoat.substrate_gate.contracts import SubstrateGateDemand
from dockcoat.coating_lexicon.contracts import CoatingLexiconInquiry
from dockcoat.coating_lexicon.service import token_values
from dockcoat.delivery_forecast.contracts import DeliveryForecastFeature
from dockcoat.coating_recall.contracts import CoatingRecallMatch
from dockcoat.stock_bundles.contracts import StockBundlesCandidate, StockBundlesDecisionInput
from dockcoat.stock_bundles.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(StockBundlesCandidate(LotRegistryEntry.read(row), CoatingRecallMatch(row['identifier'],(),0.17,0.85),
                                          DeliveryForecastFeature(value,'live',0,None))
                                for row, value in zip(rows, (6, 7, 10)))
        first = scenario['query']
        terms = token_values('船体涂层')
        self.view = StockBundlesDecisionInput(CoatingLexiconInquiry('船体涂层', terms, (), (), (), (), {}), SubstrateGateDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'lot_combined')
        self.assertTrue(result.lines)
        supplied = {item.lot_reference:item.entry.stocked_litres for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.lot_reference] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        volume = self.decide(view=replace(self.view,demand=replace(self.view.demand,amount=20)))
        self.assertEqual(volume.status,'partial_quantity')
        self.assertEqual(volume.details['unavailable_litres']+sum(line.quantity for line in volume.lines),20)
        self.assertEqual(len({line.candidate.entry.coating_family for line in volume.lines}),1)

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.lot_reference:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])
