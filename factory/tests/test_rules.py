from factory import rules

BODY = """### Context

Need a health endpoint.

### Acceptance criteria

AC1: GIVEN the API runs WHEN I call GET /api/health THEN I get 200
- AC2: given x when y then z

### Out of scope

_No response_

### Risk hint

low
"""


def test_acceptance_criteria_parsed():
    acs = rules.acceptance_criteria(BODY)
    assert [a.id for a in acs] == ["AC1", "AC2"]


def test_ready_issue_has_no_problems():
    assert rules.readiness_problems("Add health endpoint", BODY) == []


def test_missing_criteria_is_reported():
    problems = rules.readiness_problems("Add health endpoint", "### Context\n\nx\n")
    assert any("criteri" in p for p in problems)


def test_duplicate_ids_reported():
    body = BODY.replace("AC2", "AC1")
    assert any("duplicati" in p for p in rules.readiness_problems("Add health endpoint", body))


def test_risk_hint():
    assert rules.risk_hint(BODY) == "low"


def test_guards_protected_and_sensitive():
    r = rules.check_diff(
        [".github/workflows/ci.yml", "backend/app/x.py", "frontend/package.json", ".env.local"],
        diff_lines=10,
        protected=[".github/", ".env"],
        sensitive=["frontend/package.json"],
        max_diff_lines=100,
    )
    assert r.protected_hits == [".env.local", ".github/workflows/ci.yml"]
    assert r.sensitive_hits == ["frontend/package.json"]
    assert r.blocked and r.needs_human


def test_guard_prefix_does_not_overmatch():
    r = rules.check_diff(["factory_utils.py", "Makefile.bak"], 1, ["factory/", "Makefile"], [], 100)
    assert not r.blocked


DIFF = """diff --git a/backend/app/x.py b/backend/app/x.py
--- a/backend/app/x.py
+++ b/backend/app/x.py
@@ -1,2 +1,3 @@
 import os
-old = 1  # noqa
+value = compute()  # type: ignore[no-untyped-call]
diff --git a/backend/tests/test_x.py b/backend/tests/test_x.py
new file mode 100644
--- /dev/null
+++ b/backend/tests/test_x.py
@@ -0,0 +1,2 @@
+def test_ac1_health_returns_ok():
+    assert True
diff --git a/frontend/e2e/x.spec.ts b/frontend/e2e/x.spec.ts
--- a/frontend/e2e/x.spec.ts
+++ b/frontend/e2e/x.spec.ts
@@ -1 +1,2 @@
+test("AC12: shows the list", async () => {});
+test.skip("later", async () => {});
diff --git a/docs/notes.md b/docs/notes.md
--- a/docs/notes.md
+++ b/docs/notes.md
@@ -1 +1,2 @@
+Use `# noqa` sparingly; test_ac2_ is mentioned here, not tested.
"""


def _acs(*ids):
    return [rules.AcceptanceCriterion(i, "GIVEN a WHEN b THEN c") for i in ids]


def test_suppressions_only_on_added_code_lines():
    assert rules.suppression_hits(DIFF) == [
        "backend/app/x.py: # type: ignore",
        "frontend/e2e/x.spec.ts: test.skip",
    ]


def test_criteria_need_a_test_that_names_them():
    # AC1 and AC12 are named by added tests; AC2 only in a document; AC12 does not cover AC1x.
    assert rules.criteria_without_test(DIFF, _acs("AC1", "AC2", "AC12")) == ["AC2"]
    only_ac12 = DIFF.replace("test_ac1_health", "test_health")
    assert rules.criteria_without_test(only_ac12, _acs("AC1", "AC12")) == ["AC1"]


def test_diff_problems_is_none_when_clean():
    clean = DIFF.replace("  # type: ignore[no-untyped-call]", "").replace(
        '+test.skip("later", async () => {});\n', ""
    )
    assert rules.diff_problems(clean, _acs("AC1", "AC12")) is None
    assert "AC2" in (rules.diff_problems(clean, _acs("AC2")) or "")


