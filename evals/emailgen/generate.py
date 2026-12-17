"""Write one .eml draft per situation card, plus a manifest of where each one came from."""

import json
import mimetypes
import time
import zlib
from collections.abc import Callable
from dataclasses import asdict
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from pathlib import Path

from evals.emailgen.cards import Situation
from evals.emailgen.prompt import BUYER, PROMPT_VERSION, build_prompt
from evals.emailgen.roughen import roughen
from evals.emailgen.style import assign_styles
from evals.emailgen.writer import Writer

# Share of eligible words that get one small mistake. 8% read as careless; real mail is lighter.
ROUGH_RATE = 0.03


def generate(
    situations: list[Situation],
    writer: Writer,
    out_dir: Path,
    *,
    seed: int,
    rough_rate: float = ROUGH_RATE,
    style_pool: list[Situation] | None = None,
    log: Callable[[str], None] = lambda _: None,
) -> dict:
    """Drafts go to out_dir for the owner's review. Existing drafts are never overwritten,
    because the owner may have edited them: delete a draft on purpose to regenerate it.

    Style cards are assigned across `style_pool` (all the cards), so regenerating one email
    gives it the same style it had in the full run.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    if clash := [s.id for s in situations if (out_dir / f"{s.id}.eml").exists()]:
        raise FileExistsError(f"drafts already exist for {', '.join(clash)}; delete to regenerate")

    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"emails": {}}
    run = {
        "prompt_version": PROMPT_VERSION,
        "provider": writer.provider,
        "model": writer.model,
        "seed": seed,
        "rough_rate": rough_rate,
    }
    styles = assign_styles(style_pool or situations, seed=seed)

    for n, s in enumerate(situations, start=1):
        started = time.monotonic()
        raw = writer.write(build_prompt(s, styles[s.id]))
        # The model's text as returned, so roughening can be re-tuned without a new call.
        (out_dir / "raw").mkdir(exist_ok=True)
        (out_dir / "raw" / f"{s.id}.txt").write_text(raw)
        subject, body = _split(raw)
        body = roughen(body, seed=seed ^ zlib.crc32(s.id.encode()), rate=rough_rate)
        (out_dir / f"{s.id}.eml").write_bytes(_email(s, subject, body).as_bytes())
        manifest["emails"][s.id] = {
            **run,
            # What the provider says actually answered; it can differ from the model requested.
            "served_model": getattr(writer, "served_model", None),
            "story_message": s.story_message,
            "style": asdict(styles[s.id]),
            "status": "draft",  # the owner sets "accepted" or "rejected"
        }
        manifest.update(run)
        # After every email, so a run that fails midway leaves no draft without its provenance.
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        log(f"[{n}/{len(situations)}] {s.id} written in {time.monotonic() - started:.0f}s")
    return manifest


def _split(raw: str) -> tuple[str, str]:
    first, _, rest = raw.strip().partition("\n")
    if first.lower().startswith("subject:"):
        return first.split(":", 1)[1].strip(), rest.strip() + "\n"
    return "", raw.strip() + "\n"


def _email(s: Situation, subject: str, body: str) -> EmailMessage:
    domain = s.sender_email.rsplit("@", 1)[1]
    msg = EmailMessage()
    msg["Message-ID"] = f"<{s.id}.owner-set@{domain}>"
    msg["Date"] = format_datetime(s.sent)
    msg["From"] = formataddr((s.sender_name, s.sender_email))
    msg["To"] = BUYER
    msg["Subject"] = subject
    msg.set_content(body)
    if s.attachment:
        mime = mimetypes.guess_type(s.attachment)[0] or "application/octet-stream"
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(
            b"Placeholder for the eval set: not a real file.",
            maintype=maintype,
            subtype=subtype,
            filename=s.attachment,
        )
    return msg
