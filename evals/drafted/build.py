"""Render the drafted messages to .eml and check each one against the seed (PRD §11).

The checks catch the errors a drafter makes when writing from memory instead of from the data: a PO
line or part that doesn't exist, a PO number the facts don't account for, a "wrong" PO number that
is really someone else's order, a sender the seed doesn't know, mail quoted from the future, a reply
to a message that comes later. Roughening is the same seeded code the owner set uses, at the same
rate, so the two sets differ by writer and nothing else.

Run: python -m evals.drafted.build           (write the .eml files)
     python -m evals.drafted.build --check   (exit 1 if any message has an issue)
"""

import csv
import mimetypes
import re
import sys
import tomllib
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from pathlib import Path

from app.enums import ExceptionType
from evals.emailgen.check import _QUOTE_HEADER, _dates_in
from evals.emailgen.prompt import BUYER
from evals.emailgen.roughen import roughen
from seed.story import SIM_DATE

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "messages.toml"
INTENDED = HERE / "intended.toml"
OUT = HERE / "messages"
SEED = HERE.parents[1] / "seed" / "exports"
ROUGHEN_RATE = 0.03  # the owner set's rate (PRD §11)
# Fictional domains that aren't suppliers: a customs broker, a carrier, the buyer's company.
OTHER_DOMAINS = frozenset(
    {"northbeam.example", "harborline-customs.example", "swiftfreight.example"}
)

_PART = re.compile(r"\b\d{4}-[A-Z]\d?\b")
_PO = re.compile(r"(?<![\d-])1\d{4}(?!\d)")  # PO10233, PO#10233, 10233-2
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@dataclass(frozen=True)
class Drafted:
    id: str
    sent: datetime
    from_name: str
    from_email: str
    subject: str
    body: str
    story: str = ""
    cc: str = ""
    in_reply_to: str = ""
    attachment: str = ""
    po_lines: tuple[str, ...] = ()  # "PO:line" the message is about
    candidates: tuple[str, ...] = ()  # when it is ambiguous: every line it could mean
    parts: tuple[str, ...] = ()
    wrong_po: str = ""  # a PO number written wrongly on purpose (must not exist)
    new_parts: tuple[
        str, ...
    ] = ()  # named on purpose but not set up yet: a successor, an alternate

    @property
    def domain(self) -> str:
        return self.from_email.rsplit("@", 1)[1].lower()


def load(path: Path = SOURCE) -> list[Drafted]:
    data = tomllib.loads(path.read_text())
    messages, seen = [], set()
    for raw in data.get("message", []):
        facts = raw.pop("facts", {})
        if raw["id"] in seen:
            raise ValueError(f"duplicate message id {raw['id']}")
        seen.add(raw["id"])
        messages.append(
            Drafted(
                **raw,
                po_lines=tuple(facts.get("po_lines", ())),
                candidates=tuple(facts.get("candidates", ())),
                parts=tuple(facts.get("parts", ())),
                wrong_po=facts.get("wrong_po", ""),
                new_parts=tuple(facts.get("new_parts", ())),
            )
        )
    return messages


def load_intended(path: Path = INTENDED) -> dict[str, dict]:
    return tomllib.loads(path.read_text())


def render(m: Drafted, by_id: dict[str, Drafted] | None = None) -> bytes:
    msg = EmailMessage()
    msg["Message-ID"] = _message_id(m)
    msg["Date"] = format_datetime(m.sent)
    msg["From"] = formataddr((m.from_name, m.from_email))
    msg["To"] = BUYER
    if m.cc:
        msg["Cc"] = m.cc
    msg["Subject"] = m.subject
    if m.in_reply_to and by_id and m.in_reply_to in by_id:
        msg["In-Reply-To"] = msg["References"] = _message_id(by_id[m.in_reply_to])
    body = roughen(m.body, seed=zlib.crc32(m.id.encode()), rate=ROUGHEN_RATE)
    msg.set_content(body.strip("\n") + "\n")
    if m.attachment:
        mime = mimetypes.guess_type(m.attachment)[0] or "application/octet-stream"
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(
            b"Placeholder for the eval set: not a real file.",
            maintype=maintype,
            subtype=subtype,
            filename=m.attachment,
        )
        msg.set_boundary(f"=={m.id}.drafted==")  # the default is random; the files must not drift
    return msg.as_bytes()


def render_all(messages: list[Drafted]) -> dict[str, bytes]:
    by_id = {m.id: m for m in messages}
    return {m.id: render(m, by_id) for m in messages}


