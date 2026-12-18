"""The ~60 gold-set messages Claude drafts from the story core and a style spec (PRD §11).

`messages.toml` is the source: each message with the objective facts it was written from (the PO
lines and parts it cites, the candidates when it is ambiguous). `intended.toml` holds the drafter's
intended labels, kept apart so the owner labels blind. `build.py` renders the .eml files and checks
every message against the seed. None of it is in the eval until the owner labels and accepts it.
"""
