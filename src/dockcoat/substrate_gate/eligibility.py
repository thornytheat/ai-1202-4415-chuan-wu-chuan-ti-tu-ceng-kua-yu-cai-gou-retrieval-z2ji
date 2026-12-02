from collections import Counter, defaultdict

from ..coating_lexicon.contracts import fold


def active_policy(gates, at, buyer):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.salable_from <= at < gate.salable_until:
            continue
        if gate.kind == 'allow':
            buyer_principal, role = gate.subject.split(':', 1)
            if buyer_principal == buyer:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(coating, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for coating_name in ('identifier', 'source', 'district', 'category'):
        coating_hits = policies.get((coating_name, getattr(coating, {'identifier': 'lot_reference', 'district': 'storage_zone', 'category': 'substrate_family'}.get(coating_name, coating_name))))
        if coating_hits:
            return sorted(coating_hits)[0]
    return None


def prefilter(coating_entries, gates, formulation_order_terms, formulation_order_demand, at, settings):
    permissions, suspensions = active_policy(gates, at, formulation_order_demand.actor)
    visible = {coating_record.lot_reference: coating_record for coating_record in coating_entries if not permissions.isdisjoint(coating_record.purchase_roles)}
    policy_hold = {coating_ref: blocked(coating_record,suspensions) for coating_ref,coating_record in visible.items()}
    staged = {coating_ref: rule for coating_ref,rule in policy_hold.items() if rule}
    for coating_ref in visible.keys() - staged.keys():
        coating_record = visible[coating_ref]
        denial = structural_reason(coating_record,formulation_order_demand,formulation_order_terms,at)
        if not denial:
            denial = domain_reason(coating_record,formulation_order_demand,settings)
        if denial is not None:
            staged[coating_ref] = denial
    return tuple(coating_record for coating_ref,coating_record in visible.items() if coating_ref not in staged), dict(sorted(Counter(staged.values()).items()))


def structural_reason(coating, formulation_order_demand, formulation_order_terms, at):
    if not coating.salable_from <= at < coating.salable_until:
        return 'window_closed'
    if formulation_order_demand.storage_zone and coating.storage_zone != formulation_order_demand.storage_zone:
        return 'district_mismatch'
    if formulation_order_demand.substrate_family and coating.substrate_family != formulation_order_demand.substrate_family:
        return 'category_mismatch'
    if coating.stocked_litres <= 0:
        return 'no_capacity'
    source = fold(' '.join((coating.lot_reference, coating.coating_name, coating.material_certificate, *coating.formulation_labels)))
    if formulation_order_terms.anchors and not all(anchor in source for anchor in formulation_order_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in formulation_order_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(coating, formulation_order_demand, settings):
    if 'storage_expired' in coating.coating_flags or 'uncertified_substrate' in coating.coating_flags:
        return 'coating_certificate_invalid'
    if formulation_order_demand.package_litres is not None and coating.package_litres < min(formulation_order_demand.package_litres, settings['minimum_pack']):
        return 'pack_volume_too_low'
    return None
