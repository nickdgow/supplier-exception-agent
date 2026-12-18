"""Step 0, prepare (PRD §10, brief §5): contact details out, supplier identified in code.

Redaction is deterministic code, so it's tested exhaustively here, including against the 20
owner-set emails: no contact detail may survive, and no fact the agent needs may be lost.
"""

import email
import re
from datetime import UTC, date, datetime
from email import policy
from email.utils import parseaddr
from pathlib import Path

import pytest

from app.agent.prepare import Sender, names_in_headers, prepare, redact, sender_for
from app.models import (
    ContractManufacturer,
    Message,
    MessageAttachment,
    SenderDomain,
    Settings,
    Supplier,
)

DRAFTS = sorted(Path("evals/owner_set/drafts").glob("S*.eml"))
DRAFTED = sorted(Path("evals/drafted/messages").glob("D*.eml"))
# Display names that are teams or companies, not people, reviewed by eye. They are not
# personal data, and redacting them word by word would remove facts ("US customs").
NOT_PEOPLE = {
    "Operations Desk",
    "US Port Entry Clearance",
    "Lumen Optics Product Management",
    "Strand Interconnect Order Desk",
    "Cobalt Circuits Accounts Receivable",
    "Sablepoint Optics Customer Service",
    "Kestrel Motion Quality Assurance",
    "Calderwick Plastics Credit Department",
    "Tessaro Cable Works Product Management",
    "Volta Cells Sales",
    "Tessaro Cable Works Orders",
    "Halbrook Finch Supplier Portal",
    "Fenwrick Sensors Customer Service",
}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


# --- redact: pure -------------------------------------------------------------------


def test_email_addresses_are_replaced():
    out = redact("Contact k.tran@meridian-assembly.example or ops@acme.example today.")
    assert out.text == "Contact [email] or [email] today."
    assert out.counts["email"] == 2


@pytest.mark.parametrize(
    "phone",
    [
        "510-555-0143",
        "(555) 019-2834",
        "+81 3-1234-5678",
        "+1 415 555 0100",
        "415.555.0100",
        "555-0193",
    ],
)
def test_phone_numbers_are_replaced(phone):
    out = redact(f"Call me on {phone} if needed.")
    assert out.text == "Call me on [phone] if needed."
    assert out.counts["phone"] == 1


@pytest.mark.parametrize(
    "fact",
    [
        "PO 10233",
        "PO 10233-2",
        "PO#10241",
        "ships 2027-02-24",
        "ships 3/14",
        "AWB 618-22047315",
        "1,200 pcs",
        "part 2210-M",
        "WO-5002",
        "POs 10233 / 10241",
        "POs 10233 and 10241",
        "qty 400 by 03/09/2027",
    ],
)
def test_facts_the_agent_needs_are_never_treated_as_phone_numbers(fact):
    assert redact(fact).text == fact


def test_known_names_are_replaced_in_full_and_in_part():
    out = redact("Kim Tran here. As Kim said, Tran's team is short.", names=["Kim Tran"])
    assert out.text == "[name] here. As [name] said, [name]'s team is short."


def test_greetings_lose_the_name():
    assert redact("Hi Sam,\nRemaining 300 pcs ship 3/14.").text == (
        "Hi [name],\nRemaining 300 pcs ship 3/14."
    )
    assert redact("Hi team,\nupdate below").text == "Hi team,\nupdate below"


def test_a_signature_block_is_removed_but_the_quoted_thread_is_kept():
    body = (
        "New date is 3/14.\n\nBest regards,\nJo Rivera\nSales Manager\nAcme Plastics\n"
        "Tel 510-555-0143\n\n-----Original Message-----\nFrom: Sam <sam@northbeam.example>\n"
        "Please confirm PO 10233."
    )
    out = redact(body)
    assert "Sales Manager" not in out.text
    assert "Please confirm PO 10233." in out.text
    assert "-----Original Message-----" in out.text
    assert out.counts["signature"] == 1


def test_a_sign_off_with_a_name_on_the_same_line_is_a_signature():
    out = redact("Will ship Monday.\nThanks, Kim\nMeridian Assembly")
    assert out.text.startswith("Will ship Monday.")
    assert "Kim" not in out.text and "Meridian Assembly" not in out.text


