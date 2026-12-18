"""Step 0, prepare (PRD §10; deployment brief §5, decided 2026-12-16). Code only, no model.

1. Identify the sender from its email domain: a supplier or the contract manufacturer. The
   model never needs to know who sent the email, and a CM email is a fact code can check.
2. Remove contact details from the subject and body the model will see: email addresses, phone
   numbers, known names, greetings and signature blocks. The original stays in the database
   for the buyer. A per-deployment setting (`settings.redact_contact_details`), on by default.
3. Count attachments. Their contents, and even their file names, never reach the model.

Redaction is deliberately rule-based: it is predictable, costs nothing, and is tested against
the owner-set emails for both leaks and lost facts. It removes the names it can know (the
sender, people in quoted headers, greetings, signatures); a name mentioned mid-sentence with no
other trace can slip through, which is why the setting exists and why an eval case checks it.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from email.utils import getaddresses
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Message, MessageAttachment, SenderDomain, Settings

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# A phone number is 9-15 digits in groups of at most 4, with a country code, an area code in
# parentheses, or at least three groups; or a local 3+4 number. Groups of at most 4 digits keep
# order numbers (10233), ISO dates (8 digits) and waybills (618-22047315) intact.
_PHONE_CANDIDATE = re.compile(
    r"(?<![\w/#])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d{1,4}(?:[\s.-]\d{2,4}){1,4}(?![\w/])"
)

_SIGN_OFF = re.compile(
    r"^\s*(?:best regards|kind regards|warm regards|regards|best|many thanks|thanks|thank you"
    r"|thx|cheers|sincerely|rgds|br)"
    r"\s*(?:[,!.\-–]\s*(?:[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*){0,2})?)?\s*$",
    re.IGNORECASE,
)
# Sign-offs as written, for catching typos ("Bset regards", "Thnaks"): real email has them.
_SIGN_OFF_PHRASES = (
    "best regards",
    "kind regards",
    "warm regards",
    "regards",
    "many thanks",
    "thanks",
    "thank you",
    "cheers",
    "sincerely",
)
_SIGNATURE_DASHES = re.compile(r"^\s*--\s*$")
_SENT_FROM = re.compile(r"^\s*sent from my\b.*$", re.IGNORECASE)
# Where a quoted or forwarded message starts: a signature ends here.
_QUOTE_START = re.compile(
    r"^\s*(?:>|-{2,}\s*(?:original|forwarded)|on .+ wrote:\s*$|from:\s)", re.IGNORECASE
)
_HEADER_LINE = re.compile(r"^\s*>?\s*(?:from|to|cc|sent by|reply-to):\s*(.+)$", re.IGNORECASE)
_GREETING = re.compile(
    r"^(\s*(?i:hi|hello|hey|dear|good morning|good afternoon|morning)\s+"
    r"(?:(?:Mr|Ms|Mrs|Miss|Dr)\.?\s+)?)"
    r"([A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)?)(?=\s*[,!:]|\s*$)",
    re.MULTILINE,
)
# A first line that is only a name: "Sam," (common in quick replies and forwards).
_BARE_NAME_LINE = re.compile(r"^(\s*)([A-Z][a-z'-]+(?:\s+[A-Z][a-z'-]+)?)(\s*,\s*)$")
_NOT_NAMES = {
    "All",
    "Team",
    "Everyone",
    "There",
    "Folks",
    "Guys",
    "Sir",
    "Madam",
    "Hello",
    "Hi",
    "Hey",
    "Dear",
    "Morning",
    "Thanks",
    "Regards",
    "Best",
    "Note",
    "Update",
    "Valued",
    "Customer",
}
# Words that mark a display name as a team, desk or company rather than a person. Those are
# not personal data, and splitting them into words would redact facts ("US customs").
_ORG_WORDS = {
    "desk",
    "team",
    "support",
    "service",
    "services",
    "sales",
    "clearance",
    "customs",
    "import",
    "export",
    "entry",
    "port",
    "operations",
    "orders",
    "accounts",
    "billing",
    "logistics",
    "group",
    "department",
    "admin",
    "notifications",
    "customer",
    "center",
    "centre",
    "office",
    "portal",
    "brokerage",
    "inc",
    "ltd",
    "llc",
    "corp",
    "co",
    "company",
    "noreply",
    "no-reply",
}
_PERSON_WORD = re.compile(r"^[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)*$")


@dataclass(frozen=True)
class Redacted:
    text: str
    counts: dict[str, int] = field(default_factory=dict)


_LOCAL_PHONE = re.compile(r"^\d{3}[-.]\d{4}$")  # 555-0193: a local number, no area code


def _is_phone(candidate: str) -> bool:
    if _LOCAL_PHONE.match(candidate.strip()):
        return True
    digits = sum(c.isdigit() for c in candidate)
    if not 9 <= digits <= 15:
        return False
    groups = len(re.findall(r"\d+", candidate))
    return candidate.lstrip().startswith(("+", "(")) or groups >= 3


def names_in_headers(text: str) -> set[str]:
    """Display names in quoted From/To/Cc lines of a reply or forward."""
    names: set[str] = set()
    for line in text.splitlines():
        m = _HEADER_LINE.match(line)
        if not m:
            continue
        value = m.group(1)
        if "@" not in value and "<" not in value:  # bare names: "To: Sam Carter; Kim Tran"
            names.update(n.strip(" '\"") for n in re.split(r"[;,]", value) if n.strip())
            continue
        for name, addr in getaddresses([value]):
            candidate = (name or ("" if "@" in addr else addr)).strip(" '\"")
            if candidate and not EMAIL.fullmatch(candidate) and any(c.isalpha() for c in candidate):
                names.add(candidate)
    return names


def _looks_like_a_person(name: str) -> bool:
    words = name.split()
    return (
        1 <= len(words) <= 3
        and all(_PERSON_WORD.match(w) for w in words)
        and not any(w.lower() in _ORG_WORDS for w in words)
    )


def _is_sign_off(line: str) -> bool:
    if _SIGN_OFF.match(line):
        return True
    words = re.sub(r"[^a-z ]", "", line.lower()).split()
    if not 1 <= len(words) <= 2 or not line.rstrip().endswith((",", "!")) and len(words) == 1:
        return False
    phrase = " ".join(words)
    return any(SequenceMatcher(None, phrase, s).ratio() >= 0.8 for s in _SIGN_OFF_PHRASES)


def _drop_signatures(text: str, counts: Counter) -> str:
    lines = text.splitlines()
    out: list[str] = []
    in_signature = False
    for line in lines:
        if in_signature:
            if _QUOTE_START.match(line):
                in_signature = False
                out.append(line)
            continue
        if _SENT_FROM.match(line):
            counts["signature"] += 1
            continue
        if _is_sign_off(line) or _SIGNATURE_DASHES.match(line):
            counts["signature"] += 1
            out.append("[signature]")
            in_signature = True
            continue
        out.append(line)
    return "\n".join(out)


def redact(text: str, names: Iterable[str] = ()) -> Redacted:
    """Remove contact details from text bound for the model. Same input, same output."""
    counts: Counter = Counter()
    text = _drop_signatures(text, counts)

    def _email(m: re.Match) -> str:
        counts["email"] += 1
        return "[email]"

    text = EMAIL.sub(_email, text)

    def _phone(m: re.Match) -> str:
        if not _is_phone(m.group(0)):
            return m.group(0)
        counts["phone"] += 1
        return "[phone]"

    text = _PHONE_CANDIDATE.sub(_phone, text)

    def _greeting(m: re.Match) -> str:
        if m.group(2).split()[0] in _NOT_NAMES:
            return m.group(0)
        counts["name"] += 1
        return f"{m.group(1)}[name]"

    text = _GREETING.sub(_greeting, text)

    # "Sam," on the first line of the email or of a quoted message.
    lines, expect_greeting = text.splitlines(), True
    for i, line in enumerate(lines):
        if _HEADER_LINE.match(line) or re.match(r"^\s*(?:date|subject|sent):", line, re.I):
            expect_greeting = True
            continue
        if not line.strip():
            continue
        m = _BARE_NAME_LINE.match(line)
        if expect_greeting and m and m.group(2).split()[0] not in _NOT_NAMES:
            lines[i] = f"{m.group(1)}[name]{m.group(3)}"
            counts["name"] += 1
        expect_greeting = False
    text = "\n".join(lines)

    # People only (not teams or companies). Full names first, then each part, so "Kim Tran"
    # becomes one placeholder, not two.
    full = sorted(
        {n.strip() for n in names if n and _looks_like_a_person(n.strip())}, key=len, reverse=True
    )
    parts = sorted(
        {p for n in full for p in n.split() if len(p) >= 2 and p[0].isupper()},
        key=len,
        reverse=True,
    )
    for name in [*full, *parts]:
        pattern = re.compile(rf"(?<![\w\[]){re.escape(name)}(?![\w\]])")
        text, n = pattern.subn("[name]", text)
        counts["name"] += n

    return Redacted(text=text, counts={k: v for k, v in counts.items() if v})


@dataclass(frozen=True)
class Sender:
    """Who sent an email, from its domain: a supplier, the CM, or neither (unknown)."""

    supplier_id: int | None = None
    cm_id: int | None = None

    @property
    def kind(self) -> str:
        return "supplier" if self.supplier_id else "cm" if self.cm_id else "unknown"


def sender_for(session: Session, sender: str) -> Sender:
    """The supplier or CM whose registered domain sent this. Subdomains count; lookalikes
    (acme-plastics.example.attacker.test, evil-acme-plastics.example) never do."""
    _, _, domain = sender.strip().lower().rpartition("@")
    if not domain or "." not in domain:
        return Sender()
    labels = domain.split(".")
    candidates = [".".join(labels[i:]) for i in range(len(labels) - 1)]
    rows = session.execute(
        select(SenderDomain.domain, SenderDomain.supplier_id, SenderDomain.cm_id).where(
            SenderDomain.domain.in_(candidates)
        )
    ).all()
    by_domain = {d: Sender(supplier_id=s, cm_id=c) for d, s, c in rows}
    for candidate in candidates:  # most specific first
        if candidate in by_domain:
            return by_domain[candidate]
    return Sender()


@dataclass(frozen=True)
class PreparedMessage:
    message_id: int
    supplier_id: int | None
    cm_id: int | None
    subject: str
    body: str
    attachment_count: int
    redactions: dict[str, int]

    def trace(self) -> dict[str, Any]:
        """The step's entry in agent_runs.steps: IDs and counts only, never content."""
        return {
            "step": "prepare",
            "sender": Sender(self.supplier_id, self.cm_id).kind,
            "supplier_id": self.supplier_id,
            "cm_id": self.cm_id,
            "redacted": dict(self.redactions),
            "attachments": self.attachment_count,
        }


def prepare(session: Session, message: Message) -> PreparedMessage:
    settings = session.get(Settings, 1)
    if settings is None:
        raise LookupError("settings row (id=1) is missing; seed it first")
    attachments = (
        session.scalar(
            select(func.count())
            .select_from(MessageAttachment)
            .where(MessageAttachment.message_id == message.id)
        )
        or 0
    )
    subject, body, counts = message.subject, message.body, {}
    if settings.redact_contact_details:
        names = {message.sender_name or "", *names_in_headers(message.body)}
        s = redact(message.subject, names)
        b = redact(message.body, names)
        subject, body = s.text, b.text
        counts = dict(Counter(s.counts) + Counter(b.counts))
    sender = sender_for(session, message.sender)
    return PreparedMessage(
        message_id=message.id,
        supplier_id=sender.supplier_id,
        cm_id=sender.cm_id,
        subject=subject,
        body=body,
        attachment_count=attachments,
        redactions=counts,
    )
