"""Grounded gold-set emails (PRD §11).

situation card (owner-corrected) + style card (seeded) -> prompt -> a different model family
(OpenAI or Google, never Claude) -> roughening (seeded code) -> .eml draft + provenance manifest.
The owner then accepts, fixes or rejects each draft, and labels the accepted ones blind.

Run: python -m evals.emailgen   (settings: EMAIL_WRITER_PROVIDER, EMAIL_WRITER_MODEL, and the
provider's API key, in the environment or .env)
"""