def test_a_sentence_starting_with_thanks_is_not_a_signature():
    text = "Thanks for the update on PO 10233.\nWe ship 3/14."
    assert redact(text).text == text


def test_a_bare_name_greeting_loses_the_name():
    assert redact("Sam,\n\nPlease see below.").text == "[name],\n\nPlease see below."


def test_a_greeting_with_a_title_loses_the_name():
    assert redact("Dear Mr. Carter,\nupdate below").text == "Dear Mr. [name],\nupdate below"


@pytest.mark.parametrize("sign_off", ["Bset regards,", "Best regrads", "Thnaks,", "Kind regads,"])
def test_a_sign_off_with_a_typo_still_starts_a_signature(sign_off):
    out = redact(f"Ships 3/14.\n\n{sign_off}\n\nJo\nExport coordinator\nKestrel Motion")
    assert "Export coordinator" not in out.text
    assert out.text.startswith("Ships 3/14.")


def test_team_and_company_names_are_not_split_into_words():
    """Splitting 'US Port Entry Clearance' would turn 'US customs' into '[name] customs'."""
    names = {"US Port Entry Clearance", "Logistics Team", "Kenji Miller"}
    text = "It appears US customs needs this. Kenji will call. Logistics will book the pickup."
    assert redact(text, names).text == (
        "It appears US customs needs this. [name] will call. Logistics will book the pickup."
    )


def test_sent_from_my_phone_lines_are_removed():
    assert "iPhone" not in redact("Short 80 pcs.\n\nSent from my iPhone").text


def test_names_in_quoted_headers_are_found():
    body = "fyi\n\nFrom: Kim Tran <k.tran@meridian-assembly.example>\nTo: Sam Carter\nhello"
    assert names_in_headers(body) == {"Kim Tran", "Sam Carter"}


# --- the owner set: nothing leaks, nothing needed is lost --------------------------------


def _parse(path: Path):
    msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    body = msg.get_body(preferencelist=("plain",)).get_content()
    return msg, body


@pytest.mark.parametrize("path", DRAFTS + DRAFTED, ids=lambda p: p.stem)
def test_no_contact_detail_survives_in_the_eval_emails(path):
    msg, body = _parse(path)
    sender_name = parseaddr(msg["From"])[0]
    names = {sender_name, *names_in_headers(body)}
    out = redact(f"{msg['Subject']}\n{body}", names=names)
    assert not EMAIL.search(out.text), "an email address reached the model"
    for name in filter(None, names - NOT_PEOPLE):
        for part in name.split():
            if len(part) >= 3:
                assert not re.search(rf"\b{re.escape(part)}\b", out.text), f"name part {part!r}"
    for phone in ("510-555-0143", "(555) 019-2834"):
        assert phone not in out.text


# A postal address in a signature is a contact detail, so its ZIP code may go with it.
ADDRESS_LINE = re.compile(r",\s*[A-Z]{2}\s+\d{5}\b")
FACT = re.compile(
    r"\b(?:\d{5}(?:-\d)?|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{3}-\d{8}|WO-\d{4})\b"
)


@pytest.mark.parametrize("path", DRAFTS + DRAFTED, ids=lambda p: p.stem)
def test_every_order_number_date_and_waybill_survives_in_the_eval_emails(path):
    msg, body = _parse(path)
    names = {parseaddr(msg["From"])[0], *names_in_headers(body)}
    before = [
        f for line in body.splitlines() if not ADDRESS_LINE.search(line) for f in FACT.findall(line)
    ]
    after = redact(body, names=names).text
    assert sorted(f for f in before if f in after) == sorted(before), set(before) - set(
        FACT.findall(after)
    )


def test_the_eval_emails_are_present():
    assert len(DRAFTS) == 20
    assert len(DRAFTED) == 60


# --- supplier from the sender's domain: DB ----------------------------------------------


@pytest.fixture
def acme(db) -> Supplier:
    s = Supplier(name="Acme Plastics")
    db.add(s)
    db.flush()
    db.add(SenderDomain(supplier_id=s.id, domain="acme-plastics.example"))
    db.flush()
    return s


