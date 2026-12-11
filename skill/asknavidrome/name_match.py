"""Match a spoken name against the names in the media library

Speech recognition rarely returns a name exactly as it was typed, so both sides are normalised the same way
before they are compared: accents, case and punctuation are dropped, number words become digits, and articles,
possessives and the word "playlist" are ignored, in Italian and in English alike.
"""

from difflib import SequenceMatcher
from typing import Any, Callable, Iterable, List, NamedTuple, Tuple
import unicodedata

#: Characters of a name or spoken text that are compared, the rest is ignored
MAX_LENGTH = 200

#: Score from 0 to 1 a name needs to be chosen without asking
MATCH_THRESHOLD = 0.85

#: Score a name needs to be offered as a suggestion
SUGGEST_THRESHOLD = 0.6

#: Names whose scores differ by less than this are a tie
TIE_MARGIN = 0.02

#: Suggestions returned when nothing matches
MAX_SUGGESTIONS = 3

#: Letters a name needs before a close but different spelling can match: "rock" must not pick "Rocky"
MIN_FUZZY_LENGTH = 6

#: Highest score of a name that can only be suggested: a short one, or one with other numbers
CAPPED_SCORE = 0.8

#: Score of a name that has every spoken word and more: suggested before the capped ones, never played directly
SUPERSET_SCORE = 0.82

FILLER_WORDS = frozenset({
    # Italian articles, possessives and conjunctions
    'il', 'lo', 'la', 'i', 'gli', 'le', 'l', 'un', 'una', 'mio', 'mia', 'miei', 'mie', 'e', 'ed',
    # English
    'the', 'a', 'an', 'my', 'and',
    'playlist',
})

_EN_UNITS = ('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen '
             'seventeen eighteen nineteen').split()
_EN_TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
_IT_UNITS = ('zero uno due tre quattro cinque sei sette otto nove dieci undici dodici tredici quattordici quindici '
             'sedici diciassette diciotto diciannove').split()
_IT_TENS = 'venti trenta quaranta cinquanta sessanta settanta ottanta novanta'.split()


def _number_words() -> 'dict[str, int]':
    words = {}

    for units, tens in ((_EN_UNITS, _EN_TENS), (_IT_UNITS, _IT_TENS)):
        words.update({word: value for value, word in enumerate(units)})
        words.update({word: 20 + 10 * index for index, word in enumerate(tens)})

    # Italian writes 21 to 99 as one word, dropping the final vowel of the tens before uno and otto
    for index, tens_word in enumerate(_IT_TENS):
        for unit in range(1, 10):
            unit_word = _IT_UNITS[unit]
            stem = tens_word[:-1] if unit_word[0] in 'aeiou' else tens_word
            words[stem + unit_word] = 20 + 10 * index + unit

    return words


NUMBER_WORDS = _number_words()
_TENS_DIGITS = frozenset(str(value) for value in range(20, 100, 10))


class NameMatch(NamedTuple):
    """The outcome of matching a spoken name"""

    matches: list
    """Items that match, best first: one item, or several that tie or share the spoken name exactly"""

    suggestions: list
    """Up to MAX_SUGGESTIONS close items, best first, when nothing matches"""

    exact: bool = False
    """The matches have the same words as the spoken text, so they sound the same"""


def normalise(text: Any) -> Tuple[str, ...]:
    """Split a name or spoken text into comparable words

    :param text: The name, anything that is not a string counts as empty
    :return: The words, lower case without accents, with number words as digits and without filler words
             unless the text has nothing else
    :rtype: tuple of str
    """

    words = _words(text)
    meaningful = tuple(word for word in words if word not in FILLER_WORDS)

    return meaningful or words


