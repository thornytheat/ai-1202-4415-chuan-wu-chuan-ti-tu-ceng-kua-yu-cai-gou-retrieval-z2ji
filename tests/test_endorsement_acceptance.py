"""批次认可特性的验收回归：

- 采办在询价回执上认可批次，依据被固化并影响后续检索排序；
- 撤回后新询价停用认可；同一笔撤回并发重试只生效一次；
- 晚到撤回不改写已签回执，原选批理由仍可查；
- 目录回滚后认可同样停用；
- 换证后同配方批次留住认可，沿用旧批号的新配方不能继承；
- 同组仅部分批次补齐证明时，系统裁定哪些认可还能影响签发选批。
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dockcoat.desk import CoatingDesk
from dockcoat.fixtures import load_scenario, load_settings, stage_initial, follow_changes
from dockcoat.server import ROOT_ROUTE, Service

T0 = 1780000400


def make_desk(folder, clock):
    return CoatingDesk(Path(folder) / 'endorsement.sqlite3', load_settings(), lambda: clock['now'])


def lot_row(identifier, *, sequence=2, partner='proof-group', tags=('船体涂层', '船坞物料'),
            category='底材甲', district='北区', capacity=10, fallback=4.0, quality=0.8,
            title=None, opens=1780000000, closes=2051193600, **provenance):
    row = {
        'operation': 'upsert', 'sequence': sequence, 'identifier': identifier,
        'title': title or f'船体涂层证明批次-{identifier}',
        'detail': f'{identifier} 配方来源与批次证明记录',
        'source': '登记点-证明组', 'district': district, 'category': category,
        'partner': partner, 'tags': list(tags), 'audience': ['public'],
        'opens': opens, 'closes': closes, 'capacity': capacity, 'litres': 8.0,
        'fallback': fallback, 'quality': quality, 'flags': [],
    }
    row.update(provenance)
    return row


def publish_delta(desk, changes, draft, expected_generation, effective_at):
    staged = desk.manage('stage', {'draft': draft, 'expected_generation': expected_generation, 'changes': changes})
    if staged.get('rejected'):
        raise AssertionError(f'unexpected rejected rows: {staged["rejected"]}')
    return desk.manage('publish', {'draft': draft, 'effective_at': effective_at})


@contextmanager
def running(desk):
    service = Service(('127.0.0.1', 0), desk)
    thread = threading.Thread(target=service.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(service.server_port)
    finally:
        service.shutdown()
        thread.join(timeout=2)
        service.server_close()


def ask(site, route, body=None):
    headers = {'Content-Type': 'application/json'}
    request = Request(site + route, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=8) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestBatchEndorsement(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.scenario = load_scenario()
        self.clock = {'now': T0}
        self.desk = make_desk(self.temp.name, self.clock)
        self.assertTrue(stage_initial(self.desk, self.scenario))
        self.query = dict(self.scenario['query'])

    def search(self, **overrides):
        body = dict(self.query)
        body.update(overrides)
        return self.desk.search(body, 'reader')

    def test_endorse_records_basis_and_changes_later_ranking(self):
        first = self.search()
        self.assertEqual([line['identifier'] for line in first['coating_lots']],
                         ['coating-north', 'coating-central'])
        target = first['coating_lots'][1]['identifier']  # coating-central 原本排第二

        accepted = self.desk.feedback('reader', {
            'request_id': 'first-look', 'action_id': 'ack-central', 'kind': 'acknowledge',
            'item_id': target, 'note': '采办认可：交期与质量兼顾'})
        self.assertFalse(accepted['duplicate'])
        endorsement = accepted['endorsement']
        self.assertEqual(endorsement['status'], 'active')
        basis = endorsement['basis']
        self.assertEqual(basis['identifier'], 'coating-central')
        self.assertEqual(basis['rank'], 2)
        self.assertEqual(basis['allocation_reason'], 'compatible_coat_batch')
        self.assertIn('选批依据', basis['basis_text'])
        self.assertIn('coating-central', basis['basis_text'])
        self.assertIn('第 2 位', basis['basis_text'])

        second = self.search(request_id='second-look')
        self.assertEqual([line['identifier'] for line in second['coating_lots']], ['coating-central'])
        line = second['coating_lots'][0]
        self.assertEqual(line['endorsement']['endorsement_id'], 'ack-central')
        self.assertEqual(line['selection_basis']['allocation_reason'], 'compatible_coat_batch')
        self.assertEqual(second['endorsements']['applied'], ['coating-central'])
        verdict = second['endorsements']['verdicts'][0]
        self.assertEqual((verdict['identifier'], verdict['code'], verdict['effective']),
                         ('coating-central', 'active', True))

        # 完全相同的认可重试幂等。
        retry = self.desk.endorse('reader', {'request_id': 'first-look', 'endorsement_id': 'ack-central',
                                             'item_id': 'coating-central'})
        self.assertTrue(retry['duplicate'])

    def test_dedicated_endorse_endpoint_shape(self):
        self.search()
        result = self.desk.endorse('reader', {
            'request_id': 'first-look', 'endorsement_id': 'e-direct',
            'item_id': 'coating-north', 'basis': '库存与到货最快'})
        self.assertFalse(result['duplicate'])
        self.assertEqual(result['endorsement']['basis']['buyer_note'], '库存与到货最快')
        history = self.desk.endorsement_list('reader', request_id='first-look')
        self.assertEqual([item['endorsement_id'] for item in history['endorsements']], ['e-direct'])

    def test_withdrawal_restores_baseline_and_concurrent_retry_once(self):
        self.search()
        self.desk.endorse('reader', {'request_id': 'first-look', 'endorsement_id': 'e-central',
                                    'item_id': 'coating-central'})
        boosted = self.search(request_id='boosted-look')
        self.assertEqual([line['identifier'] for line in boosted['coating_lots']], ['coating-central'])

        def withdraw(_index):
            return self.desk.withdraw_endorsement('reader', {
                'withdrawal_id': 'wd-same', 'endorsement_id': 'e-central',
                'request_id': 'first-look', 'item_id': 'coating-central'})

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(withdraw, range(8)))
        first_times = [item for item in outcomes if not item['duplicate']]
        self.assertEqual(len(first_times), 1)
        self.assertTrue(all(item['status'] == 'withdrawn' for item in outcomes))
        with self.desk.ledger.transaction() as tx:
            self.assertEqual(tx.sql.execute(
                "SELECT COUNT(*) FROM endorsement_events WHERE event_key='wd-same'").fetchone()[0], 1)
            self.assertEqual(tx.sql.execute(
                "SELECT COUNT(*) FROM endorsement_events WHERE endorsement_key='e-central' AND event_type='withdraw'").fetchone()[0], 1)

        reverted = self.search(request_id='reverted-look')
        self.assertEqual([line['identifier'] for line in reverted['coating_lots']],
                         ['coating-north', 'coating-central'])
        verdict = reverted['endorsements']['verdicts'][0]
        self.assertEqual((verdict['code'], verdict['effective']), ('withdrawn', False))

        # 换一个撤回键撤回同一笔认可，效果仍然只生效一次。
        again = self.desk.withdraw_endorsement('reader', {'withdrawal_id': 'wd-other',
                                                          'endorsement_id': 'e-central'})
        self.assertTrue(again['duplicate'])

    def test_feedback_withdrawal_kind_resolves_target_by_receipt_and_item(self):
        self.search()
        self.desk.feedback('reader', {'request_id': 'first-look', 'action_id': 'ack-c',
                                      'kind': 'acknowledge', 'item_id': 'coating-central'})
        withdrawn = self.desk.feedback('reader', {
            'request_id': 'first-look', 'action_id': 'wd-feedback',
            'kind': 'withdraw_acknowledgement', 'item_id': 'coating-central', 'note': '误认'})
        self.assertFalse(withdrawn['duplicate'])
        self.assertEqual(withdrawn['endorsement_id'], 'ack-c')
        after = self.search(request_id='after-feedback-withdraw')
        self.assertEqual([line['identifier'] for line in after['coating_lots']],
                         ['coating-north', 'coating-central'])

    def test_late_withdrawal_cannot_rewrite_signed_receipt_and_basis_remains(self):
        first = self.search()
        self.desk.feedback('reader', {'request_id': 'first-look', 'action_id': 'ack-late',
                                      'kind': 'acknowledge', 'item_id': 'coating-central',
                                      'note': '原始选批理由'})
        stored_before = None
        with self.desk.ledger.transaction() as tx:
            row = tx.sql.execute("SELECT result FROM receipts WHERE principal='reader' AND request_id='first-look'").fetchone()
            stored_before = json.loads(row['result'])
        self.assertEqual(stored_before, first)

        # 目录推进到新版本，已签回执按约定会被版本守卫拦下；晚到的撤回仍然到达。
        follow_changes(self.desk, load_scenario(True))
        self.clock['now'] = 1780000681
        late = self.desk.withdraw_endorsement('reader', {
            'withdrawal_id': 'wd-late', 'endorsement_id': 'ack-late',
            'request_id': 'first-look', 'item_id': 'coating-central', 'happened': 1780000700})
        self.assertFalse(late['duplicate'])

        with self.assertRaises(Exception) as guarded:
            self.desk.receipt('reader', 'first-look')
        self.assertEqual(getattr(guarded.exception, 'code', None), 'edition_changed')

        # 回执行本身从未被撤回记录改写。
        with self.desk.ledger.transaction() as tx:
            row = tx.sql.execute("SELECT result FROM receipts WHERE principal='reader' AND request_id='first-look'").fetchone()
            stored_after = json.loads(row['result'])
        self.assertEqual(stored_after, first)

        # 原始选批理由仍可从认可台账查回。
        history = self.desk.endorsement_list('reader', request_id='first-look')
        self.assertEqual(len(history['endorsements']), 1)
        record = history['endorsements'][0]
        self.assertEqual(record['status'], 'withdrawn')
        self.assertEqual(record['basis']['rank'], 2)
        self.assertEqual(record['basis']['allocation_reason'], 'compatible_coat_batch')
        self.assertIn('第 2 位', record['basis']['basis_text'])
        self.assertEqual(record['basis']['buyer_note'], '原始选批理由')

    def test_catalog_rollback_deactivates_endorsement_for_new_inquiries(self):
        self.search()
        self.desk.endorse('reader', {'request_id': 'first-look', 'endorsement_id': 'e-rb-central',
                                    'item_id': 'coating-central'})
        self.assertEqual([l['identifier'] for l in self.search(request_id='rb-boost')['coating_lots']],
                         ['coating-central'])

        # 一个不相关的新版增量，随后把目录恢复到第 1 代内容。
        publish_delta(self.desk, [lot_row('coating-extra', sequence=2, partner='extra-family',
                                          fallback=30.0, capacity=3, title='船体涂层附加桶')],
                      'rollback-feed', 1, 1780000500)
        rollback_at = 1780000600
        self.clock['now'] = rollback_at
        restored = self.desk.manage('restore', {'target_generation': 1, 'expected_generation': 2,
                                               'effective_at': rollback_at})
        self.assertEqual(restored['edition']['generation'], 3)

        after = self.search(request_id='after-rollback', at=rollback_at)
        self.assertEqual(after['binding']['query_editions']['catalog']['generation'], 3)
        self.assertEqual([line['identifier'] for line in after['coating_lots']],
                         ['coating-north', 'coating-central'])
        verdict = next(v for v in after['endorsements']['verdicts'] if v['endorsement_id'] == 'e-rb-central')
        self.assertEqual((verdict['code'], verdict['effective']), ('catalog_rolled_back', False))

    def test_renewal_same_formula_keeps_approval_but_old_lot_new_formula_does_not(self):
        # 第 2 代：换证前的配方/证明登记，north=FORMULA-A，central=FORMULA-B。
        north = dict(self.scenario['catalog']['changes'][0])
        central = dict(self.scenario['catalog']['changes'][1])
        north.update(sequence=2, formula='FORMULA-A', certificate_id='CERT-A-1', proof_complete=True)
        central.update(sequence=2, formula='FORMULA-B', certificate_id='CERT-B-1', proof_complete=True)
        publish_delta(self.desk, [north, central], 'formula-baseline', 1, 1780000100)

        first = self.search()
        self.assertEqual([l['identifier'] for l in first['coating_lots']],
                         ['coating-north', 'coating-central'])
        self.desk.endorse('reader', {'request_id': 'first-look', 'endorsement_id': 'e-formula-a',
                                    'item_id': 'coating-north'})
        self.desk.endorse('reader', {'request_id': 'first-look', 'endorsement_id': 'e-formula-b',
                                    'item_id': 'coating-central'})

        # 供应商换证：central 仍是原配方 FORMULA-B（证书换发）；north 沿用旧批号但换成 FORMULA-A2。
        north_renewed = dict(north)
        north_renewed.update(sequence=3, formula='FORMULA-A2', certificate_id='CERT-A-NEW', proof_complete=True)
        central_renewed = dict(central)
        central_renewed.update(sequence=3, formula='FORMULA-B', certificate_id='CERT-B-NEW', proof_complete=True)
        publish_delta(self.desk, [north_renewed, central_renewed], 'cert-renewal', 2, 1780000500)
        self.clock['now'] = 1780000600

        renewed = self.search(request_id='renewal-look', at=1780000600)
        codes = {v['endorsement_id']: (v['code'], v['effective']) for v in renewed['endorsements']['verdicts']}
        self.assertEqual(codes['e-formula-b'], ('active', True))
        self.assertEqual(codes['e-formula-a'], ('formula_changed', False))
        self.assertEqual([line['identifier'] for line in renewed['coating_lots']], ['coating-central'])
        applied_line = renewed['coating_lots'][0]
        self.assertEqual(applied_line['endorsement']['endorsement_id'], 'e-formula-b')
        self.assertEqual(applied_line['selection_basis']['formula_key'], 'formula:formula-b')

    def test_partial_proof_in_group_is_adjudicated_by_system(self):
        # setUp 已装载词典、空限制与基础目录（catalog 第 1 代）；证明组作为第 2 代增量加入。
        rows = [
            lot_row('grp-g1', sequence=1, fallback=4.0, formula='FORMULA-G', proof_complete=True),
            lot_row('grp-g2', sequence=1, fallback=2.0, formula='FORMULA-G', proof_complete=True),
            lot_row('grp-g3', sequence=1, fallback=6.0, formula='FORMULA-G', proof_complete=True),
        ]
        publish_delta(self.desk, rows, 'proof-group-initial', 1, 1780000100)

        query = {'request_id': 'group-first', 'subject': 'group-subject', 'text': 'Hull coating',
                 'amount': 30, 'limit': 8}
        first = self.desk.search(query, 'reader')
        self.assertEqual([line['identifier'] for line in first['coating_lots']],
                         ['grp-g2', 'grp-g1', 'grp-g3'])
        for identifier, endorsement_id in [('grp-g1', 'eg1'), ('grp-g2', 'eg2'), ('grp-g3', 'eg3')]:
            result = self.desk.endorse('reader', {'request_id': 'group-first', 'endorsement_id': endorsement_id,
                                                  'item_id': identifier})
            self.assertFalse(result['duplicate'])

        # 换证补证：同组只有 g1 证明完备；g2 部分补齐；g3 证明缺失/不实。
        supplemented = [
            lot_row('grp-g1', sequence=2, fallback=4.0, formula='FORMULA-G', proof_status='complete'),
            lot_row('grp-g2', sequence=2, fallback=2.0, formula='FORMULA-G', proof_status='partial'),
            lot_row('grp-g3', sequence=2, fallback=6.0, formula='FORMULA-G', proof_complete=False),
        ]
        publish_delta(self.desk, supplemented, 'proof-supplement', 2, 1780000500)
        self.clock['now'] = 1780000600

        adjudicated = self.desk.search(
            {'request_id': 'group-adjudicated', 'subject': 'group-subject', 'text': 'Hull coating',
             'amount': 30, 'limit': 8, 'at': 1780000600}, 'reader')
        report = adjudicated['endorsements']
        by_id = {v['endorsement_id']: v for v in report['verdicts']}
        self.assertEqual((by_id['eg1']['code'], by_id['eg1']['effective']), ('active', True))
        self.assertEqual((by_id['eg2']['code'], by_id['eg2']['effective']), ('proof_incomplete', False))
        self.assertEqual((by_id['eg3']['code'], by_id['eg3']['effective']), ('proof_incomplete', False))
        self.assertEqual(report['applied'], ['grp-g1'])
        group = report['groups'][0]
        self.assertEqual(group['total'], 3)
        self.assertEqual(group['effective'], ['grp-g1'])
        self.assertEqual({block['identifier'] for block in group['blocked']}, {'grp-g2', 'grp-g3'})

        # 只有裁定有效的认可影响签发顺序与行内认可标记。
        lines = adjudicated['coating_lots']
        self.assertEqual([line['identifier'] for line in lines], ['grp-g1', 'grp-g2', 'grp-g3'])
        self.assertEqual(lines[0]['endorsement']['endorsement_id'], 'eg1')
        self.assertIsNone(lines[1]['endorsement'])
        self.assertIsNone(lines[2]['endorsement'])

    def test_feedback_alternative_kinds_route_to_endorsement_flow(self):
        self.search()
        via_feedback = self.desk.feedback('reader', {
            'request_id': 'first-look', 'action_id': 'fb-endorse-1', 'kind': 'endorse',
            'item_id': 'coating-central', 'note': '经 feedback 通道认可'})
        self.assertEqual(via_feedback['endorsement']['status'], 'active')
        self.assertEqual(via_feedback['endorsement']['basis']['rank'], 2)
        # 中文 kind 与复数路由同样可用。
        chinese = self.desk.feedback('reader', {
            'request_id': 'first-look', 'action_id': 'fb-认可-1', 'kind': '认可',
            'item_id': 'coating-north'})
        self.assertEqual(chinese['endorsement']['lot_reference'], 'coating-north')
        withdrawn = self.desk.feedback('reader', {
            'request_id': 'first-look', 'action_id': 'fb-withdraw-1', 'kind': '撤回',
            'endorsement_id': 'fb-endorse-1'})
        self.assertEqual(withdrawn['status'], 'withdrawn')
        self.assertIn('original_basis', withdrawn)

    def test_http_plural_routes_are_aliases(self):
        with running(self.desk) as site:
            ask(site, ROOT_ROUTE, self.query)
            status, body = ask(site, ROOT_ROUTE + '/endorsements', {
                'request_id': 'first-look', 'endorsement_id': 'plural-e1', 'item_id': 'coating-north'})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['endorsement']['basis']['identifier'], 'coating-north')
            status, body = ask(site, ROOT_ROUTE + '/endorsements/withdraw',
                               {'withdrawal_id': 'plural-w1', 'endorsement_id': 'plural-e1'})
            self.assertEqual(status, 200, body)
            self.assertTrue(body['status'] == 'withdrawn')

    def test_http_endorsement_routes_and_concurrent_withdrawal(self):
        with running(self.desk) as site:
            status, ordinary = ask(site, ROOT_ROUTE, self.query)
            self.assertEqual(status, 200)
            self.assertEqual(ordinary['coating_lots'][1]['identifier'], 'coating-central')

            status, endorsed = ask(site, ROOT_ROUTE + '/endorsement', {
                'request_id': 'first-look', 'endorsement_id': 'http-e1', 'item_id': 'coating-central'})
            self.assertEqual(status, 200, endorsed)
            self.assertEqual(endorsed['endorsement']['basis']['rank'], 2)

            status, second = ask(site, ROOT_ROUTE, dict(self.query, request_id='http-second'))
            self.assertEqual(status, 200)
            self.assertEqual(second['coating_lots'][0]['identifier'], 'coating-central')

            def withdraw(_index):
                return ask(site, ROOT_ROUTE + '/endorsement/withdraw',
                           {'withdrawal_id': 'http-wd', 'endorsement_id': 'http-e1',
                            'request_id': 'first-look', 'item_id': 'coating-central'})

            with ThreadPoolExecutor(max_workers=8) as pool:
                replies = list(pool.map(withdraw, range(8)))
            self.assertTrue(all(status == 200 for status, _ in replies))
            self.assertEqual(sum(1 for _, body in replies if not body['duplicate']), 1)

            status, listing = ask(site, ROOT_ROUTE + '/endorsements?request_id=first-look')
            self.assertEqual(status, 200)
            record = next(item for item in listing['endorsements'] if item['endorsement_id'] == 'http-e1')
            self.assertEqual(record['status'], 'withdrawn')
            self.assertIn('选批依据', record['basis']['basis_text'])

            status, routes = ask(site, '/routes')
            self.assertEqual(status, 200)
            self.assertIn(f'POST {ROOT_ROUTE}/endorsement', routes['routes'])
            self.assertIn(f'POST {ROOT_ROUTE}/endorsement/withdraw', routes['routes'])


if __name__ == '__main__':
    unittest.main()
