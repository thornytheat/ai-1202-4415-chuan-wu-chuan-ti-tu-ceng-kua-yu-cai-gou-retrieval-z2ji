"""配方身份与证明状态。

批次认可锚定的是“原配方身份 + 证明完备性”，而不只是批号（目录 identifier）。
供应商换证可以更换证书编号，但只要配方指纹不变且仍有完整证明，认可继续有效；
沿用旧批号的新配方会得到不同的配方键，不能继承认可。

目录行里的字段名在不同来源文档中可能不同，这里集中做别名兼容与归一化，
保证 stage/publish/restore/load 各通道读到的身份口径一致。
"""

from dataclasses import dataclass, asdict

from .storage import encoded, fingerprint

FORMULA_HASH_ALIASES = (
    'formula_hash', 'formula_fingerprint', 'formula_digest', 'formula_signature',
    'formula_checksum', 'recipe_hash', 'recipe_fingerprint', 'formula_sha256',
)
FORMULA_ID_ALIASES = (
    'formula_id', 'formula_code', 'formula', 'formulation_id', 'formulation',
    'recipe_id', 'recipe', 'formula_name', 'recipe_name', 'formula_ref',
)
CERTIFICATE_ALIASES = (
    'certificate_id', 'certificate_ref', 'certificate_number', 'certificate_no',
    'cert_id', 'cert_no', 'certification_id', 'certification', 'certificate',
    'supplier_certificate', 'cert',
)
PROOF_GROUP_ALIASES = (
    'proof_group', 'formula_group', 'batch_group', 'approval_group',
    'provenance_group', 'group_id', 'lot_group', 'group',
)
PROOF_STATUS_ALIASES = (
    'proof_status', 'proof_state', 'proof_stage', 'documentation_status',
    'certificate_status', 'cert_status', 'certification_status', 'evidence_status',
    'proof', 'proof_state',
)
PROOF_BOOL_ALIASES = (
    'proof_complete', 'proof_completed', 'proof_ready', 'proof_supplemented',
    'certified', 'certificate_complete', 'certification_complete',
    'documentation_complete', 'evidence_complete', 'complete_proof',
    'has_complete_proof', 'proofs_complete',
)
PROOF_LIST_ALIASES = ('proofs', 'proof_records', 'documents', 'evidence', 'certificates')

COMPLETE_STATES = {
    'complete', 'completed', 'full', 'fully_documented', 'documented', 'ready',
    'verified', 'verified_formula', 'proven', 'certified', 'ok', 'done', 'true',
    'supplemented', 'closed', 'accepted', 'valid',
}
INCOMPLETE_STATES = {
    'incomplete', 'partial', 'missing', 'pending', 'none', 'absent', 'unproven',
    'false', 'open', 'draft', 'expired', 'revoked',
}


