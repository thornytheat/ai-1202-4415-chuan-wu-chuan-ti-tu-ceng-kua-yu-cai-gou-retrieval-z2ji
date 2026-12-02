from dataclasses import dataclass

from ..provenance import Provenance, extract_provenance
from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'litres'


def words(lot_register_row, field, default=None):
    supplied = lot_register_row.get(field, [] if default is None else default)
    return tuple(sorted({key(freight_eta_value, field) for freight_eta_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class LotRegistryEntry:
    lot_reference: str
    coating_name: str
    material_certificate: str
    source: str
    storage_zone: str
    substrate_family: str
    formulation_labels: tuple[str, ...]
    purchase_roles: tuple[str, ...]
    salable_from: int
    salable_until: int
    stocked_litres: int
    package_litres: float
    standard_lead_hours: float
    certificate_grade: float
    coating_flags: tuple[str, ...]
    coating_family: str
    provenance: Provenance | None = None

    @classmethod
    def read(cls, raw):
        lot_register_row = as_object(raw, 'catalog entry')
        opens = whole(lot_register_row.get('opens'), 'opens')
        closes = whole(lot_register_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            lot_reference=key(lot_register_row.get('identifier'), 'identifier'), coating_name=key(lot_register_row.get('title'), 'title', 240),
            material_certificate=key(lot_register_row.get('detail'), 'detail', 3000), source=key(lot_register_row.get('source'), 'source'),
            storage_zone=key(lot_register_row.get('district'), 'district'), substrate_family=key(lot_register_row.get('category'), 'category'),
            formulation_labels=words(lot_register_row, 'tags'), purchase_roles=words(lot_register_row, 'audience', ['public']),
            salable_from=opens, salable_until=closes, stocked_litres=whole(lot_register_row.get('capacity'), 'capacity', 0, 1_000_000),
            package_litres=number(lot_register_row.get(MEASURE), MEASURE), standard_lead_hours=number(lot_register_row.get('fallback'), 'fallback'),
            certificate_grade=number(lot_register_row.get('quality'), 'quality', 0.0, 1.0), coating_flags=words(lot_register_row, 'flags'),
            coating_family=key(lot_register_row.get('partner', lot_register_row.get('source')), 'partner'),
            provenance=extract_provenance(lot_register_row),
        )

    @classmethod
    def from_snapshot(cls, lot_register_row):
        document = dict(lot_register_row)
        provenance = document.get('provenance')
        if isinstance(provenance, dict):
            document['provenance'] = Provenance(**{field: provenance.get(field) for field in Provenance.__dataclass_fields__})
        return cls(**(document | {field: tuple(lot_register_row[field]) for field in ('formulation_labels', 'purchase_roles', 'coating_flags')}))


@dataclass(frozen=True)
class LotRegistryChange:
    row: int
    lot_reference: str
    sequence: int
    entry: LotRegistryEntry | None
