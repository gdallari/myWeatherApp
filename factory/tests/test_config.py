import pytest

from factory.config import Config


def test_default_config_is_valid():
    cfg = Config.load()
    assert cfg.stage("review", "low").model
    assert (
        cfg.worst_case_issue("low") < cfg.worst_case_issue("medium") < cfg.worst_case_issue("high")
    )


def test_worst_case_formula():
    cfg = Config.load()
    lim, o = cfg.limits, cfg.overshoot
    r = "low"
    fix = cfg.stage("fix", r).budget_usd + o
    expected = (
        cfg.stage("implement", r).budget_usd
        + o
        + fix * lim["max_fix_attempts"]
        + (cfg.stage("review", r).budget_usd + o) * (lim["max_review_rounds"] + 1)
        + fix * lim["max_review_rounds"] * (1 + lim["max_fix_attempts"])
        + cfg.stage("validate", r).budget_usd
        + o
    )
    assert cfg.worst_case_after_intake(r) == pytest.approx(expected)


def test_daily_budget_must_cover_one_issue(tmp_path):
    src = (
        Config.load().path.read_text().replace("daily_budget_usd = 50.0", "daily_budget_usd = 1.0")
    )
    p = tmp_path / "f.toml"
    p.write_text(src)
    with pytest.raises(ValueError):
        Config.load(p)
