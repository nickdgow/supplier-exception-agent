"""The prompt sent to the writing model. Bump PROMPT_VERSION whenever the wording changes."""

from evals.emailgen.cards import Situation
from evals.emailgen.style import StyleCard

PROMPT_VERSION = "emailgen-v1"

BUYER = "Sam Carter <sam.carter@northbeam.example>"

SYSTEM = (
    "You write realistic business emails for a software test set. Every company, person and "
    "domain is fictional. Write only the email, exactly as it would arrive: no commentary."
)

_FORMATS = {
    "one_liner": "One or two lines. No greeting; at most a first name to sign off.",
    "short": "A short email of three to six sentences.",
    "detailed": "A longer email of two to four paragraphs with background.",
    "reply_with_history": (
        "A reply at the top of an existing thread, with the earlier messages quoted below it "
        "('On ... wrote:' then lines starting with '>'), consistent with the situation."
    ),
    "forwarded": (
        "A forward: a brief note from the sender on top, then a '---------- Forwarded message "
        "---------' block containing the original message from the third party."
    ),
    "system_notice": (
        "A notice sent to all customers, with template-like wording, not written to this buyer."
    ),
}


def build_prompt(situation: Situation, style: StyleCard) -> str:
    """Everything the writer needs, and nothing that reveals the expected answer.

    Left out on purpose: what the buyer did (it is close to the expected action) and any
    category or label for the email.
    """
    quirks = "\n".join(f"- {q}" for q in style.quirks) or "- none"
    return f"""Write one email from {situation.sender_name}, {situation.sender_role} at \
{situation.sender_company} ({situation.sender_email}), to {BUYER}, a buyer at Northbeam Robotics.

What the email is about:
{situation.situation}

What the sender gets wrong or leaves out (write it that way; don't fix it):
{situation.omits_or_gets_wrong}

How it is written:
- Format: {_FORMATS[style.format]}
- Writer: {style.fluency}
- Tone: {style.tone}
- Habits:
{quirks}

Rules:
- Keep every number, part number, PO number, quantity, amount and date from the situation
  exactly. A habit may change how a date is written, never which date.
- Don't add facts that change the situation. Any phone number uses 555-01xx.
- Write like a busy person, not a model: no headings, no bullet lists, no bold.
- Output format: the first line is "Subject: <subject>", then a blank line, then the body.
"""
