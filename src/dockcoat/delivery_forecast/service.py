from .history import freshness, partition_observations, reconcile, select, selection_counts


class DeliveryForecastObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, lot_register_transaction, quote_summary_form):
        latest = lot_register_transaction.edition('observations')
        lot_register_rows, quote_summary_rejects = reconcile(latest.value or (), quote_summary_form.get('rows'))
        actual = lot_register_transaction.append('observations', quote_summary_form.get('expected_generation'), quote_summary_form.get('effective_at'), lot_register_rows)
        return {'edition': actual.marker, 'stored': len(lot_register_rows), 'rejected': quote_summary_rejects}

    def at(self, lot_register_transaction, coating_entries, as_of):
        published = lot_register_transaction.edition('observations', at=as_of)
        grouped = partition_observations(published, coating_entries)
        values = {}
        for item in coating_entries:
            series = grouped[item.lot_reference]
            values[item.lot_reference] = select(series, as_of, item.standard_lead_hours, self.settings)
        return published.marker, values
