from dataclasses import dataclass, field


@dataclass(frozen=True)
class StockBundlesCandidate:
    entry: object
    match: object
    feature: object

    @property
    def lot_reference(self):
        return self.entry.lot_reference


@dataclass(frozen=True)
class StockBundlesLine:
    candidate: StockBundlesCandidate
    quantity: int
    reason: str

    def describe(self):
        coating_record = self.candidate.entry
        return {'identifier': coating_record.lot_reference, 'title': coating_record.coating_name, 'source': coating_record.source,
                'district': coating_record.storage_zone, 'category': coating_record.substrate_family, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': coating_record.stocked_litres, 'litres': coating_record.package_litres,
                'until': coating_record.salable_until, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class StockBundlesDecision:
    lines: tuple[StockBundlesLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class StockBundlesDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict
