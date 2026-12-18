"""Automatic checks on generated drafts, before the owner's review (PRD §11).

Each check comes from an error the writing model actually made in the first run.
"""

from email.message import EmailMessage
from pathlib import Path

import pytest

from evals.emailgen.cards import load_situations
from evals.emailgen.check import check_draft

CARD = """
[[situation]]
id = "S06"
sent = "2027-02-08T11:00:00-05:00"
sender_name = "Grace Oduya"
sender_role = "quality engineer"
sender_company = "Meridian Assembly"
sender_email = "g.oduya@meridian-assembly.example"
situation = "180 x 2210-M servos (consigned stock) are quarantined after a humidity excursion."
omits_or_gets_wrong = "No timeline."
buyer_did = "Routed it to quality."
"""

CLEAN = (
    "Hi Sam,\n\nOver the weekend we had a humidity excursion. 180 x 2210-M servos are in "
    "quarantine.\n\nGrace"
)


def _card(tmp_path: Path, extra: str = ""):
    path = tmp_path / "cards.toml"
    path.write_text(CARD + extra)
    return load_situations(path)[0]


def _eml(body: str, *, subject: str = "Humidity excursion", attachment: str | None = None) -> bytes:
    msg = EmailMessage()
    msg["Date"] = "Mon, 08 Feb 2027 11:00:00 -0500"
    msg["From"] = "Grace Oduya <g.oduya@meridian-assembly.example>"
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment:
        msg.add_attachment(b"x", maintype="application", subtype="pdf", filename=attachment)
    return msg.as_bytes()


def test_a_faithful_draft_has_no_issues(tmp_path):
    assert check_draft(_card(tmp_path), _eml(CLEAN)) == []


def test_an_identifier_from_the_card_must_survive(tmp_path):
    issues = check_draft(_card(tmp_path), _eml(CLEAN.replace("2210-M", "the")))

    assert any("2210-M" in i for i in issues)


@pytest.mark.parametrize("ref", ["PO 10233-2", "PO#10233", "po 10233"])
def test_a_po_number_not_on_the_card_is_flagged(tmp_path, ref):
    # Seen: the writer attached Acme's PO 10233 to Kestrel servos at the CM.
    issues = check_draft(_card(tmp_path), _eml(CLEAN + f"\nRef: {ref}"))

    assert any("10233" in i and "not on the card" in i for i in issues)


def test_po_numbers_on_the_card_are_fine_with_a_line_suffix(tmp_path):
    card = _card(tmp_path).__class__(**{**_card(tmp_path).__dict__, "situation": "PO 10251 slips."})

    assert check_draft(card, _eml("About PO 10251-1: it slips.")) == []


def test_an_address_outside_example_domains_is_flagged(tmp_path):
    issues = check_draft(_card(tmp_path), _eml(CLEAN + "\nCopy: ops@realbroker.com"))

    assert any("ops@realbroker.com" in i for i in issues)


@pytest.mark.parametrize(
    "header",
    [
        "On May 12, 2027, Sam Carter <sam.carter@northbeam.example> wrote:",
        "Date: Thu, Feb 11, 2027 at 4:15 PM",
        "> Sent: Friday, 12 February 2027 09:00",
        "On 2027-02-09, Jo wrote:",
    ],
)
def test_a_quoted_or_forwarded_message_dated_after_the_email_is_flagged(tmp_path, header):
    # Seen: a forward dated three days after the email; a quoted request three months after.
    issues = check_draft(_card(tmp_path), _eml(CLEAN + f"\n\n{header}\n> earlier text"))

    assert any("after this email" in i for i in issues)


@pytest.mark.parametrize(
    "header",
    [
        "On Feb 5, 2027, Sam Carter wrote:",
        "Date: Mon, Feb 1, 2027 at 3:45 PM",
        "On 07/02/2027 Jo Rivera wrote:",  # day/month, as some writers use
        "Sent: Monday, February 8, 2027 8:00 AM",  # same day
    ],
)
def test_earlier_quoted_messages_are_fine(tmp_path, header):
    assert check_draft(_card(tmp_path), _eml(CLEAN + f"\n\n{header}\n> earlier text")) == []


def test_dates_in_the_body_are_not_treated_as_quoted_messages(tmp_path):
    # A future ship date is normal content.
    assert check_draft(_card(tmp_path), _eml(CLEAN + "\nNew date: Mar 23, 2027.")) == []


def test_a_card_with_an_attachment_needs_it_on_the_draft(tmp_path):
    card = _card(tmp_path, 'attachment = "drawing.pdf"\n')

    assert any("drawing.pdf" in i for i in check_draft(card, _eml(CLEAN)))
    assert check_draft(card, _eml(CLEAN, attachment="drawing.pdf")) == []


KNOWN = frozenset({"lumen-optics.example", "meridian-assembly.example", "northbeam.example"})


def test_a_misspelled_story_domain_is_flagged(tmp_path):
    # Seen twice in S01: the writer dropped the hyphen from Lumen Optics' domain.
    body = "From: Elena <elena@lumenoptics.example>\nThe quarantined stock is 2210-M."
    issues = check_draft(_card(tmp_path), _eml(body), known_domains=KNOWN)

    assert any("lumenoptics.example" in i and "lumen-optics.example" in i for i in issues)


def test_the_story_domain_spelled_right_passes(tmp_path):
    body = "From: Elena <elena@lumen-optics.example>\nThe quarantined stock is 2210-M."

    assert not [
        i for i in check_draft(_card(tmp_path), _eml(body), known_domains=KNOWN) if "domain" in i
    ]


def test_a_third_party_domain_not_in_the_story_passes(tmp_path):
    # Customs brokers and other third parties get their own fictional domains.
    body = "From: Kenji <k.miller@pacific-clearance.example>\nThe quarantined stock is 2210-M."

    assert not [
        i for i in check_draft(_card(tmp_path), _eml(body), known_domains=KNOWN) if "domain" in i
    ]