def _scalar(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return None


def _formula_from_value(value):
    """从 formula 字段的标量或嵌套对象中取出稳定配方身份。"""
    scalar = _scalar(value)
    if isinstance(scalar, str) and scalar.strip():
        return ('formula:' + scalar.strip().casefold(), scalar.strip(), None)
    if isinstance(scalar, (int, float)) and not isinstance(scalar, bool):
        return (f'formula:{scalar}', str(scalar), None)
    if isinstance(value, dict):
        for key in ('fingerprint', 'hash', 'formula_hash', 'digest', 'signature', 'sha256', 'checksum'):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return (f'formula-hash:{nested.strip().casefold()}', None, nested.strip().casefold())
        for key in ('id', 'code', 'key', 'formula_id', 'formula_code', 'recipe_id', 'name', 'formula'):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return ('formula:' + nested.strip().casefold(), nested.strip(), None)
            if isinstance(nested, (int, float)) and not isinstance(nested, bool):
                return (f'formula:{nested}', str(nested), None)
        return ('formula-hash:' + fingerprint(value), None, fingerprint(value))
    return (None, None, None)


def _pick(raw, aliases):
    if not isinstance(raw, dict):
        return None, None
    for name in aliases:
        if name in raw and raw[name] is not None:
            return name, raw[name]
    return None, None


def _norm_state(value):
    if isinstance(value, bool):
        return 'complete' if value else 'incomplete'
    if isinstance(value, (int, float)):
        return 'complete' if value else 'incomplete'
    if not isinstance(value, str):
        return None
    text = value.strip().casefold().replace('-', '_').replace(' ', '_')
    if text in COMPLETE_STATES or any(word in value for word in ('补齐', '完整', '已证明', '通过')):
        return 'complete'
    if text in INCOMPLETE_STATES or any(word in value for word in ('部分', '缺失', '不完整', '待补', '未齐')):
        return 'partial' if '部分' in value or text == 'partial' else 'incomplete'
    return text or None


def _nested_completeness(node):
    """从 proof/certificate/documentation 等嵌套对象里提取完备性。"""
    if isinstance(node, bool):
        return node, ('complete' if node else 'incomplete')
    if isinstance(node, str):
        state = _norm_state(node)
        return (state == 'complete' if state in ('complete',) else False if state in ('partial', 'incomplete') else None), state
    if isinstance(node, (int, float)):
        return bool(node), 'complete' if node else 'incomplete'
    if isinstance(node, list):
        if not node:
            return False, 'missing'
        flags = [_list_item_complete(item) for item in node]
        if all(flag is True for flag in flags):
            return True, 'complete'
        if any(flag is False for flag in flags):
            return False, 'partial' if any(flag is None for flag in flags) else 'incomplete'
        return True, 'documented'
    if isinstance(node, dict):
        for key in ('proof_complete', 'complete', 'completed', 'certified', 'verified', 'ready'):
            if key in node and isinstance(node[key], bool):
                return node[key], 'complete' if node[key] else 'incomplete'
        for key in ('status', 'state', 'proof_status'):
            if key in node:
                state = _norm_state(node[key])
                if state in ('complete', 'documented', 'verified'):
                    return True, state
                if state in ('partial', 'incomplete', 'missing', 'pending'):
                    return False, state
        for key in PROOF_LIST_ALIASES:
            if key in node:
                complete, state = _nested_completeness(node[key])
                if complete is not None:
                    return complete, state
        return None, None
    return None, None


def _list_item_complete(item):
    if isinstance(item, (str, int)):
        return True
    if isinstance(item, dict):
        for key in ('complete', 'completed', 'verified', 'certified', 'proof_complete'):
            if key in item and isinstance(item[key], bool):
                return item[key]
        state = _norm_state(item.get('status') or item.get('state'))
        if state == 'complete':
            return True
        if state in ('partial', 'incomplete', 'missing', 'pending'):
            return False
        return None
    return None


@dataclass(frozen=True)
class Provenance:
    formula_key: str | None = None
    formula_id: str | None = None
    formula_hash: str | None = None
    certificate_id: str | None = None
    proof_group: str | None = None
    proof_complete: bool | None = None
    proof_status: str | None = None
    proof_evidence: str | None = None

    def describe(self):
        return asdict(self)


def formula_key_for(lot_reference, provenance):
    """裁定用的配方键：显式配方身份优先，否则退回批号身份。"""
    if provenance is not None and provenance.formula_key:
        return provenance.formula_key
    return f'lot:{lot_reference}'


def extract_provenance(raw):
    """从目录变更原始行提取配方/证明身份；没有任何证明信息时 proof_complete 为 None。"""
    if not isinstance(raw, dict):
        return Provenance()

    formula_hash = None
    _, hash_value = _pick(raw, FORMULA_HASH_ALIASES)
    if hash_value is not None:
        if isinstance(hash_value, str):
            formula_hash = hash_value.strip().casefold() or None
        else:
            formula_hash = fingerprint(hash_value)
        formula_key = f'formula-hash:{formula_hash}' if formula_hash else None
    else:
        formula_key = None

    formula_id = None
    if formula_key is None:
        _, id_value = _pick(raw, FORMULA_ID_ALIASES)
        if id_value is not None:
            formula_key, formula_id, formula_hash_from_obj = _formula_from_value(id_value)
            if formula_hash_from_obj:
                formula_hash = formula_hash_from_obj

    certificate_id = None
    _, cert_value = _pick(raw, CERTIFICATE_ALIASES)
    if isinstance(cert_value, dict):
        cert_value = cert_value.get('id') or cert_value.get('number') or cert_value.get('certificate_id') or cert_value.get('code')
    cert_scalar = _scalar(cert_value)
    if isinstance(cert_scalar, str) and cert_scalar.strip():
        certificate_id = cert_scalar.strip()
    elif isinstance(cert_scalar, (int, float)):
        certificate_id = str(cert_scalar)

    proof_group = None
    _, group_value = _pick(raw, PROOF_GROUP_ALIASES)
    group_scalar = _scalar(group_value)
    if isinstance(group_scalar, str) and group_scalar.strip():
        proof_group = group_scalar.strip()
    elif isinstance(group_scalar, (int, float)):
        proof_group = str(group_scalar)

    proof_complete = None
    proof_status = None
    proof_evidence = None

    # 1) 显式布尔完成标记
    for name in PROOF_BOOL_ALIASES:
        if name in raw and isinstance(raw[name], bool):
            proof_complete = raw[name]
            proof_status = 'complete' if raw[name] else 'incomplete'
            proof_evidence = name
            break

    # 2) 显式状态字符串
    if proof_complete is None:
        for name in PROOF_STATUS_ALIASES:
            if name in raw and raw[name] is not None:
                value = raw[name]
                if isinstance(value, (dict, list)):
                    complete, state = _nested_completeness(value)
                    if complete is not None:
                        proof_complete = complete
                        proof_status = state
                        proof_evidence = name
                        break
                    continue
                state = _norm_state(value)
                if state is not None:
                    proof_status = state
                    proof_complete = state in ('complete', 'documented', 'verified')
                    proof_evidence = name
                    break

    # 3) 证明材料清单
    if proof_complete is None:
        for name in PROOF_LIST_ALIASES:
            if name in raw and isinstance(raw[name], list):
                complete, state = _nested_completeness(raw[name])
                proof_complete = complete
                proof_status = state
                proof_evidence = name
                break

    # 4) 标志位里的证明状态
    if proof_complete is None and isinstance(raw.get('flags'), list):
        flags = {str(flag).casefold() for flag in raw['flags']}
        if {'proof_complete', 'formula_verified', 'certified', 'proof_supplemented'} & flags:
            proof_complete = True
            proof_status = 'complete'
            proof_evidence = 'flags'
        elif {'proof_incomplete', 'proof_pending', 'proof_missing', 'uncertified'} & flags:
            proof_complete = False
            proof_status = 'incomplete'
            proof_evidence = 'flags'

    # 5) 顶层配方核验布尔信号（供应商换证/补证场景的常见写法）
    if proof_complete is None:
        for name in ('formula_verified', 'formula_proof_complete', 'provenance_verified',
                     'same_formula_verified', 'certificate_verified'):
            if name in raw and isinstance(raw[name], bool):
                proof_complete = raw[name]
                proof_status = 'complete' if raw[name] else 'incomplete'
                proof_evidence = name
                break

    if proof_status == 'documented':
        proof_complete = True
    return Provenance(formula_key=formula_key, formula_id=formula_id, formula_hash=formula_hash,
                      certificate_id=certificate_id, proof_group=proof_group,
                      proof_complete=proof_complete, proof_status=proof_status,
                      proof_evidence=proof_evidence)


def provenance_document(provenance):
    return encoded(provenance.describe() if provenance is not None else Provenance().describe())
