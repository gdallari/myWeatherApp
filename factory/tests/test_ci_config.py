"""The CI workflow and the branch protection must describe the same checks."""

import json
import re
from pathlib import Path

from factory.config import Config

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = {p.name: p.read_text() for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))}
WORKFLOW = WORKFLOWS["ci.yml"]
PROTECT = (ROOT / "scripts" / "protect-main.sh").read_text()


def job(workflow: str, name: str) -> str:
    """Text of one job of a workflow."""
    jobs = WORKFLOWS[workflow].split("\njobs:\n", 1)[1]
    return re.split(r"^  [\w-]+:\s*$", jobs.split(f"\n  {name}:\n", 1)[1], flags=re.MULTILINE)[0]


def ci_jobs() -> list[str]:
    jobs = WORKFLOW.split("\njobs:\n", 1)[1]
    return re.findall(r"^  ([\w-]+):\s*$", jobs, re.MULTILINE)


def test_every_ci_job_is_a_required_check():
    contexts = json.loads(re.search(r'"contexts":\s*(\[[^\]]*\])', PROTECT).group(1))
    assert sorted(contexts) == sorted(ci_jobs())


def test_makefile_factory_and_ci_run_the_same_gates():
    """`make gates`, the dispatcher and the CI must check the same things."""
    makefile = (ROOT / "Makefile").read_text()
    targets = re.search(r"^GATES = (.+)$", makefile, re.MULTILINE).group(1).split()
    assert Config.load().gates_commands == [f"make {t}" for t in targets]
    ci_commands = re.findall(r"run: (make gates-[\w-]+)", WORKFLOW)
    # Only in CI and in `make gates-all`: the factory's own tests, the dependency audit and the
    # search for credentials in every file (an issue is checked on its diff by the dispatcher).
    ci_only = ["make gates-factory", "make gates-security", "make gates-secrets"]
    assert sorted(ci_commands) == sorted([f"make {t}" for t in targets] + ci_only)
    all_targets = re.search(r"^gates-all: (.+)$", makefile, re.MULTILINE).group(1).split()
    assert sorted(f"make {t}" for t in all_targets) == sorted(["make gates"] + ci_only)


def test_backend_and_frontend_share_one_coverage_threshold():
    """The Makefile reads coverage_min for pytest; vitest.config.ts must carry the same number."""
    minimum = Config.load().raw["quality"]["coverage_min"]
    vitest = (ROOT / "frontend" / "vitest.config.ts").read_text()
    assert int(re.search(r"thresholds:\s*\{\s*lines:\s*(\d+)", vitest).group(1)) == minimum
    makefile = (ROOT / "Makefile").read_text()
    assert "--cov-fail-under=$(COVERAGE_MIN)" in makefile


def test_app_code_is_scanned_for_security_issues():
    """The bandit rules of ruff run on the app in the backend gate (every issue, no network)."""
    makefile = (ROOT / "Makefile").read_text()
    backend = makefile.split("\ngates-backend:", 1)[1].split("\n\n", 1)[0]
    assert "ruff check app --select S" in backend


def test_credentials_are_searched_on_every_event_and_in_every_pull_request():
    guards = job("ci.yml", "guards")
    scan = guards.index("- run: make gates-secrets")
    assert "if:" not in guards[:scan]
    assert "fetch-depth: 0" in guards[:scan]
    assert "python3 -m factory.ci_guards" in guards[scan:]
    makefile = (ROOT / "Makefile").read_text()
    assert "python3 -m factory.secret_scan" in makefile.split("\ngates-secrets:", 1)[1][:60]


def test_required_jobs_always_report_a_status():
    """A job-level `if:` skips the whole job: a required check would then block or be bypassed
    depending on the event. Conditions go on the steps."""
    assert not re.search(r"^    if:", WORKFLOW, re.MULTILINE)


def test_every_action_is_pinned_to_a_commit():
    """A tag like @v4 can be moved to different code; a 40-character commit id cannot."""
    for name, text in WORKFLOWS.items():
        uses = re.findall(r"uses:\s*(\S+)", text)
        assert uses, name
        for ref in uses:
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), f"{name}: {ref}"


def test_no_github_context_inside_run_commands():
    """${{ ... }} in a `run:` line is pasted into the shell before it runs (script injection).
    Multi-line `run: |` blocks are not allowed at all: their lines would escape this check."""
    for name, text in WORKFLOWS.items():
        for line in text.splitlines():
            if line.strip().startswith(("run:", "- run:")):
                assert "${{" not in line, f"{name}: {line}"
                assert not line.rstrip().endswith(("|", ">")), f"{name}: {line}"


def test_every_script_named_by_a_workflow_or_by_the_makefile_exists():
    texts = [*WORKFLOWS.values(), (ROOT / "Makefile").read_text()]
    scripts = {s for text in texts for s in re.findall(r"scripts/[\w-]+\.(?:sh|py)", text)}
    assert {"scripts/deploy.sh", "scripts/publish-image.sh", "scripts/release.sh"} <= scripts
    for script in scripts:
        assert (ROOT / script).is_file(), script


def test_the_image_is_checked_on_every_pull_request():
    """CI builds the image and starts it; only deliver.yml, after the merge, pushes it."""
    assert "run: make build smoke" in job("ci.yml", "build")
    assert "packages: write" not in WORKFLOW
    assert WORKFLOWS["deliver.yml"].count("branches: [main]") == 1
    assert "pull_request" not in WORKFLOWS["deliver.yml"]


