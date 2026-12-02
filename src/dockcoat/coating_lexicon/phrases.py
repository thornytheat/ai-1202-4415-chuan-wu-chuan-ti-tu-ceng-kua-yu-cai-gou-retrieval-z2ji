from collections import defaultdict
from unicodedata import category

from .contracts import CoatingLexiconLexeme, fold


def tokenize(text):
    char_map = []
    begin = None
    for cursor, char in enumerate(text):
        if begin is None:
            begin = cursor
        if cursor + 1 < len(text) and (category(text[cursor+1]).startswith('M') or text[cursor+1] == '\u200d'):
            continue
        for item in fold(text[begin:cursor+1]):
            char_map.append(CoatingLexiconLexeme(item,begin,cursor+1))
        begin = None
    coating_cycle_current = []
    dock_records = []
    for glyph in char_map:
        if glyph.text.isascii() and glyph.text.isalnum():
            coating_cycle_current.append(glyph)
            continue
        if coating_cycle_current:
            dock_records.append(CoatingLexiconLexeme(''.join(word.text for word in coating_cycle_current),coating_cycle_current[0].start,coating_cycle_current[-1].end))
            coating_cycle_current = []
        if glyph.text.isalnum() or category(glyph.text).startswith('S'):
            dock_records.append(glyph)
    if coating_cycle_current:
        dock_records.append(CoatingLexiconLexeme(''.join(word.text for word in coating_cycle_current),coating_cycle_current[0].start,coating_cycle_current[-1].end))
    return tuple(dock_records)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    by_head = defaultdict(list)
    for rule in rules:
        fragment = token_values(rule.source)
        if fragment:
            by_head[fragment[0]].append((fragment, rule))
    texts = [token.text for token in tokens]
    stocklot_result = defaultdict(list)
    for at, text in enumerate(texts):
        for fragment, rule in by_head.get(text, ()):
            end = at + len(fragment)
            # Never start or end in only part of a compatibility expansion.
            if (tuple(texts[at:end]) != fragment or
                    (at and tokens[at-1].end > tokens[at].start) or
                    (end < len(tokens) and tokens[end-1].end > tokens[end].start)):
                continue
            stocklot_result[at].append((end, rule))
    return stocklot_result


def compile_rules(lot_register_rows):
    active = {}
    for rule in lot_register_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Resolve names at their trailing qualifier, avoiding overlapping shorter labels."""
    by_end = defaultdict(list)
    for start, possible in match_table(tokens, rules).items():
        for end, rule in possible:
            by_end[end].append((start, rule))
    stocklot_result = []
    right = len(tokens)
    while right:
        if not by_end.get(right):
            right -= 1
            continue
        left, alias = sorted(by_end[right], key=lambda pair: (pair[0], -pair[1].priority, pair[1].target))[0]
        stocklot_result.append((tokens[left].start, tokens[right-1].end, alias.target))
        right = left
    return list(reversed(stocklot_result))
