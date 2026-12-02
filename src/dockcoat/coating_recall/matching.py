from collections import Counter, defaultdict
from math import log1p

from ..coating_lexicon.contracts import fold
from ..coating_lexicon.service import token_values


def reversed_fields(coating_entries):
    terms = defaultdict(dict)
    population = {}
    for item in coating_entries:
        vector = Counter(token_values(item.material_certificate))
        for label in (item.coating_name, item.coating_name, *item.formulation_labels):
            vector.update(token_values(label))
        population[item.lot_reference] = sum(vector.values())
        for label, frequency in vector.items():
            terms[label][item.lot_reference] = frequency
    return dict(terms), population


def lexical(postings, lengths, terms):
    from math import fsum, log, sqrt

    if not lengths:
        return {}
    signal = {term: 1 + log((1 + len(lengths))/(1 + len(hits))) for term, hits in postings.items()}
    norms = defaultdict(list)
    for term, documents in postings.items():
        for label, count in documents.items():
            norms[label].append(((1 + log(count)) * signal[term]) ** 2)
    weights = Counter(terms)
    wanted = {term: (1 + log(count)) * signal.get(term, 1 + log(1 + len(lengths)))
              for term, count in weights.items()}
    query_norm = sqrt(fsum(weight * weight for weight in wanted.values()))
    arrivals = defaultdict(list)
    for term, asked in sorted(wanted.items()):
        for identity, count in postings.get(term, {}).items():
            arrivals[identity].append((1 + log(count)) * signal[term] * asked)
    return {identity: fsum(coating_entries)/(query_norm * sqrt(fsum(norms[identity]))) for identity, coating_entries in arrivals.items()}


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(coating_reference for word in term_set for coating_reference in postings.get(word, {}))
    return {coating_reference: hits[coating_reference] / len(term_set) for coating_reference in identifiers}


def fused(channels, can_capacity_permitted, base, limit):
    from heapq import nlargest
    from .contracts import valid_scores

    standings = defaultdict(dict)
    for channel, stocklot_result in channels.items():
        valid = valid_scores(stocklot_result, can_capacity_permitted)
        last = nlargest(limit, valid.values())
        if not last:
            continue
        rank = {}
        for index, score in enumerate(last, 1):
            rank.setdefault(score, index)
        for coating_ref, score in valid.items():
            if score in rank:
                standings[coating_ref][channel] = 1 / (base + rank[score])
    return standings


def secondary(formulation_order_terms, coating_entries, cue):
    def chargrams(text):
        characters = ''.join(token_values(text))
        if len(characters) < 3:
            return {characters} if characters else set()
        return {characters[i:i+3] for i in range(len(characters)-2)}

    wanted = chargrams(formulation_order_terms.text)
    if not wanted:
        return {}
    scores = {}
    for coating in coating_entries:
        options = [chargrams(title) for title in (coating.coating_name, *coating.formulation_labels)]
        similarity = max((2 * len(option & wanted) / (len(option) + len(wanted)) for option in options), default=0)
        if similarity >= 0.16:
            scores[coating.lot_reference] = similarity
    return scores

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(coating_entries, edition_key):
    return reversed_fields(coating_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(formulation_order_terms, index, coating_ranked, documents):
    choices = {match.lot_reference for match in coating_ranked}
    compatibility = defaultdict(list)
    for can in documents:
        if can.lot_reference in choices:
            compatibility[can.coating_family].append((can.lot_reference,round(can.package_litres,2)))
    pack_groups = {family:{'lots':sorted(stats),'total_pack_litres':sum(capacity for _,capacity in stats)}
                   for family,stats in sorted(compatibility.items())}
    return {'pack_candidates':pack_groups,'annotated_query':bool(formulation_order_terms.replacements)}

def hit_spans(documents, coating_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..coating_lexicon.service import tokenize

    by_ref = {lot_register_edition.lot_reference:lot_register_edition for lot_register_edition in documents}
    words = set(cue)
    stocklot_result = {}
    for hit in coating_ranked:
        title = by_ref[hit.lot_reference].coating_name
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            stocklot_result[hit.lot_reference] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return stocklot_result
