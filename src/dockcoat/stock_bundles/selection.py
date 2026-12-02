from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import StockBundlesDecision, StockBundlesLine


def ordered(coating_candidates, penalty, endorsed=None):
    endorsed = endorsed or {}
    return sorted(coating_candidates, key=lambda item: (0 if item.lot_reference in endorsed else 1,
                                                       *penalty(item), -item.match.relevance, item.lot_reference))


def allocate(coating_candidates, limit, amount, reason, endorsed=None):
    remaining = amount
    accepted = []
    endorsed = endorsed or {}
    for coating_candidate in coating_candidates:
        allocated = min(remaining, coating_candidate.entry.stocked_litres)
        if allocated > 0:
            accepted.append(StockBundlesLine(coating_candidate, allocated, reason,
                                             endorsement=endorsed.get(coating_candidate.lot_reference)))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(dock_records, limit, quantity, why):
    return tuple(StockBundlesLine(item, quantity, why) for item in dock_records[:limit])


def diversify(dock_records, limit, per_group, attribute, penalty):
    remaining = list(dock_records)
    used = Counter()
    quote_summary_issued = []
    while remaining and len(quote_summary_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.lot_reference))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        quote_summary_issued.append(choice)
    return quote_summary_issued, dict(used)


def plan(coating_candidates, view, settings):
    if not coating_candidates:
        return StockBundlesDecision(reasons={'no_candidates': 1})
    return decide(coating_candidates, view, settings)


def decide(coating_candidates, view, settings):
    litres = view.demand.amount
    endorsed = {signal['lot_reference']: signal for signal in getattr(view, 'endorsements', ()) or ()}
    batches = ordered(coating_candidates, lambda item: ('mixed_lot' in item.entry.coating_flags, item.feature.value,
                                                -item.entry.stocked_litres, -item.entry.certificate_grade), endorsed)
    by_partner = {}
    for item in batches:
        by_partner.setdefault(item.entry.coating_family, []).append(item)
    # Coatings used on the same hull must share the partner's compatible batch family.
    alternates = []
    for partner, group in by_partner.items():
        formula, remaining = allocate(group, view.limit, litres, 'compatible_coat_batch', endorsed)
        latest = max((line.candidate.feature.value for line in formula), default=0)
        endorsed_family = any(line.candidate.lot_reference in endorsed for line in formula)
        alternates.append((0 if endorsed_family else 1, remaining, latest, len(formula), partner, formula))
    # 有效认可先在族间给出确定性偏好；无认可时首键恒定，原有业务裁决顺序不变。
    _, missing, latest, _, partner, formula = min(alternates, key=lambda choice: choice[:5])
    return StockBundlesDecision(formula, 'lot_combined' if not missing else 'partial_quantity',
                    details={'batch_family': partner, 'unavailable_litres': missing, 'latest_delivery_hours': latest,
                             'endorsed_family': partner if any(line.endorsement for line in formula) else None})


def explain(plan, coating_candidates, view):
    containers = Counter()
    for liquid in plan.lines:
        containers[liquid.candidate.entry.coating_family] += liquid.quantity
    durations = sorted({choice.feature.value for choice in coating_candidates})
    return {'ordered_litres_by_family':dict(containers),'freight_estimate_hours':durations,
            'active_paint_batches':len(coating_candidates)}
