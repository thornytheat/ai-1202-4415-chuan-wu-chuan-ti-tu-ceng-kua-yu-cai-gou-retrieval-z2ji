"""批次认可与撤回的请求约定。

认可挂在已签发的涂层询价回执（request_id）的某个呈现批次（item_id）上；
撤回用独立的幂等键（withdrawal_id/action_id），同一笔撤回并发重试只生效一次。
字段名同时兼容反馈通道与独立认可接口的常见写法。
"""

from dataclasses import dataclass

from ..storage import Problem, as_object, fingerprint, key, whole

# 走反馈通道时被视为“认可批次”的 kind。acknowledge 是既有字典里的正式动作。
ENDORSE_KINDS = frozenset({
    'acknowledge', 'endorse', 'endorsement', 'approve', 'approval',
    'batch_endorsement', 'batch_approval', 'recognize', '认可', '批次认可',
})

# 走反馈通道时被视为“撤回认可”的 kind。
WITHDRAW_KINDS = frozenset({
    'withdraw', 'withdrawal', 'revoke', 'retract', 'cancel', 'cancel_endorsement',
    'withdraw_acknowledge', 'withdraw_acknowledgement', 'withdraw_acknowledgment',
    'withdraw_approval', 'withdraw_endorsement', 'revoke_acknowledgement',
    'revoke_acknowledgment', 'revoke_endorsement', '撤回', '撤回认可', '误认撤回',
})

ENDORSEMENT_ID_ALIASES = (
    'endorsement_id', 'approval_id', 'endorse_id', 'recognition_id', 'event_id', 'action_id',
)
WITHDRAWAL_ID_ALIASES = (
    'withdrawal_id', 'revoke_id', 'withdraw_id', 'retraction_id', 'cancel_id', 'event_id', 'action_id',
)
TARGET_ENDORSEMENT_ALIASES = (
    'endorsement_id', 'endorsement_action_id', 'target_endorsement_id', 'approval_id',
    'reference_action_id', 'original_action_id', 'source_action_id', 'acknowledge_action_id',
    'target_action_id', 'endorse_id',
)
ITEM_ID_ALIASES = ('item_id', 'lot_reference', 'identifier', 'batch_id', 'lot_id')
NOTE_ALIASES = ('note', 'reason', 'basis_note', 'comment', 'remark')


def _identifier(raw, aliases, label, required=True):
    for name in aliases:
        value = raw.get(name)
        if value is not None and str(value).strip():
            return key(value, label)
    if required:
        raise Problem('invalid_text', f'{label} is required', 400)
    return ''


def _note(raw):
    for name in NOTE_ALIASES:
        value = raw.get(name)
        if isinstance(value, str) and value.strip():
            return key(value, 'note', 400)
        if isinstance(value, dict):
            return key(fingerprint(value), 'note', 400)
    basis = raw.get('basis')
    if isinstance(basis, str) and basis.strip():
        return key(basis, 'basis', 400)
    if isinstance(basis, dict):
        text = basis.get('basis_text') or basis.get('reason') or fingerprint(basis)
        return key(str(text), 'basis', 400)
    return None


def _event_time(raw):
    for name in ('happened', 'at', 'event_at', 'recorded_at', 'received_at'):
        if name in raw and raw[name] is not None:
            return whole(raw[name], name, high=9_007_199_254_740_991)
    return None


def derive_key(prefix, payload):
    return f'{prefix}-{fingerprint(payload)[:20]}'


@dataclass(frozen=True)
class EndorsementRequest:
    endorsement_id: str
    request_id: str
    item_id: str
    note: str | None
    happened: int | None

    @classmethod
    def read(cls, raw):
        document = as_object(raw, 'endorsement request')
        request_id = key(document.get('request_id'), 'request_id')
        item_id = _identifier(document, ITEM_ID_ALIASES, 'item_id')
        endorsement_id = None
        for name in ENDORSEMENT_ID_ALIASES:
            value = document.get(name)
            if value is not None and str(value).strip():
                endorsement_id = key(value, 'endorsement_id')
                break
        if endorsement_id is None:
            endorsement_id = derive_key('endorsement', {'request_id': request_id, 'item_id': item_id})
        return cls(endorsement_id, request_id, item_id, _note(document), _event_time(document))


@dataclass(frozen=True)
class WithdrawalRequest:
    withdrawal_id: str
    endorsement_id: str | None
    request_id: str
    item_id: str
    note: str | None
    happened: int | None

    @classmethod
    def read(cls, raw):
        document = as_object(raw, 'withdrawal request')
        raw_request_id = document.get('request_id')
        request_id = key(raw_request_id, 'request_id') if raw_request_id is not None and str(raw_request_id).strip() else ''
        item_id = _identifier(document, ITEM_ID_ALIASES, 'item_id', required=False)
        withdrawal_id = None
        for name in WITHDRAWAL_ID_ALIASES:
            value = document.get(name)
            if value is not None and str(value).strip():
                withdrawal_id = key(value, 'withdrawal_id')
                break
        target = None
        for name in TARGET_ENDORSEMENT_ALIASES:
            value = document.get(name)
            if value is not None and str(value).strip():
                target = key(value, 'endorsement_id')
                break
        if withdrawal_id is None:
            withdrawal_id = derive_key('withdrawal', {'endorsement_id': target, 'request_id': request_id, 'item_id': item_id})
        return cls(withdrawal_id, target, request_id, item_id, _note(document), _event_time(document))


def feedback_kind(raw):
    if not isinstance(raw, dict):
        return None
    kind = raw.get('kind')
    return key(kind, 'kind') if isinstance(kind, str) and kind.strip() else None


def is_endorsement_kind(kind):
    return kind in ENDORSE_KINDS or (isinstance(kind, str) and kind.casefold() in {k.casefold() for k in ENDORSE_KINDS})


def is_withdrawal_kind(kind):
    return kind in WITHDRAW_KINDS or (isinstance(kind, str) and kind.casefold() in {k.casefold() for k in WITHDRAW_KINDS})
