"""复数命名兼容入口：dockcoat.endorsements 与 dockcoat.endorsement 指向同一子系统。"""

from .endorsement import (
    ENDORSE_KINDS,
    WITHDRAW_KINDS,
    EndorsementAdjudication,
    EndorsementRequest,
    EndorsementService,
    EndorsementVerdict,
    WithdrawalRequest,
    is_endorsement_kind,
    is_withdrawal_kind,
)

__all__ = [
    'ENDORSE_KINDS', 'WITHDRAW_KINDS', 'EndorsementRequest', 'WithdrawalRequest',
    'EndorsementService', 'EndorsementAdjudication', 'EndorsementVerdict',
    'is_endorsement_kind', 'is_withdrawal_kind',
]
