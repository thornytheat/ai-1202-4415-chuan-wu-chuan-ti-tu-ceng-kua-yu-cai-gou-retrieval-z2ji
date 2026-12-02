from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class QuoteManifestAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None

    @classmethod
    def read(cls, quote_summary_payload):
        lot_register_row = as_object(quote_summary_payload, 'feedback')
        description = key(lot_register_row['note'], 'note', 400) if lot_register_row.get('note') else None
        kind = key(lot_register_row.get('kind'), 'kind')
        item = lot_register_row.get('item_id')
        return cls(key(lot_register_row.get('action_id'), 'action_id'), key(lot_register_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description)


@dataclass(frozen=True)
class QuoteManifestBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, freight_eta_observed):
        return sorted(section for section, expected in self.live_versions.items() if freight_eta_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}
