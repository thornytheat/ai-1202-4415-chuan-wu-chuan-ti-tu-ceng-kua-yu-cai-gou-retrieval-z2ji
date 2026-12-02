from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class CoatingLexiconLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class CoatingLexiconAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, quote_summary_form):
        if not isinstance(quote_summary_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(quote_summary_form.get('source'), 'source')).split())
        can_capacity_target = ' '.join(fold(key(quote_summary_form.get('target'), 'target')).split())
        if source == can_capacity_target:
            raise Problem('identity_alias', source)
        priority = whole(quote_summary_form.get('priority', 0), 'priority', 0, 999)
        scope = key(quote_summary_form.get('scope', '*'), 'scope')
        return cls(source, can_capacity_target, priority, scope)


@dataclass(frozen=True)
class CoatingLexiconInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
