from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, DeliveryForecastFeature, DeliveryForecastObservation


def reconcile(existing, supplied):
    from itertools import groupby

    lot_register = {DeliveryForecastObservation(**lot_register_data).unique_key: lot_register_data for lot_register_data in existing}
    invalid = []
    changes = []
    for offset, quote_summary_form in enumerate(many(supplied, 'rows'), start=1):
        try:
            lot_register_row = DeliveryForecastObservation.read(quote_summary_form)
        except Problem as rejected:
            invalid.append(dict(row=offset, reason=rejected.code))
            continue
        changes.append((lot_register_row.unique_key, offset, asdict(lot_register_row)))
    for coating_ref, batch in groupby(sorted(changes, key=lambda change: change[:2]), key=lambda change: change[0]):
        gathered = list(batch)
        representative = gathered[0][2]
        if (coating_ref in lot_register and lot_register[coating_ref] != representative) or any(answer != representative for _, _, answer in gathered):
            invalid += [dict(row=offset, reason='conflicting_observation') for _, offset, _ in gathered]
        else:
            lot_register[coating_ref] = representative
    return [lot_register[coating_ref] for coating_ref in sorted(lot_register)], sorted(invalid, key=lambda issue: issue['row'])


def normalized(lot_register_row, settings):
    if lot_register_row.schema == 2 and lot_register_row.unit == CURRENT:
        freight_eta_value = lot_register_row.value
    elif lot_register_row.schema == 1 and lot_register_row.unit == LEGACY:
        freight_eta_value = lot_register_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= freight_eta_value <= settings['signal_max']:
        return None
    return round(freight_eta_value, 8)


def select(lot_register_history, at, freight_eta_baseline, settings):
    published = tuple(filter(lambda lot_register_row: lot_register_row.received <= at and lot_register_row.sampled <= at, lot_register_history))
    boundary = at - settings['feature_ttl']
    if all(item.sampled <= boundary for item in published):
        reason = 'expired_observation' if published else 'no_observation_as_of'
        return DeliveryForecastFeature(freight_eta_baseline, 'baseline', None, reason)
    distribution = [(item, normalized(item,settings)) for item in published if item.sampled > boundary]
    valid = [(item, float(estimate)) for item, estimate in distribution if estimate is not None]
    if valid:
        return live_feature(valid,at,settings)
    return DeliveryForecastFeature(freight_eta_baseline,'baseline',None,'incompatible_schema')


def live_feature(usable, at, settings):
    from math import exp2, fsum

    distinct = {}
    for lot_register_row, freight_eta_value in sorted(usable, key=lambda item: (item[0].sampled, item[0].received, item[0].schema, item[0].origin)):
        distinct[lot_register_row.sampled] = (lot_register_row, freight_eta_value)
    quote_summary_issued = [distinct[sample] for sample in sorted(distinct, reverse=True)[:3]]
    newest = quote_summary_issued[0][0].sampled
    weighted = [exp2(-(newest - lot_register_row.sampled) / settings['half_life']) for lot_register_row, _ in quote_summary_issued]
    aggregate = fsum(freight_eta_value * weight for (_, freight_eta_value), weight in zip(quote_summary_issued, weighted)) / fsum(weighted)
    return DeliveryForecastFeature(round(aggregate, 8), 'weighted', at - newest, None,
                   tuple((lot_register_row.origin, lot_register_row.sampled) for lot_register_row, _ in quote_summary_issued))


def partition_observations(lot_register_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    coating_candidates = {coating.lot_reference: [] for coating in requested}
    for snapshot in lot_register_version.value or ():
        coating_ref = snapshot['lot_reference']
        if coating_ref in coating_candidates:
            coating_candidates[coating_ref].append(DeliveryForecastObservation(**snapshot))
    return coating_candidates


def selection_counts(freight_eta_signals):
    active = {key: freight_eta_feature for key, freight_eta_feature in freight_eta_signals.items() if freight_eta_feature.reason is None}
    unavailable = [key for key in sorted(freight_eta_signals) if key not in active]
    report = {'unconfirmed_carrier_estimate': unavailable}
    measured = sorted(item.value for item in active.values())
    report['coating_freight_hours'] = {'minimum':measured[0], 'maximum':measured[-1]} if measured else None
    freight = sorted((item.value,coating_ref) for coating_ref,item in sorted(freight_eta_signals.items()))
    report['available_for_same_day_collection'] = [coating_ref for elapsed,coating_ref in freight if elapsed<=8]
    report['freight_gt_one_day'] = [coating_ref for elapsed,coating_ref in freight if elapsed>=24]
    newest = min((freight_eta_value.age for freight_eta_value in active.values() if freight_eta_value.age is not None),default=None)
    report['most_recent_coating_update_seconds'] = newest
    return report


def freshness(freight_eta_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(freight_eta_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}
