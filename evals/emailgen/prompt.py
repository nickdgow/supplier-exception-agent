"""The prompt sent to the writing model. Bump PROMPT_VERSION whenever the wording changes."""

from evals.emailgen.cards import Situation
from evals.emailgen.style import StyleCard

# v2: the email's own date, no invented identifiers or consequences, fictional third parties.
PROMPT_VERSION = "emailgen-v3"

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
The email is sent on {situation.sent:%A} {situation.sent.day} {situation.sent:%B %Y}.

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
- Don't invent PO numbers, part numbers, quantities or prices beyond those in the situation, and
  don't add consequences it doesn't state (a stopped line, a cancelled order, a new deadline).
- Any quoted or forwarded message is dated earlier than this email.
- Any third party you need (a broker, a carrier, a sub-supplier's staff) gets an
  obviously fictional name and a .example email domain. Any phone number uses 555-01xx.
- Write like a busy person, not a model: no headings, no bullet lists, no bold.
- Output format: the first line is "Subject: <subject>", then a blank line, then the body.
"""