def _words(text: Any) -> Tuple[str, ...]:
    """The words of normalise(), filler words included"""

    if not isinstance(text, str):
        return ()

    decomposed = unicodedata.normalize('NFKD', text[:MAX_LENGTH])
    plain = ''.join(char for char in decomposed if not unicodedata.combining(char)).casefold()[:MAX_LENGTH]
    words = ''.join(char if char.isalnum() else ' ' for char in plain).split()

    numbers = []
    for word in words:
        if word.isascii() and word.isdigit():
            word = word.lstrip('0') or '0'
        elif word in NUMBER_WORDS:
            value = NUMBER_WORDS[word]
            # twenty one, thirty two...
            if 1 <= value <= 9 and numbers and numbers[-1] in _TENS_DIGITS:
                numbers[-1] = str(int(numbers[-1]) + value)
                continue
            word = str(value)
        numbers.append(word)

    return tuple(numbers)


def _ratio(first: str, second: str) -> float:
    return SequenceMatcher(None, first, second, autojunk=False).ratio()


def score(spoken: Tuple[str, ...], name: Tuple[str, ...]) -> Tuple[bool, float]:
    """Compare normalised spoken text with a normalised name

    :return: Whether the words are the same, and a similarity from 0 to 1 that tolerates small spelling
             differences, words run together and a different word order.  Names with extra words, short
             names and names whose numbers differ stay below MATCH_THRESHOLD.
    :rtype: tuple of bool and float
    """

    if not spoken or not name:
        return False, 0.0

    if spoken == name:
        return True, 1.0

    similarity = max(_ratio(' '.join(spoken), ' '.join(name)),
                     _ratio(''.join(spoken), ''.join(name)),
                     _ratio(' '.join(sorted(spoken)), ' '.join(sorted(name))))

    if set(spoken) < set(name):
        return False, SUPERSET_SCORE

    numbers_differ = {word for word in spoken if word.isdigit()} != {word for word in name if word.isdigit()}
    if numbers_differ or min(len(''.join(spoken)), len(''.join(name))) < MIN_FUZZY_LENGTH:
        similarity = min(similarity, CAPPED_SCORE)

    return False, similarity


def rank(spoken: str, items: Iterable, name_of: Callable[[Any], Any]) -> list:
    """Sort items by how closely their names match the spoken text, best first

    Items that score the same keep their order.

    :param spoken: The spoken text
    :param items: The items to sort
    :param name_of: Returns the name of an item
    :return: The sorted items
    :rtype: list
    """

    words = normalise(spoken)
    scored = [(score(words, normalise(name_of(item))), item) for item in items]
    scored.sort(key=lambda pair: pair[0], reverse=True)

    return [item for _, item in scored]


def match_name(spoken: str, items: Iterable, name_of: Callable[[Any], Any]) -> NameMatch:
    """Find the items whose names match the spoken text

    An item matches when its normalised name equals the spoken text; when several do, those that also match with
    the filler words kept win ("l'estate" picks "L'estate" over "Estate").  Otherwise the item scoring at least
    MATCH_THRESHOLD matches, together with any other item at or above the threshold within TIE_MARGIN of it.
    Otherwise up to MAX_SUGGESTIONS items scoring at least SUGGEST_THRESHOLD are returned as suggestions, one for
    each different name.

    :param spoken: The spoken text
    :param items: The items to search
    :param name_of: Returns the name of an item
    :return: The matches and suggestions
    :rtype: NameMatch
    """

    words = normalise(spoken)
    scored = []

    for item in items:
        scored.append(score(words, normalise(name_of(item))) + (item,))

    exact = [item for is_exact, _, item in scored if is_exact]
    if exact:
        all_words = _words(spoken)
        return NameMatch([item for item in exact if _words(name_of(item)) == all_words] or exact, [], True)

    scored.sort(key=lambda entry: entry[1], reverse=True)

    if scored and scored[0][1] >= MATCH_THRESHOLD:
        top = scored[0][1]
        return NameMatch([item for _, similarity, item in scored
                          if similarity >= MATCH_THRESHOLD and top - similarity < TIE_MARGIN], [])

    suggestions = {}
    for _, similarity, item in scored:
        if similarity >= SUGGEST_THRESHOLD:
            # Names that sound the same are offered once
            suggestions.setdefault(normalise(name_of(item)), item)

    return NameMatch([], list(suggestions.values())[:MAX_SUGGESTIONS])
