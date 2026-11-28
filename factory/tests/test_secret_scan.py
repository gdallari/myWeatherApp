"""Credentials are found by shape; test data and placeholders are not.

Every credential below is fake and assembled at run time: no file of the repository holds one.
"""

import subprocess
from pathlib import Path

import pytest

from factory import ci_guards, rules, secret_scan

AWS = "AKIA" + "QWERTYUIOPASDFGH"
GITHUB = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
ANTHROPIC = "sk-ant-" + "api03-a1B2c3D4e5F6g7H8i9J0kLmN"
RANDOM = "f3Kq9ZpL0xVb7TnW2sYd"
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f'key = "{AWS}"', "AWS access key"),
        (f"GH_TOKEN={GITHUB}", "GitHub token"),
        (f"export ANTHROPIC_API_KEY={ANTHROPIC}", "Anthropic API key"),
        (PEM, "private key"),
        ("-----BEGIN " + "PRIVATE KEY-----", "private key"),
        (f'DB_PASSWORD = "{RANDOM}"', "value assigned to a secret name"),
        (f'  "apiKey": "{RANDOM}",', "value assigned to a secret name"),
        (f"DATABASE_URL=postgres://app:{RANDOM}@db:5432/app", "password inside a URL"),
    ],
)
def test_credentials_are_found(line, kind):
    assert secret_scan.kinds(line) == [kind]


@pytest.mark.parametrize(
    "line",
    [
        'password = "correct-horse-battery-staple"',
        'token = "test-token-for-the-unit-tests"',
        'API_KEY = "changeme-1234567890abcdef"',
        'api_key = os.environ["API_KEY"]',
        "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}",
        'password: "${DB_PASSWORD}"',
        "postgres://app:password@localhost:5432/app",
        "https://user@example.com/path",
        '"integrity": "sha512-Zm9vYmFyMTIzNDU2Nzg5MGFiY2RlZmdoaWprbG1ub3A="',
        "The token of the session is checked on every request.",
    ],
)
def test_test_data_and_placeholders_are_not_credentials(line):
    assert secret_scan.kinds(line) == []


def test_hits_name_file_and_kind_never_the_value():
    lines = [("backend/app/x.py", f'key = "{AWS}"'), ("docs/a.md", "nothing here")]
    found = secret_scan.hits(lines)
    assert found == ["backend/app/x.py: AWS access key"]
    assert AWS not in "".join(found)


def test_excluded_paths_are_skipped():
    lines = [("backend/tests/fixtures/keys.py", f'key = "{AWS}"'), ("backend/x.py", PEM)]
    assert secret_scan.hits(lines, ["backend/tests/fixtures/"]) == ["backend/x.py: private key"]
    assert secret_scan.hits(lines, ["backend"]) == []


def test_diff_problems_reports_added_credentials_only():
    diff = (
        "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n"
        f'-OLD = "{GITHUB}"\n+NEW = "{AWS}"\n'
    )
    problem = rules.diff_problems(diff, [])
    assert problem is not None and "app.py: AWS access key" in problem
    assert "GitHub" not in problem and AWS not in problem
    assert rules.diff_problems(diff, [], ["app.py"]) is None


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@t")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / ".gitignore").write_text(".env\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_tree_scan_reads_tracked_and_new_files_but_not_ignored_ones(repo):
    assert secret_scan.tree_hits(repo) == []
    (repo / ".env").write_text(f"KEY={AWS}\n")
    (repo / "new.py").write_text(f'\n\nKEY = "{AWS}"\n')
    (repo / "image.bin").write_bytes(b"\xff\xfe" + AWS.encode())
    assert secret_scan.tree_hits(repo) == ["new.py:3: AWS access key"]
    assert secret_scan.tree_hits(repo, ["new.py"]) == []


def test_ci_finds_a_credential_that_a_later_commit_removed(repo, monkeypatch):
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "app.py").write_text(f'x = 1\nKEY = "{AWS}"\n')
    git(repo, "commit", "-q", "-am", "add key")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "commit", "-q", "-am", "remove key")
    monkeypatch.chdir(repo)
    assert ci_guards.secret_hits("main", []) == ["app.py: AWS access key"]
    assert ci_guards.secret_hits("main", ["app.py"]) == []


def test_ci_guard_fails_a_human_branch_with_a_credential(repo, monkeypatch, capsys):
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "app.py").write_text(f'KEY = "{AWS}"\n')
    git(repo, "commit", "-q", "-am", "add key")
    monkeypatch.chdir(repo)
    monkeypatch.setattr("sys.argv", ["ci_guards", "main", "feature"])
    assert ci_guards.main() == 1
    out = capsys.readouterr().out
    assert "app.py: AWS access key" in out and AWS not in out
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "clean")
    monkeypatch.setattr("sys.argv", ["ci_guards", "main", "clean"])
    assert ci_guards.main() == 0


def test_the_repository_itself_holds_no_credentials():
    root = Path(__file__).resolve().parents[2]
    assert secret_scan.tree_hits(root) == []
