"""python -m evals.emailgen [--only S01,S02] [--seed N]"""

import argparse
import os
from pathlib import Path

from evals.emailgen.cards import load_situations
from evals.emailgen.generate import generate
from evals.emailgen.writer import writer_from_env

HERE = Path(__file__).resolve().parents[1] / "owner_set"


def _env() -> dict[str, str]:
    """os.environ, plus KEY=VALUE lines from .env for anything not already set."""
    env = dict(os.environ)
    dotenv = Path(".env")
    if dotenv.exists():
        for line in dotenv.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                env.setdefault(key.strip(), value.strip())
    return env


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", help="comma-separated card ids, e.g. S01,S05")
    parser.add_argument("--seed", type=int, default=2027)
    args = parser.parse_args()

    situations = all_cards = load_situations(HERE / "situations.toml")
    if args.only:
        wanted = set(args.only.split(","))
        situations = [s for s in situations if s.id in wanted]
    writer = writer_from_env(_env())
    print(
        f"Writing {len(situations)} drafts with {writer.provider} / {writer.model} ...", flush=True
    )
    generate(
        situations,
        writer,
        HERE / "drafts",
        seed=args.seed,
        style_pool=all_cards,
        log=lambda line: print(line, flush=True),
    )
    print(f"Done: {HERE / 'drafts'}. Review each one, then set its status in manifest.json.")


if __name__ == "__main__":
    main()
