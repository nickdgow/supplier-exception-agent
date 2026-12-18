"""Style cards: how each email is written, assigned from fixed lists with a fixed seed.

Quirks describe a shape, never a concrete value: the writer copies examples, so an example like
'10233-2' turned up as an invented PO in an email whose situation has none (S06, 2026-12-18).
"""

import random
import re
from dataclasses import dataclass

from evals.emailgen.cards import STYLE_FORMATS, Situation

FLUENCY = (
    "native English speaker, fluent",
    "non-native English speaker, mostly clear",
    "non-native English speaker, with some awkward phrasing and wrong prepositions",
    "writes in clipped, telegraphic sentences",
)
TONE = ("polite and formal", "polite but hurried", "casual and friendly", "terse", "apologetic")
PO_QUIRKS = (
    "writes the PO number as 'PO#' with no space",
    "refers to the order by its PO number followed by a hyphen and the line number",
)
QUIRKS = (
    *PO_QUIRKS,
    "sent from a phone: no greeting, ends with 'Sent from my iPhone'",
    "full signature block with title, company address and a 555-01xx phone number",
    "uses capitals for one important word",
    "writes dates day first, then month, with a slash (never changes which date)",
    "adds a legal confidentiality disclaimer at the bottom",
    "replies without restating any context from the subject",
)


_NAMES_A_PO = re.compile(r"\bPO\s*#?\s*\d{5}\b")


@dataclass(frozen=True)
class StyleCard:
    format: str
    fluency: str
    tone: str
    quirks: tuple[str, ...]


def assign_styles(situations: list[Situation], *, seed: int) -> dict[str, StyleCard]:
    """Same situations and seed, same style cards. Unpinned emails get a length format, and
    with enough of them every length appears."""
    rng = random.Random(seed)
    formats = {s.id: s.pinned_format for s in situations if s.pinned_format}
    free = [s.id for s in situations if s.id not in formats]
    rng.shuffle(free)
    unused = [f for f in STYLE_FORMATS if f not in formats.values()]
    for sid in free:
        formats[sid] = unused.pop(0) if unused else rng.choice(STYLE_FORMATS)
    return {
        s.id: StyleCard(
            format=formats[s.id],
            fluency=rng.choice(FLUENCY),
            tone=rng.choice(TONE),
            quirks=tuple(rng.sample(_quirks_for(s), k=rng.randint(0, 2))),
        )
        for s in situations
    }


def _quirks_for(situation: Situation) -> tuple[str, ...]:
    """PO quirks only for an email whose situation names a PO: otherwise the writer invents one."""
    if _NAMES_A_PO.search(situation.situation):
        return QUIRKS
    return tuple(q for q in QUIRKS if q not in PO_QUIRKS)
