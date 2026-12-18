"""The ~60 drafted gold-set messages (PRD §11): format, grounding in the seed, and the checker.

The checker is what makes a drafted message trustworthy before the owner labels it: every PO line
and part it cites exists in the seed, no PO number appears that the message's facts don't account
for, quoted mail is older than the message quoting it, and every sender is a fictional domain the
seed knows. The intended labels live in a separate file the owner never sees while labeling.
"""

import email
from email import policy
from pathlib import Path

import pytest

from app.enums import ExceptionType
from evals.drafted import build

MESSAGE = """
[[message]]
id = "D01"
sent = 2027-02-10T07:40:00+08:00
from_name = "Jo Rivera"
from_email = "jo.rivera@acme-plastics.example"
subject = "PO#10233 update"
body = '''
Hi Sam,

The remaining 300 pcs of 4410-B on PO#10233 will now ship 3/14.

Regards,
Jo
'''
[message.facts]
po_lines = ["10233:2"]
parts = ["4410-B"]
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "messages.toml"
    path.write_text('status = "draft"\n' + text)
    return path


def _issues(tmp_path: Path, text: str, intended: dict | None = None) -> list[str]:
    messages = build.load(_write(tmp_path, text))
    labels = intended if intended is not None else {m.id: {"type": "delay"} for m in messages}
    return build.check(messages, intended=labels)


def test_a_grounded_message_has_no_issues(tmp_path):
    assert _issues(tmp_path, MESSAGE) == []


def test_a_po_line_missing_from_the_seed_is_an_issue(tmp_path):
    issues = _issues(tmp_path, MESSAGE.replace('"10233:2"', '"10233:9"'))
    assert any("10233:9" in i and "not in the seed" in i for i in issues)


def test_a_part_missing_from_the_seed_is_an_issue(tmp_path):
    text = MESSAGE.replace('parts = ["4410-B"]', 'parts = ["4410-B", "9999-Q"]')
    assert any("9999-Q" in i for i in _issues(tmp_path, text))


def test_a_part_number_in_the_text_that_the_seed_lacks_is_an_issue(tmp_path):
    text = MESSAGE.replace("300 pcs of 4410-B", "300 pcs of 4410-B and 20 of 4411-Z")
    assert any("4411-Z" in i for i in _issues(tmp_path, text))


def test_a_new_part_named_on_purpose_is_allowed_when_the_facts_name_it(tmp_path):
    # A successor or a proposed alternate isn't in the item master yet; that's the point.
    text = MESSAGE.replace("300 pcs of 4410-B", "300 pcs of 4410-B, or 4410-C").replace(
        'parts = ["4410-B"]', 'parts = ["4410-B"]\nnew_parts = ["4410-C"]'
    )
    assert _issues(tmp_path, text) == []


def test_a_new_part_that_really_exists_is_an_issue(tmp_path):
    text = MESSAGE.replace('parts = ["4410-B"]', 'parts = ["4410-B"]\nnew_parts = ["2210-M"]')
    assert any("2210-M" in i and "exists" in i for i in _issues(tmp_path, text))


def test_a_po_number_the_facts_do_not_account_for_is_an_issue(tmp_path):
    text = MESSAGE.replace("will now ship 3/14.", "will now ship 3/14, same as PO 10244.")
    assert any("10244" in i for i in _issues(tmp_path, text))


def test_a_po_number_written_against_the_letters_is_still_found(tmp_path):
    # "PO10233": no space or '#' between the letters and the number.
    assert _issues(tmp_path, MESSAGE.replace("PO#10233", "PO10233")) == []
    text = MESSAGE.replace("will now ship 3/14.", "will now ship 3/14, as PO10244.")
    assert any("10244" in i for i in _issues(tmp_path, text))


def test_a_deliberately_wrong_po_number_is_allowed_when_the_facts_name_it(tmp_path):
    text = MESSAGE.replace("PO#10233", "PO#10546").replace(
        'po_lines = ["10233:2"]', 'po_lines = ["10233:2"]\nwrong_po = "10546"'
    )
    assert _issues(tmp_path, text) == []


def test_a_wrong_po_number_that_really_exists_is_an_issue(tmp_path):
    # A "wrong" PO that is someone else's real order tests something else: say so, don't drift.
    text = MESSAGE.replace("PO#10233", "PO#10244").replace(
        'po_lines = ["10233:2"]', 'po_lines = ["10233:2"]\nwrong_po = "10244"'
    )
    assert any("10244" in i and "exists" in i for i in _issues(tmp_path, text))


def test_a_cited_po_line_whose_po_number_never_appears_is_an_issue(tmp_path):
    text = MESSAGE.replace("PO#10233", "your order")
    assert any("10233" in i and "not in the text" in i for i in _issues(tmp_path, text))


def test_a_sender_domain_the_seed_does_not_know_is_an_issue(tmp_path):
    text = MESSAGE.replace("acme-plastics.example", "acmeplastics.example")
    assert any("acmeplastics.example" in i for i in _issues(tmp_path, text))


def test_a_real_world_address_in_the_text_is_an_issue(tmp_path):
    text = MESSAGE.replace("Regards,", "Write to ops@acme.com.\n\nRegards,")
    assert any("ops@acme.com" in i for i in _issues(tmp_path, text))


def test_a_message_sent_after_the_sim_date_is_an_issue(tmp_path):
    text = MESSAGE.replace("2027-02-10T07:40", "2027-02-12T07:40")
    assert any("after the sim date" in i for i in _issues(tmp_path, text))


def test_quoted_mail_dated_after_the_message_is_an_issue(tmp_path):
    text = MESSAGE.replace(
        "Regards,\nJo", "Regards,\nJo\n\nOn Feb 11, 2027, Sam Carter wrote:\n> ok"
    )
    assert any("quoted" in i for i in _issues(tmp_path, text))


def test_a_reply_names_the_message_it_answers(tmp_path):
    second = (
        MESSAGE.replace('"D01"', '"D02"')
        .replace("2027-02-10T07:40", "2027-02-10T09:15")
        .replace("subject =", 'in_reply_to = "D01"\nsubject =')
    )
    messages = build.load(_write(tmp_path, MESSAGE + second))
    reply = email.message_from_bytes(build.render_all(messages)["D02"], policy=policy.default)
    assert reply["In-Reply-To"] == "<D01.drafted@acme-plastics.example>"


def test_a_reply_must_point_at_an_earlier_message(tmp_path):
    second = MESSAGE.replace('"D01"', '"D02"').replace(
        "subject =", 'in_reply_to = "D03"\nsubject ='
    )
    assert any("D03" in i for i in _issues(tmp_path, MESSAGE + second))


def test_every_message_needs_an_intended_label_and_every_label_a_message(tmp_path):
    issues = _issues(tmp_path, MESSAGE, intended={"D09": {"type": "delay"}})
    assert any("D01" in i and "no intended label" in i for i in issues)
    assert any("D09" in i and "no message" in i for i in issues)


def test_an_intended_type_outside_the_taxonomy_is_an_issue(tmp_path):
    issues = _issues(tmp_path, MESSAGE, intended={"D01": {"type": "price_change"}})
    assert any("price_change" in i for i in issues)


def test_duplicate_ids_are_refused(tmp_path):
    with pytest.raises(ValueError, match="D01"):
        build.load(_write(tmp_path, MESSAGE + MESSAGE))


def test_rendering_keeps_every_digit_and_names_the_attachment(tmp_path):
    text = MESSAGE.replace("subject =", 'attachment = "schedule.pdf"\nsubject =')
    [m] = build.load(_write(tmp_path, text))
    msg = email.message_from_bytes(build.render(m), policy=policy.default)
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "300 pcs of 4410-B" in body and "3/14" in body
    assert [a.get_filename() for a in msg.iter_attachments()] == ["schedule.pdf"]
    assert msg["Message-ID"] == "<D01.drafted@acme-plastics.example>"


def test_rendering_is_the_same_every_time_even_with_an_attachment(tmp_path):
    text = MESSAGE.replace("subject =", 'attachment = "schedule.pdf"\nsubject =')
    [m] = build.load(_write(tmp_path, text))
    assert build.render(m) == build.render(m)


# The committed set.


def test_the_committed_set_has_sixty_messages_and_passes_every_check():
    messages = build.load()
    assert len(messages) == 60
    assert build.check(messages, intended=build.load_intended()) == []


def test_the_committed_eml_files_match_the_source():
    for id_, eml in build.render_all(build.load()).items():
        path = build.OUT / f"{id_}.eml"
        assert path.read_bytes() == eml, f"{id_}: run python -m evals.drafted.build"
    assert len(list(build.OUT.glob("*.eml"))) == 60


def test_the_mix_covers_every_type_and_about_twenty_not_exceptions_across_the_eighty():
    types = [label["type"] for label in build.load_intended().values()]
    for t in ExceptionType:
        assert types.count(t) >= 2, t
    # The owner set adds a few more; the PRD aims for ~20 of 80.
    assert 12 <= types.count(ExceptionType.NOT_EXCEPTION) <= 18


def test_the_story_messages_m1_to_m14_are_all_there():
    story = {m.story for m in build.load() if m.story}
    expected = {f"M{n}" for n in range(1, 15) if n != 7} | {"M7a", "M7b"}
    assert story == expected