def _message_id(m: Drafted) -> str:
    return f"<{m.id}.drafted@{m.domain}>"


def check(messages: list[Drafted], *, intended: dict[str, dict]) -> list[str]:
    seed = _Seed.load()
    by_id = {m.id: m for m in messages}
    issues = []
    for m in messages:
        issues += [f"{m.id}: {i}" for i in _check_one(m, seed, by_id)]
        label = intended.get(m.id)
        if label is None:
            issues.append(f"{m.id}: no intended label")
        elif label.get("type") not in set(ExceptionType):
            issues.append(f"{m.id}: intended type {label.get('type')} is not in the taxonomy")
    issues += [f"{i}: intended label has no message" for i in intended if i not in by_id]
    return issues


def _check_one(m: Drafted, seed: "_Seed", by_id: dict[str, Drafted]) -> list[str]:
    issues = []
    text = f"{m.subject}\n{m.body}"
    for ref in (*m.po_lines, *m.candidates):
        if ref not in seed.lines:
            issues.append(f"PO line {ref} is not in the seed")
    for part in sorted({*m.parts, *_PART.findall(text)} - set(m.new_parts)):
        if part not in seed.parts:
            issues.append(f"part {part} is not in the seed")
    for part in m.new_parts:
        if part in seed.parts:
            issues.append(f"new part {part} exists in the seed: list it under parts")

    facts_pos = {ref.split(":")[0] for ref in (*m.po_lines, *m.candidates)}
    allowed = facts_pos | ({m.wrong_po} if m.wrong_po else set())
    for po in sorted(set(_PO.findall(text)) - allowed):
        issues.append(f"PO {po} in the text is not in the facts")
    if m.wrong_po and m.wrong_po in seed.pos:
        issues.append(f"wrong PO {m.wrong_po} exists in the seed: pick one that doesn't")
    if not m.wrong_po:
        for po in sorted({ref.split(":")[0] for ref in m.po_lines}):
            if not re.search(rf"(?<![\d-]){po}(?!\d)", text):
                issues.append(f"PO {po} from the facts is not in the text")

    if m.domain not in seed.domains:
        issues.append(f"sender domain {m.domain} is not in the seed")
    for address in sorted(set(_ADDRESS.findall(f"{text}\n{m.cc}"))):
        domain = address.rstrip(".").lower().rsplit("@", 1)[1]
        if not domain.endswith(".example") or domain not in seed.domains:
            issues.append(f"address {address} is not a known fictional domain")

    if m.sent.astimezone(UTC).date() > SIM_DATE:
        issues.append(f"sent {m.sent:%Y-%m-%d} is after the sim date")
    for header in _QUOTE_HEADER.findall(m.body):
        dates = _dates_in(header)
        if dates and all(d > m.sent.date() for d in dates):
            issues.append(f"quoted message dated {max(dates)} is after this message")
    if m.in_reply_to:
        earlier = by_id.get(m.in_reply_to)
        if earlier is None or earlier.sent >= m.sent:
            issues.append(f"replies to {m.in_reply_to}, which is not an earlier message")
    return issues


@dataclass(frozen=True)
class _Seed:
    lines: frozenset[str]
    pos: frozenset[str]
    parts: frozenset[str]
    domains: frozenset[str]

    @classmethod
    def load(cls) -> "_Seed":
        rows = _csv("erp/po_lines.csv")
        domains = set(OTHER_DOMAINS)
        for row in (*_csv("erp/vendors.csv"), *_csv("erp/contract_manufacturers.csv")):
            domains |= {d.strip().lower() for d in row["email_domains"].split(";") if d.strip()}
        return cls(
            lines=frozenset(f"{r['po_number']}:{r['line_no']}" for r in rows),
            pos=frozenset(r["po_number"] for r in rows),
            parts=frozenset(r["part_number"] for r in _csv("erp/items.csv")),
            domains=frozenset(domains),
        )


def _csv(name: str) -> list[dict[str, str]]:
    with (SEED / name).open(newline="") as f:
        return list(csv.DictReader(f))


def write(messages: list[Drafted], out: Path = OUT) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rendered = render_all(messages)
    for stale in out.glob("*.eml"):
        if stale.stem not in rendered:
            stale.unlink()
    for id_, eml in rendered.items():
        (out / f"{id_}.eml").write_bytes(eml)


def main(argv: list[str]) -> int:
    messages = load()
    if "--check" not in argv:
        write(messages)
    issues = check(messages, intended=load_intended())
    for issue in issues:
        print(issue)
    print(f"{len(messages)} messages, {len(issues)} issues")
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
