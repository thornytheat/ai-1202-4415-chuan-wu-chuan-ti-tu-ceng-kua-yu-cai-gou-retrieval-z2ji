"""批次认可的登记、撤回与系统裁定。

存储为只追加的事件日志：认可事件永久保存当时的选批依据快照，撤回只追加新事件，
永不改写已签发回执或原始认可记录。新询价在排序前调用 adjudicate，按
“撤回状态 → 目录回滚边界 → 批次是否在目录 → 配方身份连续性 → 证明完备性”
的顺序裁定每条认可能否影响本次选批。
"""

from dataclasses import dataclass, field
import json
import sqlite3

from ..storage import Problem, encoded
from ..provenance import Provenance, extract_provenance, formula_key_for
from .contracts import EndorsementRequest, WithdrawalRequest

REASON_LABELS = {
    'compatible_coat_batch': '同组兼容批次组合分配',
    'placed': '按展示预算顺位放置',
    'diversified': '按分组配额分散选择',
}

VERDICT_TEXT = {
    'active': '认可有效，已参与后续检索排序',
    'withdrawn': '认可已撤回，新询价停用该认可',
    'catalog_rolled_back': '目录发生回滚，早于回滚的认可不再影响新询价',
    'lot_absent': '认可批次已不在当前目录',
    'formula_changed': '批号未变但配方身份不同，新配方不能继承认可',
    'proof_incomplete': '同组证明尚未补齐，系统裁定该认可暂不影响签发结果',
}


@dataclass(frozen=True)
class EndorsementVerdict:
    endorsement_id: str
    request_id: str
    lot_reference: str
    effective: bool
    code: str
    reason: str
    group: str | None
    endorsed_at: int
    proof_status: str | None = None
    formula_key: str | None = None
    rank: int | None = None
    basis_text: str | None = None

    def describe(self):
        return {'endorsement_id': self.endorsement_id, 'request_id': self.request_id,
                'identifier': self.lot_reference, 'lot_reference': self.lot_reference,
                'effective': self.effective, 'code': self.code, 'reason': self.reason,
                'group': self.group, 'endorsed_at': self.endorsed_at,
                'proof_status': self.proof_status, 'formula_key': self.formula_key,
                'rank': self.rank, 'basis_text': self.basis_text}


@dataclass(frozen=True)
class EndorsementAdjudication:
    as_of: int
    subject: str
    principal: str
    verdicts: tuple[EndorsementVerdict, ...] = ()

    def effective_signals(self):
        return tuple({'lot_reference': verdict.lot_reference,
                      'endorsement_id': verdict.endorsement_id,
                      'group': verdict.group}
                     for verdict in self.verdicts if verdict.effective)

    def effective_refs(self):
        return tuple(verdict.lot_reference for verdict in self.verdicts if verdict.effective)

    def describe(self):
        verdicts = [verdict.describe() for verdict in self.verdicts]
        groups = {}
        for verdict in self.verdicts:
            group = groups.setdefault(verdict.group or 'ungrouped',
                                      {'group': verdict.group, 'total': 0, 'effective': [], 'blocked': []})
            group['total'] += 1
            if verdict.effective:
                group['effective'].append(verdict.lot_reference)
            else:
                group['blocked'].append({'identifier': verdict.lot_reference, 'code': verdict.code})
        return {'as_of': self.as_of, 'subject': self.subject, 'principal': self.principal,
                'considered': len(verdicts), 'effective_count': len(self.effective_refs()),
                'applied': list(self.effective_refs()), 'verdicts': verdicts, 'groups': list(groups.values())}


