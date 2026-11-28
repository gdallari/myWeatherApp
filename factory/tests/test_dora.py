"""Delivery metrics: the arithmetic, and how GitHub's records are read."""

from datetime import UTC, datetime, timedelta

from factory import dora
from factory.dora import Deployment, Incident

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def ago(days: float = 0, hours: float = 0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def test_frequency_counts_only_successful_deployments_in_the_period():
    deployments = [
        Deployment("a", ago(days=1), "success"),
        Deployment("b", ago(days=8), "success"),
        Deployment("c", ago(days=9), "failure"),
        Deployment("d", ago(days=40), "success"),  # before the period
    ]
    result = dora.compute(deployments, [], days=14, now=NOW)
    assert result.deployments == 2
    assert result.failed_deployments == 1
    assert result.per_week == 1.0


def test_lead_time_is_the_median_from_commit_to_deployment():
    deployments = [
        Deployment("a", ago(days=2), "success", (ago(days=2, hours=2), ago(days=2, hours=10))),
        Deployment("b", ago(days=1), "success", (ago(days=1, hours=30),)),
    ]
    assert dora.compute(deployments, [], days=30, now=NOW).lead_time_hours == 10.0


def test_change_failure_rate_counts_failed_deployments_and_incidents():
    deployments = [Deployment(str(i), ago(days=i + 1), "success") for i in range(3)]
    deployments.append(Deployment("x", ago(days=5), "error"))
    incidents = [Incident(ago(days=2), None)]
    result = dora.compute(deployments, incidents, days=30, now=NOW)
    assert result.change_failure_rate == 0.5  # (1 failed + 1 incident) / 4 attempts
    assert result.incidents == 1


def test_change_failure_rate_never_exceeds_one():
    deployments = [Deployment("a", ago(days=1), "success")]
    incidents = [Incident(ago(days=1), None), Incident(ago(hours=5), None)]
    assert dora.compute(deployments, incidents, days=30, now=NOW).change_failure_rate == 1.0


def test_time_to_restore_is_the_median_of_the_incidents_closed_in_the_period():
    incidents = [
        Incident(ago(days=3), ago(days=3) + timedelta(hours=2)),
        Incident(ago(days=2), ago(days=2) + timedelta(hours=6)),
        Incident(ago(days=1), None),  # still open: not counted
    ]
    assert dora.compute([], incidents, days=30, now=NOW).restore_hours == 4.0


def test_no_data_gives_no_number_instead_of_zero():
    result = dora.compute([], [], days=30, now=NOW)
    assert result.lead_time_hours is None
    assert result.change_failure_rate is None
    assert result.restore_hours is None
    text = dora.report(result)
    assert "n/d" in text and "Nessun deploy in produzione" in text


def test_report_shows_days_for_long_times():
    deployments = [Deployment("a", ago(days=1), "success", (ago(days=6),))]
    text = dora.report(dora.compute(deployments, [], days=30, now=NOW))
    assert "5.0 giorni" in text and "0.23 a settimana" in text


def fake_api(deployments, statuses, compares):
    def call(path: str):
        if "/compare/" in path:
            return compares[path.rsplit("/", 1)[1]]
        if path.endswith("/statuses?per_page=1"):
            return statuses[int(path.split("/deployments/")[1].split("/")[0])]
        assert "environment=production" in path
        return deployments

    return call


def test_deployments_are_read_with_their_last_status_and_new_commits():
    api = fake_api(
        deployments=[  # GitHub returns the newest first
            {"id": 3, "sha": "ccc", "created_at": "2026-11-03T10:00:00Z"},
            {"id": 2, "sha": "bbb", "created_at": "2026-11-02T10:00:00Z"},
            {"id": 1, "sha": "aaa", "created_at": "2026-11-01T10:00:00Z"},
        ],
        statuses={
            1: [{"state": "success", "created_at": "2026-11-01T10:05:00Z"}],
            2: [{"state": "failure", "created_at": "2026-11-02T10:05:00Z"}],
            3: [{"state": "success", "created_at": "2026-11-03T10:05:00Z"}],
        },
        compares={
            "aaa...ccc": {
                "commits": [
                    {"commit": {"committer": {"date": "2026-11-02T08:00:00Z"}}},
                    {"commit": {"committer": {"date": "2026-11-03T09:05:00Z"}}},
                ]
            }
        },
    )
    first, second, third = dora.fetch_deployments(api)
    assert (first.sha, first.state, first.commit_times) == ("aaa", "success", ())
    assert (second.sha, second.state, second.commit_times) == ("bbb", "failure", ())
    # The failed deployment shipped nothing: the next one is compared with the last success.
    assert third.at == datetime(2026, 11, 3, 10, 5, tzinfo=UTC)
    assert [(third.at - t).total_seconds() / 60 for t in third.commit_times] == [1565.0, 60.0]


def test_a_rollback_and_a_deployment_without_status_ship_no_new_commit():
    api = fake_api(
        deployments=[
            {"id": 1, "sha": "bbb", "created_at": "2026-11-01T10:00:00Z"},
            {"id": 2, "sha": "aaa", "created_at": "2026-11-02T10:00:00Z"},
            {"id": 3, "sha": "aaa", "created_at": "2026-11-03T10:00:00Z"},
            {"id": 4, "sha": "ddd", "created_at": "2026-11-04T10:00:00Z"},
        ],
        statuses={
            1: [{"state": "success", "created_at": "2026-11-01T10:05:00Z"}],
            2: [{"state": "success", "created_at": "2026-11-02T10:05:00Z"}],
            3: [{"state": "success", "created_at": "2026-11-03T10:05:00Z"}],
            4: [],
        },
        compares={"bbb...aaa": {"commits": []}},
    )
    deployments = dora.fetch_deployments(api)
    assert [d.commit_times for d in deployments] == [(), (), (), ()]
    assert deployments[3].state == "unknown"
    assert deployments[3].at == datetime(2026, 11, 4, 10, 0, tzinfo=UTC)
