"""Lock the eval test set (PRD §11): a change can't edit the answer key that judges it.

Tuning happens on the dev split; the test split's answer keys (evals/gold/test/) are recorded by
hash in evals/gold/test.lock. Two checks, run in CI:

1. Every answer key matches the lock: nothing in the test split was added, edited or deleted
   without the lock being updated, so no one changes a label silently.
2. No commit changes the test split (or its lock) together with agent code (app/). Relabeling is
   allowed, but in its own commit, where it can be reviewed on its own; a commit that tunes the
   agent and edits its own answer key is refused.

    python -m evals.lock check [--range BASE..HEAD]
    python -m evals.lock update     # after relabeling, in a commit that touches nothing else
"""

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

TEST_SPLIT = "evals/gold/test"
LOCK_FILE = "evals/gold/test.lock"
AGENT_CODE = ("app/",)
HEADER = "# sha256  path. Written by `python -m evals.lock update`; never edit by hand.\n"


def _answer_keys(repo: Path) -> dict[str, str]:
    folder = repo / TEST_SPLIT
    if not folder.is_dir():
        return {}
    return {
        path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _locked(repo: Path) -> dict[str, str]:
    lock = repo / LOCK_FILE
    if not lock.exists():
        return {}
    entries = (line.split() for line in lock.read_text().splitlines() if line.strip())
    return {path: digest for digest, path in (e for e in entries if e[0] != "#")}


def update(repo: Path) -> None:
    keys = _answer_keys(repo)
    lock = repo / LOCK_FILE
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(HEADER + "".join(f"{digest}  {path}\n" for path, digest in keys.items()))


def check(repo: Path, *, rev_range: str | None = None) -> list[str]:
    problems = []
    actual, locked = _answer_keys(repo), _locked(repo)
    for path in sorted(set(actual) | set(locked)):
        if actual.get(path) != locked.get(path):
            state = (
                "missing"
                if path not in actual
                else "not in the lock"
                if path not in locked
                else "edited"
            )
            problems.append(
                f"{path}: {state}; answer keys change only with `python -m evals.lock update`"
            )
    if rev_range:
        problems += _mixed_commits(repo, rev_range)
    return problems


def _mixed_commits(repo: Path, rev_range: str) -> list[str]:
    base, _, head = rev_range.partition("..")
    if not _exists(repo, base):  # a new branch's first push has no "before" commit
        rev_range = f"{head}~1..{head}" if _exists(repo, f"{head}~1") else head
    commits = _git(repo, "rev-list", rev_range).split()
    problems = []
    for sha in commits:
        changed = _git(
            repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha
        ).split()
        keys = [p for p in changed if p.startswith(TEST_SPLIT + "/") or p == LOCK_FILE]
        code = [p for p in changed if p.startswith(AGENT_CODE)]
        if keys and code:
            problems.append(
                f"commit {sha[:7]} changes the test split ({', '.join(keys)}) together with agent "
                f"code ({', '.join(code)}); relabel in a separate commit"
            )
    return problems


def _exists(repo: Path, rev: str) -> bool:
    if not rev or set(rev) == {"0"}:
        return False
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
        capture_output=True,
    )
    return result.returncode == 0


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.lock")
    parser.add_argument("command", choices=["check", "update"])
    parser.add_argument("--range", dest="rev_range")
    args = parser.parse_args(argv)
    repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    if args.command == "update":
        update(repo)
        print(f"wrote {LOCK_FILE} ({len(_answer_keys(repo))} answer keys)")
        return 0
    problems = check(repo, rev_range=args.rev_range)
    for problem in problems:
        print(f"eval lock: {problem}")
    verdict = "FAILED" if problems else "ok"
    print(f"eval lock: {verdict} ({len(_answer_keys(repo))} answer keys locked)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
