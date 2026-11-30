"""Offline definition drills for notes written as `term — definition`."""

import re
from random import SystemRandom

from .content import UserError


EXAMPLE = '''Экосистема — совокупность живых организмов и среды, в которой они обитают и обмениваются веществом и энергией.
Продуценты — организмы, которые создают органические вещества из неорганических, используя энергию света или химических реакций.
Консументы — организмы, которые получают энергию, питаясь другими организмами или продуктами их жизнедеятельности.
Редуценты — организмы, которые разлагают мёртвые остатки и возвращают минеральные вещества в окружающую среду.
Трофическая цепь — последовательность организмов, в которой каждый следующий получает энергию, питаясь предыдущим звеном.
Биоценоз — сообщество популяций разных видов, которые живут на одной территории и взаимодействуют между собой.'''

LINE = re.compile(r'^(?:[-*•]\s+|\d+[.)]\s+)?([^:–—]{2,80}?)\s+(?:—|–|-)\s+(.+)$')


def questions(text):
    terms = {}
    ambiguous = set()
    for raw in text.splitlines():
        quote = raw.strip()
        match = LINE.fullmatch(quote)
        if not match:
            continue
        term, definition = (part.strip() for part in match.groups())
        if len(definition) < 15 or len(definition) > 350:
            continue
        key = ' '.join(term.casefold().split())
        if key in terms and terms[key][1].casefold() != definition.casefold():
            ambiguous.add(key)
        terms.setdefault(key, (term, definition, quote))

    rows = [row for key, row in terms.items() if key not in ambiguous]
    # Exclude definitions repeated under different terms: either answer could
    # otherwise be right when the matching term appears among the distractors.
    counts = {}
    for _, definition, _ in rows:
        key = ' '.join(definition.casefold().split()).rstrip('.!?')
        counts[key] = counts.get(key, 0) + 1
    rows = [row for row in rows if counts[' '.join(row[1].casefold().split()).rstrip('.!?')] == 1]
    if len(rows) < 5:
        raise UserError('Добавь хотя бы пять разных определений, каждое с новой строки в формате «Термин — определение».')

    rng = SystemRandom()
    result = []
    for term, definition, quote in rng.sample(rows, 5):
        distractors = rng.sample([other for other, _, _ in rows if other != term], 3)
        options = [term, *distractors]
        rng.shuffle(options)
        result.append({
            'topic': 'Термины и определения',
            'question': f'Какой термин соответствует определению? «{definition}»',
            'options': options,
            'correct_answer': options.index(term),
            'explanation': f'В конспекте это определение относится к термину «{term}».',
            'source_quote': quote,
        })
    return result