def test_protected_paths_are_the_same_everywhere():
    """factory.toml is the source; the agent permissions, CODEOWNERS and the rules follow it."""
    import json
    from pathlib import Path

    from factory.config import Config

    root = Path(__file__).resolve().parents[2]
    deny = json.loads((root / ".claude" / "settings.json").read_text())["permissions"]["deny"]
    owners = (root / ".github" / "CODEOWNERS").read_text()
    doc = (root / "FACTORY_RULES.md").read_text()
    for path in Config.load(root / "factory" / "factory.toml").protected_paths:
        target = f"./{path}**" if path.endswith("/") else f"./{path}"
        if path == ".env":
            target = "./.env*"
        else:
            assert f"/{path}" in owners, f"{path} missing in CODEOWNERS"
        assert f"Edit({target})" in deny and f"Write({target})" in deny, f"{path} not denied"
        assert f"`{path}" in doc, f"{path} missing in FACTORY_RULES.md"


def test_a_merged_migration_can_be_neither_edited_nor_deleted():
    folder = ["backend/app/migrations/"]
    added = rules.check_diff(
        ["backend/app/migrations/0002_color.sql", "backend/app/notes.py"], 20, [], [], 600, folder
    )
    assert not added.blocked and added.summary() == "ok"
    edited = rules.check_diff(
        ["backend/app/migrations/0001_notes.sql", "backend/app/notes.py"],
        20,
        [],
        [],
        600,
        folder,
        ["backend/app/migrations/0001_notes.sql", "backend/app/notes.py"],
    )
    assert edited.blocked and edited.needs_human
    assert edited.rewritten_hits == ["backend/app/migrations/0001_notes.sql"]
    assert "0001_notes.sql" in edited.summary() and "notes.py" not in edited.summary()


def test_the_template_keeps_its_migrations_append_only():
    from factory.config import Config

    assert Config.load().append_only_paths == ["backend/app/migrations/"]


MISSION = """# MISSION

## Cosa costruiamo
Notes for a team.

## Obiettivi (in ordine di priorità)
1. Write a note in ten seconds
2) Find a note again
3. TODO

## Cosa NON facciamo
1. Payments
"""
READY = "### Context\n\nWhy.\n\n### Acceptance criteria\n\nAC1: GIVEN a WHEN b THEN c\n"


def test_the_goals_are_the_numbered_lines_of_the_mission_that_are_written():
    assert rules.objectives(MISSION) == {
        "1": "Write a note in ten seconds",
        "2": "Find a note again",
    }
    assert rules.objectives("# MISSION\n\n## Obiettivi\n1. TODO\n2. TODO\n") == {}
    assert rules.objectives("# MISSION\n\nno goals here\n") == {}
    assert rules.objectives("## Objectives\n1. Ship\n") == {"1": "Ship"}


def test_an_issue_names_the_goal_it_serves_when_the_mission_lists_goals():
    goals = rules.objectives(MISSION)
    assert rules.objective_of(READY + "\n### Objective\n\nObiettivo 2\n") == "2"
    assert rules.objective_of(READY) == ""
    assert rules.readiness_problems("A good title", READY + "\n### Objective\n\n2\n", goals) == []
    (missing,) = rules.readiness_problems("A good title", READY, goals)
    assert "Objective" in missing and "(1, 2)" in missing
    (unknown,) = rules.readiness_problems("A good title", READY + "\n### Objective\n\n7\n", goals)
    assert "Objective" in unknown


def test_without_goals_in_the_mission_no_issue_is_asked_for_one():
    assert rules.readiness_problems("A good title", READY) == []
    assert rules.readiness_problems("A good title", READY, {}) == []


def test_max_risk():
    assert rules.max_risk(None, "low", "medium") == "medium"
    assert rules.max_risk("high", "low", None) == "high"
    assert rules.max_risk(None, None, None) == "medium"
