"""Seeded, model-free roughening: the small mistakes models leave out.

Never touches a token containing a digit or an '@' (part numbers, quantities, dates, prices,
PO numbers, addresses), so the facts in an email, and therefore its label, can't change.
"""

import random
import re

_WORD = re.compile(r"[A-Za-z]+")


def roughen(text: str, *, seed: int, rate: float) -> str:
    rng = random.Random(seed)
    pieces = re.split(r"(\s+)", text)
    for i, piece in enumerate(pieces):
        if not piece or piece.isspace() or re.search(r"[\d@]|://", piece):
            continue
        if rng.random() >= rate:
            continue
        pieces[i] = _mistake(piece, rng)
    return "".join(pieces)


def _mistake(token: str, rng: random.Random) -> str:
    match = _WORD.search(token)
    if match is None:
        return token
    word = match.group()
    choice = rng.randrange(3)
    if choice == 0 and len(word) >= 4:  # swap two neighbouring letters inside the word
        j = rng.randrange(1, len(word) - 2)
        word = word[:j] + word[j + 1] + word[j] + word[j + 2 :]
    elif choice == 1 and len(word) >= 5:  # drop a letter
        j = rng.randrange(1, len(word) - 1)
        word = word[:j] + word[j + 1 :]
    elif word[0].isupper() and word != "I":  # lower-case a capital
        word = word[0].lower() + word[1:]
    return token[: match.start()] + word + token[match.end() :]