def test_production_runs_the_image_built_for_staging():
    """One build per commit: a release renames that image, it never builds another one."""
    assert "docker buildx build --push" in (ROOT / "scripts" / "publish-image.sh").read_text()
    promote = (ROOT / "scripts" / "promote-image.sh").read_text()
    assert "imagetools create" in promote
    builds = re.compile(r"docker (buildx )?build\s")
    assert not any(builds.search(ln) for ln in promote.splitlines() if not ln.startswith("#"))
    for name in ("release.yml", "deliver.yml"):
        assert not builds.search(WORKFLOWS[name])


def test_the_image_signature_is_made_by_deliver_and_checked_before_a_release():
    """Off until a person sets SIGN_IMAGE=true; then a release accepts only an image signed by
    deliver.yml on main."""
    publish = (ROOT / "scripts" / "publish-image.sh").read_text()
    promote = (ROOT / "scripts" / "promote-image.sh").read_text()
    assert publish.index("docker buildx build --push") < publish.index("cosign sign --yes")
    assert promote.index("cosign verify") < promote.index("imagetools create")
    assert ".github/workflows/deliver.yml@refs/heads/main" in promote
    for script in (publish, promote):
        assert 'if [ "${SIGN_IMAGE:-}" = "true" ]; then' in script
    # The first job of each workflow: from "jobs:" to the job that needs it.
    image = WORKFLOWS["deliver.yml"].split("\njobs:\n", 1)[1].split("\n  staging:\n", 1)[0]
    promote_job = WORKFLOWS["release.yml"].split("\njobs:\n", 1)[1].split("\n  production:\n", 1)[0]
    assert "id-token: write" in image and "id-token" not in promote_job
    for text in (image, promote_job):
        install = text.index("uses: sigstore/cosign-installer@")
        assert "if: vars.SIGN_IMAGE == 'true'" in text[:install]
        assert "SIGN_IMAGE: ${{ vars.SIGN_IMAGE }}" in text[install:]


def test_separation_of_duties_is_a_choice_of_the_person_who_protects_main():
    assert '"enforce_admins": $admins' in PROTECT
    assert '"required_approving_review_count": $approvals' in PROTECT
    assert 'approvals="${REQUIRED_APPROVALS:-0}"' in PROTECT
    assert 'admins="${ENFORCE_ADMINS:-false}"' in PROTECT
    makefile = (ROOT / "Makefile").read_text()
    assert "bash scripts/protect-main.sh" in makefile.split("\nprotect-main:", 1)[1][:200]


def test_release_notes_carry_what_the_factory_built_and_never_stop_a_release():
    release = (ROOT / "scripts" / "release.sh").read_text()
    notes = release.index("python3 -m factory release-notes")
    create = release.index("gh release create")
    assert notes < create and '--notes "$factory_notes"' in release[create:]
    assert 'factory_notes=""' in release[notes:create]


def test_every_deploy_goes_through_its_environment_and_is_verified():
    """The approval of production is the protection rule of the GitHub environment."""
    for workflow, name in (("deliver.yml", "staging"), ("release.yml", "production")):
        text = job(workflow, name)
        assert f"name: {name}" in text, name
        assert "if: vars.DEPLOY_ENABLED == 'true'" in text, name
        deploy = text.index(f'run: bash scripts/deploy.sh {name} "$IMAGE"')
        assert text.index("run: bash scripts/verify-deploy.sh") > deploy, name


def test_the_image_runs_without_root_and_reports_its_health():
    dockerfile = (ROOT / "Dockerfile").read_text()
    runtime = dockerfile.rsplit("\nFROM ", 1)[1]
    assert re.search(r"^USER (?!0\b|root\b)\S+", runtime, re.MULTILINE)
    assert "HEALTHCHECK" in runtime and "/api/health" in runtime
    assert "uv sync --locked --no-dev" in dockerfile
    assert re.search(r"pip install --no-cache-dir uv==\d+\.\d+\.\d+", dockerfile)


def test_the_app_has_a_database_in_the_image_in_development_and_in_the_local_deploy():
    """An app with data must work wherever it is started, not only in the tests."""
    runtime = (ROOT / "Dockerfile").read_text().rsplit("\nFROM ", 1)[1]
    assert "APP_DB_PATH=/data/app.db" in runtime
    # The folder is created for the user the app runs as, before the image switches to it.
    assert runtime.index("chown 10001:10001 /data") < runtime.index("USER 10001")
    assert "-v app-local-data:/data" in (ROOT / "scripts" / "deploy.sh").read_text()
    assert "os.environ['APP_DB_PATH']" in (ROOT / "scripts" / "smoke.sh").read_text()
    makefile = (ROOT / "Makefile").read_text()
    dev = makefile.split("\ndev-backend:", 1)[1].split("\n\n", 1)[0]
    assert 'APP_DB_PATH="$${APP_DB_PATH:-$(DEV_DB)}"' in dev
    assert "data/" in (ROOT / ".gitignore").read_text().splitlines()
    # No stray escape left in the list of targets.
    assert "\\n" not in makefile.split(".PHONY:", 1)[1].split("\n\n", 1)[0]