@pytest.mark.parametrize(
    "sender",
    ["jo@acme-plastics.example", "JO@Acme-Plastics.Example", "jo@mail.acme-plastics.example"],
)
def test_the_supplier_is_found_from_the_sender_domain(db, acme, sender):
    assert sender_for(db, sender) == Sender(supplier_id=acme.id)


@pytest.mark.parametrize(
    "sender",
    [
        "jo@acme-plastics.example.attacker.test",
        "jo@evil-acme-plastics.example",
        "jo@unknown.example",
        "not-an-address",
    ],
)
def test_lookalike_and_unknown_domains_match_no_supplier(db, acme, sender):
    assert sender_for(db, sender) == Sender()


@pytest.fixture
def meridian(db) -> ContractManufacturer:
    cm = ContractManufacturer(name="Meridian Assembly")
    db.add(cm)
    db.flush()
    db.add(SenderDomain(cm_id=cm.id, domain="meridian-assembly.example"))
    db.flush()
    return cm


def test_the_cm_is_found_from_the_sender_domain(db, acme, meridian):
    assert sender_for(db, "k.tran@meridian-assembly.example") == Sender(cm_id=meridian.id)


def test_prepare_records_a_cm_sender_in_the_trace(db, meridian):
    _settings(db)
    msg = Message(
        received_at=datetime(2027, 2, 10, 9, 0, tzinfo=UTC),
        sender="k.tran@meridian-assembly.example",
        subject="7700-T kit shortage",
        body="Only 120 kits on hand.",
    )
    db.add(msg)
    db.flush()
    prepared = prepare(db, msg)
    assert (prepared.supplier_id, prepared.cm_id) == (None, meridian.id)
    assert prepared.trace()["sender"] == "cm"


# --- prepare: the whole step ---------------------------------------------------------


def _settings(db, redact_contact_details: bool = True) -> None:
    db.add(
        Settings(
            id=1,
            sim_date=date(2027, 2, 10),
            dock_to_build_days=5,
            redact_contact_details=redact_contact_details,
        )
    )
    db.flush()


def _acme_message(db) -> Message:
    m = Message(
        received_at=datetime(2027, 2, 10, 9, 0, tzinfo=UTC),
        sender="jo.rivera@acme-plastics.example",
        sender_name="Jo Rivera",
        subject="PO 10233 - new ship date",
        body=(
            "Hi Sam,\nRemaining 300 pcs of PO 10233 ship 3/14.\n\nRegards,\nJo Rivera\n510-555-0143"
        ),
    )
    db.add(m)
    db.flush()
    return m


def test_prepare_identifies_the_supplier_and_redacts(db, acme):
    _settings(db)
    prepared = prepare(db, _acme_message(db))
    assert prepared.supplier_id == acme.id
    assert "Jo" not in prepared.body and "Sam" not in prepared.body
    assert "510-555-0143" not in prepared.body
    assert "Remaining 300 pcs of PO 10233 ship 3/14." in prepared.body
    assert prepared.subject == "PO 10233 - new ship date"


def test_prepare_sends_text_as_is_when_the_deployment_turns_redaction_off(db, acme):
    _settings(db, redact_contact_details=False)
    msg = _acme_message(db)
    prepared = prepare(db, msg)
    assert prepared.body == msg.body
    assert prepared.redactions == {}


def test_attachments_are_counted_never_read(db, acme):
    _settings(db)
    msg = _acme_message(db)
    db.add(
        MessageAttachment(
            message_id=msg.id,
            filename="housing-rev-C.pdf",
            mime_type="application/pdf",
            size_bytes=9,
        )
    )
    db.flush()
    prepared = prepare(db, msg)
    assert prepared.attachment_count == 1
    assert "housing-rev-C" not in prepared.body  # not even the file name reaches the model


def test_the_trace_records_counts_never_content(db, acme):
    """The step trace is kept for error analysis; it must not copy contact details out."""
    _settings(db)
    trace = prepare(db, _acme_message(db)).trace()
    assert trace["step"] == "prepare"
    assert trace["supplier_id"] == acme.id
    assert trace["sender"] == "supplier"
    assert trace["redacted"]["signature"] == 1  # the phone number went with the signature
    flat = repr(trace)
    assert "510-555-0143" not in flat and "Jo Rivera" not in flat and "@" not in flat
