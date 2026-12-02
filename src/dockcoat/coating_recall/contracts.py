from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class CoatingRecallMatch:
    lot_reference: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {coating_name: round(freight_eta_value, 6) for coating_name, freight_eta_value in self.strengths}}


@dataclass(frozen=True)
class CoatingRecallRetrieval:
    matches: tuple[CoatingRecallMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, can_capacity_permitted):
    return {coating_reference: freight_eta_value for coating_reference, freight_eta_value in scores.items() if coating_reference in can_capacity_permitted
            and isfinite(freight_eta_value) and freight_eta_value > 0}
