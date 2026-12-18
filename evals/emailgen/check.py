"""Automatic checks on generated drafts, run before the owner's review (PRD §11).

Each check catches an error the writing model actually made: an invented PO number, a quoted or
forwarded message dated after the email itself, an address outside the fictional domains, a
misspelled story domain.
The checks don't replace the owner's review; they make sure it starts from a clean set.

Run: python -m evals.emailgen.check   (exit code 1 if any draft has an issue)
"""

import email
import re
import sys
from datetime import date
from email import policy
from email.utils import parsedate_to_datetime
from pathlib import Path

from evals.emailgen.cards import Situation, load_situations

# Identifiers a card can pin: part numbers, work orders, change orders, invoices, lots,
# 5-digit PO numbers, air waybills.
_IDENTIFIER = re.compile(
    r"\b(?:\d{4}-[A-Z]\d?|WO-\d+|CO-\d+|INV-\d+|V\d{4}|618-\d{8}|\d{5})\b(?!-\d{2})"
)
_PO_REF = re.compile(r"\bPO\s*#?\s*(\d{5})\b", re.IGNORECASE)
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Lines that introduce a quoted or forwarded message.
_QUOTE_HEADER = re.compile(r"^[>\s]*(?:On\s.+wrote:?|Date:.*|Sent:.*)$", re.IGNORECASE | re.M)

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_MONTH_DAY_YEAR = re.compile(_MONTH + r"\s+(\d{1,2}),?\s+(\d{4})", re.IGNORECASE)
_DAY_MONTH_YEAR = re.compile(r"\b(\d{1,2})\s+" + _MONTH + r",?\s+(\d{4})", re.IGNORECASE)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUMERIC = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def check_draft(
    situation: Situation, eml: bytes, *, known_domains: frozenset[str] = frozenset()
) -> list[str]:
    msg = email.message_from_bytes(eml, policy=policy.default)
    body = msg.get_body(preferencelist=("plain",))
    text = f"{msg['Subject'] or ''}\n{body.get_content() if body else ''}"
    issues = []

    for ident in sorted(set(_IDENTIFIER.findall(situation.situation))):
        if ident not in text:
            issues.append(f"{ident} from the card is missing")

    card_pos = set(_PO_REF.findall(situation.situation)) | set(
        re.findall(r"\b\d{5}\b", situation.situation)
    )
    for po in sorted(set(_PO_REF.findall(text)) - card_pos):
        issues.append(f"PO {po} is not on the card")

    for address in sorted(set(_ADDRESS.findall(text))):
        domain = address.rstrip(".").lower().rsplit("@", 1)[1]
        if not domain.endswith(".example"):
            issues.append(f"{address} is not a fictional .example address")
        elif domain not in known_domains and (lookalike := _lookalike(domain, known_domains)):
            issues.append(f"domain {domain} looks like a misspelling of {lookalike}")

    sent = parsedate_to_datetime(msg["Date"]).date()
    for header in _QUOTE_HEADER.findall(text):
        dates = _dates_in(header)
        if dates and all(d > sent for d in dates):
            issues.append(f"quoted message dated {max(dates)} is after this email ({sent})")

    if situation.attachment:
        names = [part.get_filename() for part in msg.iter_attachments()]
        if situation.attachment not in names:
            issues.append(f"attachment {situation.attachment} is missing")
    return issues


def _lookalike(domain: str, known: frozenset[str]) -> str | None:
    """A story domain this one matches once hyphens and dots are ignored, if any."""
    squash = lambda d: d.removesuffix(".example").replace("-", "").replace(".", "")  # noqa: E731
    return next((k for k in sorted(known) if squash(k) == squash(domain)), None)


def known_domains(situations: list[Situation]) -> frozenset[str]:
    """The story's email domains: every supplier's, the senders' on the cards, and the buyer's."""
    from seed.story import VENDORS

    domains = {d for vendor in VENDORS for d in vendor.domains}
    domains |= {s.sender_email.rsplit("@", 1)[1].lower() for s in situations}
    return frozenset(domains | {"northbeam.example"})


def _dates_in(line: str) -> list[date]:
    """Every reading of the first date in the line. A numeric date like 07/02/2027 is ambiguous
    (day/month or month/day), so both valid readings are returned."""
    candidates: list[tuple[int, int, int]] = []
    if m := _ISO.search(line):
        candidates.append((int(m[1]), int(m[2]), int(m[3])))
    elif m := _MONTH_DAY_YEAR.search(line):
        candidates.append((int(m[3]), _MONTHS.index(m[1][:3].lower()) + 1, int(m[2])))
    elif m := _DAY_MONTH_YEAR.search(line):
        candidates.append((int(m[3]), _MONTHS.index(m[2][:3].lower()) + 1, int(m[1])))
    elif m := _NUMERIC.search(line):
        a, b, year = int(m[1]), int(m[2]), int(m[3])
        candidates += [(year, b, a), (year, a, b)]
    result = []
    for year, month, day in candidates:
        try:
            result.append(date(year, month, day))
        except ValueError:
            continue
    return result


def main() -> int:
    here = Path(__file__).resolve().parents[1] / "owner_set"
    situations = load_situations(here / "situations.toml")
    domains = known_domains(situations)
    failed = 0
    for s in situations:
        path = here / "drafts" / f"{s.id}.eml"
        if not path.exists():
            print(f"{s.id}: no draft")
            failed += 1
            continue
        issues = check_draft(s, path.read_bytes(), known_domains=domains)
        failed += bool(issues)
        print(f"{s.id}: {'; '.join(issues) or 'ok'}")
    print(f"{len(situations) - failed}/{len(situations)} drafts pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
