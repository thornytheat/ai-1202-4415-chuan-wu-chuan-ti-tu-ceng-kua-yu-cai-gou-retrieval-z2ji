from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class LotRegistryCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, lot_register_transaction, quote_summary_form):
        coating_ref = key(quote_summary_form.get('draft'),'draft')
        parent = whole(quote_summary_form.get('expected_generation'),'expected_generation')
        can_capacity_target = lot_register_transaction.edition('catalog',generation=parent)
        if can_capacity_target.generation != parent:
            raise Problem('unknown_generation',str(parent),404)
        ledger = lot_register_transaction.edition('catalog').generation
        if parent != ledger and lot_register_transaction.sql.execute('SELECT draft_id FROM drafts WHERE draft_id=?',(coating_ref,)).fetchone() is None:
            raise Problem('stale_generation',f'catalog head is {ledger}',409)
        stored, faults, members = consolidate(quote_summary_form.get('changes'),can_capacity_target.value or {})
        review = {'updates':members,'snapshot':stored,'refused':faults}
        lot_register_transaction.draft(coating_ref,parent,review)
        return {'base':parent,'draft':coating_ref,'updated':members,'rejected':faults}

    def publish(self, lot_register_transaction, quote_summary_form):
        coating_candidate = key(quote_summary_form.get('draft'),'draft')
        effective = whole(quote_summary_form.get('effective_at'),'effective_at')
        checkpoint = lot_register_transaction.prepared(coating_candidate)
        if checkpoint[2] is not None:
            coating_cycle_current = lot_register_transaction.edition('catalog',generation=checkpoint[2])
            if coating_cycle_current.starts == effective:
                return {'draft':coating_candidate,'edition':coating_cycle_current.marker}
            raise Problem('publication_conflict',coating_candidate,409)
        lot_register_data = checkpoint[1]
        if not lot_register_data.get('updates'):
            raise Problem('no_catalog_changes','the catalog has no acceptable entries in this update',409)
        applied = lot_register_transaction.append('catalog',checkpoint[0],effective,lot_register_data['snapshot'])
        lot_register_transaction.mark_promoted(coating_candidate,applied.generation)
        return {'draft':coating_candidate, 'edition': applied.marker}

    def restore(self, lot_register_transaction, quote_summary_form):
        desired = whole(quote_summary_form.get('target_generation'), 'target_generation', 1)
        baseline = lot_register_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = lot_register_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        lot_register_edition = lot_register_transaction.append('catalog', quote_summary_form.get('expected_generation'), quote_summary_form.get('effective_at'), head)
        # 回滚是新的信任边界：早于本次回滚锚定的批次认可不得继续影响新询价。
        lot_register_transaction.record_catalog_rollback(
            lot_register_edition.generation, desired, lot_register_edition.starts,
            lot_register_edition.starts, {'target_generation': desired, 'source_generation': latest.generation})
        return {'restored_from': desired, 'edition': lot_register_edition.marker}

    def at(self, lot_register_transaction, at):
        lot_register_version = lot_register_transaction.edition('catalog', at=at)
        return lot_register_version.marker, self.snapshots.load(lot_register_version)
