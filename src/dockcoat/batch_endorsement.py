"""兼容入口：批次认可功能也可以作为 batch_endorsement 模块导入。"""

from .endorsement.contracts import (
    EndorsementRequest as BatchEndorsementRequest,
    WithdrawalRequest as BatchWithdrawalRequest,
    is_endorsement_kind,
    is_withdrawal_kind,
)
from .endorsement.service import EndorsementService as BatchEndorsementService
from .endorsement.service import EndorsementAdjudication as BatchEndorsementAdjudication

__all__ = [
    'BatchEndorsementRequest', 'BatchWithdrawalRequest', 'BatchEndorsementService',
    'BatchEndorsementAdjudication', 'is_endorsement_kind', 'is_withdrawal_kind',
]
