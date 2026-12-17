"""The eval test set is locked (PRD §11): a change can't edit the answer key that judges it."""

import subprocess
from pathlib import Path

import pytest

from evals.lock import LOCK_FILE, check, update


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t.example", "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    commit(tmp_path, "start", {"app/agent.py": "v1\n", "README.md": "x\n"})
    return tmp_path


def lock_case(repo: Path, rel: str, content: str, message: str = "label test case") -> str:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(content)
    update(repo)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t.example", "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def test_no_test_set_yet_passes(repo):
    assert check(repo) == []


def test_answer_keys_matching_the_lock_pass(repo):
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')

    assert check(repo) == []


def test_an_answer_key_edited_without_updating_the_lock_fails(repo):
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')
    (repo / "evals/gold/test/case-01.toml").write_text('type = "not_exception"\n')

    [problem] = check(repo)
    assert "case-01.toml" in problem and "lock" in problem


def test_an_answer_key_missing_from_the_lock_fails(repo):
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')
    (repo / "evals/gold/test/case-02.toml").write_text('type = "delay"\n')

    assert any("case-02.toml" in p for p in check(repo))


def test_a_deleted_answer_key_fails(repo):
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')
    (repo / "evals/gold/test/case-01.toml").unlink()

    assert any("case-01.toml" in p for p in check(repo))


def test_a_commit_changing_agent_code_and_answer_keys_together_fails(repo):
    base = git(repo, "rev-parse", "HEAD")
    (repo / "app/agent.py").write_text("v2\n")
    head = lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n', "tune and relabel")

    [problem] = check(repo, rev_range=f"{base}..{head}")
    assert head[:7] in problem and "app/agent.py" in problem


def test_relabeling_in_its_own_commit_passes(repo):
    base = git(repo, "rev-parse", "HEAD")
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')
    head = commit(repo, "agent change", {"app/agent.py": "v2\n"})

    assert check(repo, rev_range=f"{base}..{head}") == []


def test_dev_split_changes_are_not_locked(repo):
    # Tuning happens on the dev split; only the test split is locked.
    base = git(repo, "rev-parse", "HEAD")
    head = commit(repo, "tune", {"app/agent.py": "v2\n", "evals/gold/dev/case-03.toml": "x\n"})

    assert check(repo, rev_range=f"{base}..{head}") == []


def test_an_unknown_range_start_checks_only_the_last_commit(repo):
    # A new branch's first push has no "before" commit.
    (repo / "app/agent.py").write_text("v2\n")
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n', "tune and relabel")

    assert len(check(repo, rev_range="0000000000000000000000000000000000000000..HEAD")) == 1


def test_update_records_every_answer_key(repo):
    (repo / "evals/gold/test").mkdir(parents=True)
    (repo / "evals/gold/test/a.toml").write_text("1\n")
    (repo / "evals/gold/test/b.toml").write_text("2\n")

    update(repo)

    entries = [
        line for line in (repo / LOCK_FILE).read_text().splitlines() if not line.startswith("#")
    ]
    assert [line.split()[1] for line in entries] == [
        "evals/gold/test/a.toml",
        "evals/gold/test/b.toml",
    ]


def test_a_commit_editing_the_lock_with_agent_code_fails(repo):
    # Rewriting the lock is how a label change gets accepted, so it counts as a test-split change.
    lock_case(repo, "evals/gold/test/case-01.toml", 'type = "delay"\n')
    base = git(repo, "rev-parse", "HEAD")
    (repo / "app/agent.py").write_text("v2\n")
    (repo / LOCK_FILE).write_text((repo / LOCK_FILE).read_text() + "# touched\n")
    head = commit(repo, "tune and touch lock", {})

    [problem] = check(repo, rev_range=f"{base}..{head}")
    assert "test.lock" in problem
