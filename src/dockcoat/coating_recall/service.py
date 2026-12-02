from ..storage import fingerprint
from .contracts import CoatingRecallMatch, CoatingRecallRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class CoatingRecallFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, formulation_order_terms, coating_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*formulation_order_terms.terms, *formulation_order_terms.context_terms)))
        support = [coating.lot_reference for coating in coating_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not coating_entries:
            return CoatingRecallRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(coating_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(formulation_order_terms, coating_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'title_neighborhood': extra}
        if formulation_order_terms.context_terms and not set(formulation_order_terms.context_terms) <= set(formulation_order_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, formulation_order_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, formulation_order_terms, coating_entries)

    def combine(self, channels, can_capacity_permitted, index, cue, context, head, formulation_order_terms, coating_entries):
        lot_register_rows = fused(channels, can_capacity_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, lot_register_rows)
        picks = []
        for coating_reference, values in lot_register_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(CoatingRecallMatch(coating_reference, tuple(sorted(values.items())), relevance, portion.get(coating_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.lot_reference))
        quote_summary_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(lot_register_rows, channels)
        return CoatingRecallRetrieval(quote_summary_issued, context, counts, None if quote_summary_issued else 'no_relevant_terms',
                         inspect(formulation_order_terms,index,quote_summary_issued,coating_entries) | {'title_matches':hit_spans(coating_entries,quote_summary_issued,cue)})