class EndorsementService:
    def __init__(self, settings, catalog=None):
        self.settings = settings or {}
        self.catalog = catalog

    # ------------------------------------------------------------------ 登记
    def _entry_at_generation(self, tx, generation, lot_reference):
        if self.catalog is None or not generation:
            return None
        edition = tx.edition('catalog', generation=generation)
        if edition.generation == 0:
            return None
        for entry in self.catalog.snapshots.load(edition):
            if entry.lot_reference == lot_reference:
                return entry
        return None

    def _basis_text(self, basis):
        channels = '、'.join(f'{name}={score}' for name, score in (basis.get('retrieval_channels') or {}).items()) or '无通道明细'
        selection = basis.get('selection') or {}
        selection_text = (f"需求 {selection.get('coat_litres')}L、缺口 {selection.get('shortfall_litres')}L"
                         if selection else '业务摘要缺失')
        proof = basis.get('proof_status') or ('未提供证明信息' if basis.get('proof_complete') is None
                                              else ('证明完备' if basis.get('proof_complete') else '证明未补齐'))
        return (f"选批依据：回执 {basis['request_id']} 签发 {basis['presented_count']} 个批次，"
                f"{basis.get('title') or basis['identifier']}（{basis['identifier']}）排第 {basis['rank']} 位，"
                f"按“{basis.get('allocation_reason_label') or basis.get('allocation_reason')}”分配 "
                f"{basis['allocated_litres']}L（库存 {basis['stocked_litres']}L）；"
                f"检索相关分 {basis.get('relevance')}（{channels}），到货估计 {basis.get('lead_hours')}h"
                f"（{basis.get('lead_source')}）；{selection_text}；配方锚定 {basis.get('formula_key')}，{proof}。")

    def build_basis(self, answer, line, entry, happened, note=None):
        identifiers = [item['identifier'] for item in answer.get('coating_lots', ())]
        reference = line['identifier']
        rank = identifiers.index(reference) + 1 if reference in identifiers else len(identifiers) + 1
        retrieval = line.get('retrieval') or {}
        signals = line.get('signals') or {}
        provenance = getattr(entry, 'provenance', None) if entry is not None else None
        if provenance is None and entry is None:
            provenance = extract_provenance(line)
        group = None
        proof_complete = None
        proof_status = None
        formula_key = f'lot:{reference}'
        certificate_id = None
        if provenance is not None:
            formula_key = formula_key_for(reference, provenance)
            group = provenance.proof_group
            proof_complete = provenance.proof_complete
            proof_status = provenance.proof_status
            certificate_id = provenance.certificate_id
        if not group and entry is not None:
            group = entry.coating_family
        catalog_marker = (answer.get('binding') or {}).get('query_editions', {}).get('catalog') or {}
        basis = {
            'kind': 'batch_selection_basis',
            'request_id': answer.get('request_id'),
            'subject': answer.get('subject'),
            'identifier': reference,
            'title': line.get('title'),
            'rank': rank,
            'presented_count': len(identifiers),
            'allocation_reason': line.get('reason'),
            'allocation_reason_label': REASON_LABELS.get(line.get('reason'), line.get('reason')),
            'allocated_litres': line.get('quantity'),
            'stocked_litres': line.get('capacity'),
            'package_litres': line.get('litres'),
            'salable_until': line.get('until'),
            'source': line.get('source'),
            'district': line.get('district'),
            'category': line.get('category'),
            'family': group,
            'relevance': retrieval.get('relevance'),
            'coverage': retrieval.get('coverage'),
            'retrieval_channels': retrieval.get('channels'),
            'lead_hours': signals.get('value'),
            'lead_source': signals.get('source'),
            'selection': answer.get('selection'),
            'outcome': answer.get('outcome'),
            'catalog_generation': catalog_marker.get('generation'),
            'catalog_digest': catalog_marker.get('digest'),
            'formula_key': formula_key,
            'certificate_id': certificate_id,
            'proof_group': group,
            'proof_complete': proof_complete,
            'proof_status': proof_status,
            'buyer_note': note,
            'recorded_at': happened,
        }
        basis['basis_text'] = self._basis_text(basis)
        return basis

    def record(self, tx, buyer, request: EndorsementRequest, answer, now):
        happened = request.happened or now
        previous = tx.endorsement_event(buyer, request.endorsement_id)
        if previous is not None:
            if previous['event_type'] != 'endorse':
                raise Problem('endorsement_key_conflict', request.endorsement_id, 409)
            return self.view_from_event(tx, previous, duplicate=True)
        line = next((item for item in answer.get('coating_lots', ()) if item.get('identifier') == request.item_id), None)
        if line is None:
            raise Problem('item_not_presented', 'item is not part of this receipt')
        entry = self._entry_at_generation(
            tx, (answer.get('binding') or {}).get('query_editions', {}).get('catalog', {}).get('generation'),
            request.item_id)
        basis = self.build_basis(answer, line, entry, happened, request.note)
        document = encoded({'basis': basis, 'note': request.note,
                            'provenance': entry.provenance.describe() if entry is not None and getattr(entry, 'provenance', None) else None})
        try:
            tx.save_endorsement_event(buyer_principal=buyer, event_key=request.endorsement_id,
                                      event_type='endorse', endorsement_key=request.endorsement_id,
                                      request_id=request.request_id, subject=answer.get('subject') or request.request_id,
                                      lot_reference=request.item_id, happened=happened, document=document)
        except sqlite3.IntegrityError:
            winner = tx.endorsement_event(buyer, request.endorsement_id)
            return self.view_from_event(tx, winner, duplicate=True)
        event = tx.endorsement_event(buyer, request.endorsement_id)
        return self.view_from_event(tx, event, duplicate=False)

    def get_view(self, tx, buyer, endorsement_id):
        event = tx.endorsement_event(buyer, endorsement_id)
        if event is None or event['event_type'] != 'endorse':
            return None
        return self.view_from_event(tx, event)

    # ------------------------------------------------------------------ 撤回
    def _find_target(self, tx, buyer, request: WithdrawalRequest):
        if request.endorsement_id:
            event = tx.endorsement_event(buyer, request.endorsement_id)
            if event is not None and event['event_type'] == 'endorse':
                return event
            raise Problem('endorsement_missing', request.endorsement_id, 404)
        rows = tx.sql.execute(
            "SELECT * FROM endorsement_events WHERE principal=? AND event_type='endorse' AND request_id=? "
            "ORDER BY happened DESC, rowid DESC", (buyer, request.request_id)).fetchall()
        for row in rows:
            event = dict(row)
            if not request.item_id or event['lot_reference'] == request.item_id:
                return event
        raise Problem('endorsement_missing', f'no endorsement for {request.request_id}/{request.item_id}', 404)

    def _withdrawal_for(self, tx, buyer, endorsement_key):
        rows = tx.endorsement_events(buyer, endorsement_key=endorsement_key)
        withdrawals = [row for row in rows if row['event_type'] == 'withdraw']
        return withdrawals[0] if withdrawals else None

    def withdraw(self, tx, buyer, request: WithdrawalRequest, now):
        happened = request.happened or now
        existing_key = tx.endorsement_event(buyer, request.withdrawal_id)
        if existing_key is not None and existing_key['event_type'] == 'withdraw':
            return self.withdrawal_view(existing_key, duplicate=True, tx=tx)
        target = self._find_target(tx, buyer, request)
        prior_withdrawal = self._withdrawal_for(tx, buyer, target['event_key'])
        if prior_withdrawal is not None:
            # 同一认可的撤回无论用哪个撤回键都只生效一次。
            return self.withdrawal_view(prior_withdrawal, duplicate=True, tx=tx)
        document = encoded({'reason': request.note, 'target_endorsement': target['event_key'],
                            'request_id': request.request_id, 'lot_reference': target['lot_reference']})
        try:
            tx.save_endorsement_event(buyer_principal=buyer, event_key=request.withdrawal_id,
                                      event_type='withdraw', endorsement_key=target['event_key'],
                                      request_id=request.request_id, subject=target['subject'],
                                      lot_reference=target['lot_reference'], happened=happened, document=document)
        except sqlite3.IntegrityError:
            winner = tx.endorsement_event(buyer, request.withdrawal_id)
            return self.withdrawal_view(winner, duplicate=True, tx=tx)
        withdrawal = tx.endorsement_event(buyer, request.withdrawal_id)
        return self.withdrawal_view(withdrawal, duplicate=False, tx=tx)

    def withdrawal_view(self, event, duplicate, tx=None):
        view = {'withdrawal_id': event['event_key'], 'action_id': event['event_key'],
                'endorsement_id': event['endorsement_key'], 'request_id': event['request_id'],
                'lot_reference': event['lot_reference'], 'status': 'withdrawn',
                'recorded_at': event['happened'], 'duplicate': duplicate,
                'effect': 'deactivated_for_new_inquiries'}
        if tx is not None:
            target_event = tx.endorsement_event(event['principal'], event['endorsement_key'])
            if target_event is not None and target_event['event_type'] == 'endorse':
                basis = (json.loads(target_event['document']).get('basis') or {})
                # 只内嵌原始选批依据快照，不再回嵌撤回视图，避免循环引用。
                view['original_basis'] = basis
                view['endorsement'] = {'endorsement_id': target_event['event_key'],
                                       'request_id': target_event['request_id'],
                                       'lot_reference': target_event['lot_reference'],
                                       'status': 'withdrawn', 'recorded_at': target_event['happened'],
                                       'basis': basis, 'selection_basis': basis}
        return view

    # ------------------------------------------------------------------ 查询
    def view_from_event(self, tx, event, duplicate=False):
        document = json.loads(event['document'])
        basis = document.get('basis') or {}
        withdrawal = self._withdrawal_for(tx, event['principal'], event['event_key'])
        status = 'withdrawn' if withdrawal else 'active'
        view = {
            'endorsement_id': event['event_key'], 'action_id': event['event_key'],
            'principal': event['principal'], 'request_id': event['request_id'],
            'subject': event['subject'], 'lot_reference': event['lot_reference'],
            'identifier': event['lot_reference'], 'status': status,
            'endorsed': status == 'active', 'approved': status == 'active',
            'recorded_at': event['happened'], 'duplicate': duplicate,
            'basis': basis, 'selection_basis': basis, 'reason': basis.get('basis_text'),
            'note': document.get('note'),
            'withdrawal': self.withdrawal_view(withdrawal, True) if withdrawal else None,
        }
        return view

    def list_views(self, tx, buyer, *, request_id=None, subject=None):
        rows = tx.endorsement_events(buyer, subject=subject)
        endorsements = [row for row in rows if row['event_type'] == 'endorse']
        views = []
        for event in endorsements:
            if request_id is not None and event['request_id'] != request_id:
                continue
            views.append(self.view_from_event(tx, event))
        views.sort(key=lambda view: (view['recorded_at'], view['endorsement_id']))
        return views

    # ------------------------------------------------------------------ 裁定
    def adjudicate(self, tx, buyer, subject, at, entries, catalog_marker=None):
        events = tx.endorsement_events(buyer, subject=subject, at=at)
        endorse_events = [row for row in events if row['event_type'] == 'endorse']
        withdrawals = {}
        for row in events:
            if row['event_type'] == 'withdraw':
                withdrawals.setdefault(row['endorsement_key'], row)
        rollbacks = tx.catalog_rollbacks(at)
        latest_rollback_generation = rollbacks[0]['generation'] if rollbacks else None
        by_reference = {entry.lot_reference: entry for entry in entries}
        verdicts = []
        for event in endorse_events:
            document = json.loads(event['document'])
            basis = document.get('basis') or {}
            reference = event['lot_reference']
            anchor_generation = basis.get('catalog_generation') or 0
            anchor_key = basis.get('formula_key') or f'lot:{reference}'
            group = basis.get('proof_group')
            proof_status = basis.get('proof_status')
            code = 'active'
            effective = True
            if event['event_key'] in withdrawals:
                code, effective = 'withdrawn', False
            elif latest_rollback_generation is not None and latest_rollback_generation > int(anchor_generation or 0):
                code, effective = 'catalog_rolled_back', False
            else:
                entry = by_reference.get(reference)
                if entry is None:
                    code, effective = 'lot_absent', False
                else:
                    provenance = getattr(entry, 'provenance', None)
                    current_key = formula_key_for(reference, provenance)
                    if current_key != anchor_key:
                        code, effective = 'formula_changed', False
                    elif provenance is not None and provenance.proof_complete is False:
                        code, effective = 'proof_incomplete', False
                        proof_status = provenance.proof_status or proof_status
                    if entry is not None:
                        group = (provenance.proof_group if provenance and provenance.proof_group else None) or entry.coating_family
                        if provenance is not None and provenance.proof_status:
                            proof_status = provenance.proof_status
            verdicts.append(EndorsementVerdict(
                endorsement_id=event['event_key'], request_id=event['request_id'],
                lot_reference=reference, effective=effective, code=code,
                reason=VERDICT_TEXT[code], group=group, endorsed_at=event['happened'],
                proof_status=proof_status, formula_key=anchor_key,
                rank=basis.get('rank'), basis_text=basis.get('basis_text')))
        verdicts.sort(key=lambda verdict: (verdict.endorsed_at, verdict.endorsement_id))
        return EndorsementAdjudication(as_of=at, subject=subject, principal=buyer, verdicts=tuple(verdicts))
