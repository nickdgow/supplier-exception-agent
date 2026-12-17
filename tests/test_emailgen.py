"""Grounded gold-set emails (PRD §11): situation card + style card -> another model family -> rough.

No test here calls a real model. The writers are tested against a fake HTTP transport.
"""

import email
import json
import re
from email import policy
from pathlib import Path

import pytest

from app.enums import ExceptionType
from evals.emailgen.cards import FORMATS, STYLE_FORMATS, Situation, load_situations
from evals.emailgen.generate import generate
from evals.emailgen.prompt import PROMPT_VERSION, build_prompt
from evals.emailgen.roughen import roughen
from evals.emailgen.style import StyleCard, assign_styles
from evals.emailgen.writer import GoogleWriter, OpenAIWriter, writer_from_env

CARDS = Path(__file__).resolve().parents[1] / "evals" / "owner_set" / "situations.toml"

CARD = """
[[situation]]
id = "S01"
sent = "2027-02-08T16:42:00+01:00"
sender_name = "Marco Bianchi"
sender_role = "account manager at a distributor"
sender_company = "Arrowpoint Distribution"
sender_email = "marco.bianchi@arrowpoint.example"
situation = "PO 10270 for 40 pcs of 3105-L due 2027-02-24 is now likely mid-March."
omits_or_gets_wrong = "No firm date."
buyer_did = "Called the manufacturer directly and asked engineering about the 3105-L2."
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cards.toml"
    path.write_text(text)
    return path


def _one(tmp_path: Path, text: str = CARD) -> Situation:
    return load_situations(_write(tmp_path, text))[0]


# --- Situation cards -----------------------------------------------------------------------


def test_the_committed_cards_load_and_number_twenty():
    situations = load_situations(CARDS)

    assert [s.id for s in situations] == [f"S{n:02d}" for n in range(1, 21)]


def test_committed_cards_use_only_fictional_example_domains():
    for s in load_situations(CARDS):
        assert s.sender_email.endswith(".example"), s.id


@pytest.mark.parametrize("key", ["type", "exception_type", "expected_type", "label"])
def test_a_card_carrying_a_label_is_refused(tmp_path, key):
    # The protocol: the type is decided when the owner labels the finished email, blind.
    with pytest.raises(ValueError, match="label"):
        _one(tmp_path, CARD + f'{key} = "delay"\n')


def test_duplicate_card_ids_are_refused(tmp_path):
    with pytest.raises(ValueError, match="duplicate"):
        load_situations(_write(tmp_path, CARD + CARD))


def test_a_card_missing_a_field_is_refused(tmp_path):
    with pytest.raises(ValueError, match="buyer_did"):
        _one(tmp_path, CARD.replace('buyer_did = "Called', 'notes = "Called'))


def test_an_unknown_pinned_format_is_refused(tmp_path):
    with pytest.raises(ValueError, match="format"):
        _one(tmp_path, CARD + 'pinned_format = "telegram"\n')


# --- Style cards ---------------------------------------------------------------------------


def _situations(tmp_path: Path, n: int, pinned: dict[int, str] | None = None) -> list[Situation]:
    text = ""
    for i in range(1, n + 1):
        card = CARD.replace('id = "S01"', f'id = "S{i:02d}"')
        if pinned and i in pinned:
            card += f'pinned_format = "{pinned[i]}"\n'
        text += card
    return load_situations(_write(tmp_path, text))


def test_style_cards_are_reproducible_from_the_seed(tmp_path):
    situations = _situations(tmp_path, 20)

    assert assign_styles(situations, seed=7) == assign_styles(situations, seed=7)
    assert assign_styles(situations, seed=7) != assign_styles(situations, seed=8)


def test_a_pinned_format_is_kept(tmp_path):
    situations = _situations(tmp_path, 20, pinned={3: "forwarded"})

    for seed in range(10):
        assert assign_styles(situations, seed=seed)["S03"].format == "forwarded"


@pytest.mark.parametrize("seed", range(5))
def test_as_many_emails_as_lengths_use_every_length(tmp_path, seed):
    styles = assign_styles(_situations(tmp_path, len(STYLE_FORMATS)), seed=seed)

    assert sorted(s.format for s in styles.values()) == sorted(STYLE_FORMATS)


@pytest.mark.parametrize("seed", range(10))
def test_only_a_card_can_make_an_email_a_forward_reply_or_notice(tmp_path, seed):
    # A forward needs a third party's message; a reply needs a thread. That's the situation's call.
    styles = assign_styles(_situations(tmp_path, 20), seed=seed)

    assert {s.format for s in styles.values()} <= set(STYLE_FORMATS)


def test_no_committed_card_names_an_exception_type():
    situations = load_situations(CARDS)
    styles = assign_styles(situations, seed=2027)
    for s in situations:
        prompt = build_prompt(s, styles[s.id]).lower()
        named = [t for t in ExceptionType if t.value.replace("_", " ") in prompt]
        assert named == [], s.id


# --- Prompt --------------------------------------------------------------------------------


def _style(**overrides) -> StyleCard:
    fields = dict(
        format="short",
        fluency="non-native English speaker, mostly clear",
        tone="polite but hurried",
        quirks=("writes the PO number as 'PO#'",),
    )
    fields.update(overrides)
    return StyleCard(**fields)


def test_the_prompt_carries_the_situation_and_the_style(tmp_path):
    prompt = build_prompt(_one(tmp_path), _style())

    for fact in ("10270", "3105-L", "2027-02-24", "Marco Bianchi", "No firm date."):
        assert fact in prompt
    assert "non-native English" in prompt
    assert "PO#" in prompt


def test_the_prompt_never_reveals_what_the_buyer_did(tmp_path):
    prompt = build_prompt(_one(tmp_path), _style())

    assert "engineering about the 3105-L2" not in prompt
    assert "Called the manufacturer" not in prompt


def test_the_prompt_never_names_an_exception_type(tmp_path):
    prompt = build_prompt(_one(tmp_path), _style()).lower()

    for t in ExceptionType:
        assert t.value not in prompt
        assert t.value.replace("_", " ") not in prompt


def test_the_prompt_is_versioned():
    assert re.fullmatch(r"emailgen-v\d+", PROMPT_VERSION)


# --- Roughening ----------------------------------------------------------------------------

BODY = (
    "Hello Sam, regarding PO#10270 for 40 pcs of 3105-L, our manufacturer informs us the "
    "shipment originally scheduled for 2027-02-24 will likely move to mid-March. We apologise "
    "for the inconvenience and will update you as soon as possible. Best regards, Marco"
)


def test_roughening_is_reproducible_from_the_seed():
    assert roughen(BODY, seed=3, rate=0.3) == roughen(BODY, seed=3, rate=0.3)
    assert roughen(BODY, seed=3, rate=0.3) != roughen(BODY, seed=4, rate=0.3)


def test_roughening_at_rate_zero_changes_nothing():
    assert roughen(BODY, seed=3, rate=0.0) == BODY


def test_roughening_changes_some_words():
    assert roughen(BODY, seed=3, rate=0.3) != BODY


@pytest.mark.parametrize("seed", range(25))
def test_roughening_never_touches_a_token_with_a_digit_or_an_address(seed):
    text = BODY + " Contact: marco.bianchi@arrowpoint.example, RMA 7731, INV-55821."
    rough = roughen(text, seed=seed, rate=0.6)

    protected = re.findall(r"\S*[\d@]\S*", text)
    assert re.findall(r"\S*[\d@]\S*", rough) == protected


def test_roughening_keeps_line_breaks():
    text = "Hi Sam,\n\nPO 10301: 60 ship 2/15, rest 3/8.\n\nTom"

    assert roughen(text, seed=1, rate=0.5).count("\n") == text.count("\n")


# --- Writers: OpenAI or Google, never Claude ------------------------------------------------


class FakePost:
    def __init__(self, response: dict):
        self.response = response
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url: str, headers: dict, body: dict) -> dict:
        self.calls.append((url, headers, body))
        return self.response


def test_the_openai_writer_sends_the_prompt_and_returns_the_text():
    post = FakePost({"choices": [{"message": {"content": "Subject: hi\n\nbody"}}]})
    writer = OpenAIWriter(model="model-x", api_key="sk-test", post=post)

    assert writer.write("PROMPT") == "Subject: hi\n\nbody"
    url, headers, body = post.calls[0]
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-test"
    assert body["model"] == "model-x"
    assert body["messages"][-1] == {"role": "user", "content": "PROMPT"}


def test_the_google_writer_sends_the_prompt_and_returns_the_text():
    post = FakePost({"candidates": [{"content": {"parts": [{"text": "Subject: hi\n\nbody"}]}}]})
    writer = GoogleWriter(model="model-y", api_key="g-test", post=post)

    assert writer.write("PROMPT") == "Subject: hi\n\nbody"
    url, headers, body = post.calls[0]
    assert url.endswith("/models/model-y:generateContent")
    assert headers["x-goog-api-key"] == "g-test"
    assert body["contents"][0]["parts"][0]["text"] == "PROMPT"


@pytest.mark.parametrize(
    ("env", "kind"),
    [
        (
            {"EMAIL_WRITER_PROVIDER": "openai", "EMAIL_WRITER_MODEL": "m", "OPENAI_API_KEY": "k"},
            OpenAIWriter,
        ),
        (
            {"EMAIL_WRITER_PROVIDER": "google", "EMAIL_WRITER_MODEL": "m", "GOOGLE_API_KEY": "k"},
            GoogleWriter,
        ),
    ],
)
def test_the_writer_is_chosen_by_setting(env, kind):
    assert isinstance(writer_from_env(env), kind)


def test_claude_is_refused_as_the_writer():
    # The whole point: the agent (Claude) must not grade emails written by its own model family.
    env = {
        "EMAIL_WRITER_PROVIDER": "anthropic",
        "EMAIL_WRITER_MODEL": "m",
        "ANTHROPIC_API_KEY": "k",
    }
    with pytest.raises(ValueError, match="different model family"):
        writer_from_env(env)


@pytest.mark.parametrize("missing", ["EMAIL_WRITER_MODEL", "OPENAI_API_KEY"])
def test_a_missing_setting_is_reported_by_name(missing):
    env = {"EMAIL_WRITER_PROVIDER": "openai", "EMAIL_WRITER_MODEL": "m", "OPENAI_API_KEY": "k"}
    del env[missing]
    with pytest.raises(ValueError, match=missing):
        writer_from_env(env)


# --- End to end, with a fake writer ----------------------------------------------------------


class FakeWriter:
    provider, model = "fake", "fake-1"

    def write(self, prompt: str) -> str:
        po = re.search(r"PO (\d+)", prompt)
        return (
            "Subject: Update on your order\n\n"
            f"Hello, regarding PO {po.group(1) if po else 'n/a'}, the shipment information "
            "follows below. Please let us know whether anything else is required.\n\nRegards"
        )


def _run(tmp_path: Path, **kwargs):
    situations = _situations(tmp_path, 3)
    out = tmp_path / "drafts"
    generate(situations, FakeWriter(), out, seed=11, **kwargs)
    return situations, out


def test_each_situation_becomes_an_email_from_its_sender(tmp_path):
    _, out = _run(tmp_path)

    files = sorted(p.name for p in out.glob("*.eml"))
    assert files == ["S01.eml", "S02.eml", "S03.eml"]
    msg = email.message_from_bytes((out / "S01.eml").read_bytes(), policy=policy.default)
    assert msg["From"] == "Marco Bianchi <marco.bianchi@arrowpoint.example>"
    assert msg["Subject"] == "Update on your order"
    assert msg["Message-ID"] == "<S01.owner-set@arrowpoint.example>"
    assert "10270" in msg.get_body().get_content()


def test_every_email_records_its_provenance(tmp_path):
    _, out = _run(tmp_path)

    manifest = json.loads((out / "manifest.json").read_text())
    entry = manifest["emails"]["S02"]
    assert manifest["prompt_version"] == PROMPT_VERSION
    assert (manifest["provider"], manifest["model"], manifest["seed"]) == ("fake", "fake-1", 11)
    assert entry["style"]["format"] in FORMATS
    assert entry["status"] == "draft"  # becomes "accepted" or "rejected" at the owner's review


def test_a_card_with_an_attachment_gets_its_name_but_no_contents(tmp_path):
    situations = load_situations(
        _write(tmp_path, CARD + 'attachment = "drawing-4410-B-revD.pdf"\n')
    )
    out = tmp_path / "drafts"
    generate(situations, FakeWriter(), out, seed=11)

    msg = email.message_from_bytes((out / "S01.eml").read_bytes(), policy=policy.default)
    [part] = list(msg.iter_attachments())
    assert part.get_filename() == "drawing-4410-B-revD.pdf"
    assert part.get_content_type() == "application/pdf"


def test_generation_never_overwrites_an_existing_draft(tmp_path):
    situations, out = _run(tmp_path)
    (out / "S01.eml").write_text("owner's edited version")

    with pytest.raises(FileExistsError, match="S01"):
        generate(situations, FakeWriter(), out, seed=11)
    assert (out / "S01.eml").read_text() == "owner's edited version"


def test_the_saved_email_is_roughened_but_keeps_its_facts(tmp_path):
    situations = _situations(tmp_path, 1)
    out = tmp_path / "drafts"
    raw_body = FakeWriter().write(
        build_prompt(situations[0], assign_styles(situations, seed=11)["S01"])
    )
    raw_body = raw_body.split("\n\n", 1)[1]

    generate(situations, FakeWriter(), out, seed=11, rough_rate=0.5)

    msg = email.message_from_bytes((out / "S01.eml").read_bytes(), policy=policy.default)
    saved = msg.get_body().get_content()
    assert saved.strip() != raw_body.strip()
    assert "PO 10270" in saved
