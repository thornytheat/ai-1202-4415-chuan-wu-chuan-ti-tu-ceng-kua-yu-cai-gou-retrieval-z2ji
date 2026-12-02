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
    endorsement: dict | None = None

    def describe(self):
        coating_record = self.candidate.entry
        provenance = getattr(coating_record, 'provenance', None)
        formula_key = provenance.formula_key if provenance is not None and provenance.formula_key else f'lot:{coating_record.lot_reference}'
        selection_basis = {
            'allocation_reason': self.reason,
            'allocation_reason_label': {'compatible_coat_batch': '同组兼容批次组合分配'}.get(self.reason, self.reason),
            'rank_evidence': self.candidate.match.describe(),
            'delivery': self.candidate.feature.describe(),
            'allocated_litres': self.quantity,
            'stocked_litres': coating_record.stocked_litres,
            'compatible_family': coating_record.coating_family,
            'valid_window': [coating_record.salable_from, coating_record.salable_until],
            'formula_key': formula_key,
            'proof_complete': provenance.proof_complete if provenance is not None else None,
            'proof_status': provenance.proof_status if provenance is not None else None,
        }
        return {'identifier': coating_record.lot_reference, 'title': coating_record.coating_name, 'source': coating_record.source,
                'district': coating_record.storage_zone, 'category': coating_record.substrate_family, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': coating_record.stocked_litres, 'litres': coating_record.package_litres,
                'until': coating_record.salable_until, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe(), 'selection_basis': selection_basis,
                'endorsement': self.endorsement, 'endorsed': self.endorsement is not None,
                'approved': self.endorsement is not None}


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
    endorsements: tuple[dict, ...] = ()
