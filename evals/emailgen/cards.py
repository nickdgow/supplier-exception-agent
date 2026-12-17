"""Situation cards: real situations from the owner's past work, rewritten as fictional."""

import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# How the email is laid out. Length is a style choice, made by the style card:
STYLE_FORMATS = ("one_liner", "short", "detailed")
# The rest depend on the situation (a thread to reply in, a third party's message, a mass notice),
# so only a card can pin them.
SITUATION_FORMATS = ("reply_with_history", "forwarded", "system_notice")
FORMATS = STYLE_FORMATS + SITUATION_FORMATS

_REQUIRED = (
    "id",
    "sent",
    "sender_name",
    "sender_role",
    "sender_company",
    "sender_email",
    "situation",
    "omits_or_gets_wrong",
    "buyer_did",
)
_OPTIONAL = ("story_message", "pinned_format", "attachment")
# The protocol: no card says what type the email is. The owner decides that, labeling blind.
_LABEL_KEYS = {"type", "exception_type", "expected_type", "label", "expected_label"}


@dataclass(frozen=True)
class Situation:
    id: str
    sent: datetime
    sender_name: str
    sender_role: str
    sender_company: str
    sender_email: str
    situation: str
    omits_or_gets_wrong: str
    buyer_did: str  # for the owner only; never sent to the writing model
    story_message: str | None = None
    pinned_format: str | None = None
    attachment: str | None = None  # a file name; the generated email carries no real contents


def load_situations(path: Path) -> list[Situation]:
    with path.open("rb") as f:
        cards = tomllib.load(f).get("situation", [])
    seen: set[str] = set()
    situations = []
    for card in cards:
        where = card.get("id", "a card")
        if labels := _LABEL_KEYS & card.keys():
            raise ValueError(f"{where}: cards carry no label ({', '.join(sorted(labels))})")
        if missing := [k for k in _REQUIRED if not str(card.get(k, "")).strip()]:
            raise ValueError(f"{where}: missing {', '.join(missing)}")
        if unknown := card.keys() - set(_REQUIRED) - set(_OPTIONAL):
            raise ValueError(f"{where}: unknown fields {', '.join(sorted(unknown))}")
        if card["id"] in seen:
            raise ValueError(f"duplicate card id {card['id']}")
        if card.get("pinned_format") not in (None, *FORMATS):
            raise ValueError(f"{where}: unknown pinned format {card['pinned_format']!r}")
        seen.add(card["id"])
        fields = {k: card.get(k) for k in (*_REQUIRED, *_OPTIONAL)}
        fields["sent"] = datetime.fromisoformat(card["sent"])
        for k in ("situation", "omits_or_gets_wrong", "buyer_did"):
            fields[k] = " ".join(card[k].split())
        situations.append(Situation(**fields))
    return situations
