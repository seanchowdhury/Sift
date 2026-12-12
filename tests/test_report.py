from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime

import httpx
import pytest
import respx
from conftest import make_record

from sift.__main__ import main
from sift.github import GitHub, GitHubError
from sift.report import ARTIFACT_PREFIX, aggregate, fetch_records, in_window, render_report
from sift.usage import RoleUsage

API = "https://api.github.test"
REPO = "acme/widgets"
NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
SINCE = datetime(2026, 1, 3, 12, 0, tzinfo=UTC)


def usage(finder=0.10, verifier=0.02, model="vm"):
    return {"finder": RoleUsage("fm", 2, 1000, 200, finder), "verifier": RoleUsage(model, 4, 800, 40, verifier)}


def week_of_runs():
    return [
        make_record(
            pr_number=7,
            finished_at="2026-01-05T10:00:00+00:00",
            posted_inline=2,
            incomplete=("1 file(s)",),
            usage=usage(),
            total_usd=0.12,
            approval_action="would_not_approve",
        ),
        make_record(
            pr_number=7,
            finished_at="2026-01-06T10:00:00+00:00",
            posted_inline=1,
            usage=usage(0.05, 0.01),
            total_usd=0.06,
            approval_action="approve",
        ),
        make_record(
            pr_number=8,
            outcome="skipped",
            skip_reason="draft PR",
            usage={},
            total_usd=0.0,
            posted_inline=0,
            approval_action="none",
            finished_at="2026-01-07T10:00:00+00:00",
        ),
        make_record(
            pr_number=9,
            outcome="error",
            skip_reason="OSError",
            usage={},
            total_usd=0.0,
            posted_inline=0,
            approval_action="none",
        ),
        make_record(
            pr_number=8,
            finished_at="2026-01-08T10:00:00+00:00",
            posted_inline=0,
            usage=usage(0.2, 0.0, "vm2"),
            total_usd=0.2,
            approval_action="would_approve",
        ),
    ]


def test_aggregation_adds_up_runs_findings_incomplete_reviews_and_cost():
    report = aggregate(week_of_runs())
    assert (report.runs, report.prs_reviewed, report.skipped, report.errors) == (5, 2, 1, 1)
    assert (report.posted_inline, report.incomplete) == (3, 1)
    assert report.total_usd == pytest.approx(0.38)


def test_cost_and_tokens_are_grouped_by_role_and_model():
    rows = {(r.role, r.model): r for r in aggregate(week_of_runs()).roles}
    assert set(rows) == {("finder", "fm"), ("verifier", "vm"), ("verifier", "vm2")}
    finder = rows[("finder", "fm")]
    assert (finder.calls, finder.prompt_tokens, finder.completion_tokens) == (6, 3000, 600)
    assert finder.usd == pytest.approx(0.35)
    assert rows[("verifier", "vm")].usd == pytest.approx(0.03)


def test_approval_actions_are_counted_over_reviewed_runs_only():
    assert aggregate(week_of_runs()).approvals == {"approve": 1, "would_approve": 1, "would_not_approve": 1}


def test_each_pr_gets_one_row_with_its_latest_reviewed_approval_action():
    rows = {r.pr_number: r for r in aggregate(week_of_runs()).pull_requests}
    assert (rows[7].runs, rows[7].posted_inline, rows[7].last_approval_action) == (2, 3, "approve")
    assert rows[7].usd == pytest.approx(0.18)
    assert (rows[8].runs, rows[8].last_approval_action) == (2, "would_approve")
    assert (rows[9].runs, rows[9].last_approval_action) == (1, "none")


def test_the_rendered_report_shows_totals_roles_approvals_and_pull_requests():
    text = render_report(aggregate(week_of_runs()), repository=REPO, days=7)
    assert "## Sift usage for acme/widgets, last 7 days" in text
    assert "| Runs | 5 |" in text and "| PRs reviewed | 2 |" in text and "| Total cost | $0.3800 |" in text
    assert "| finder | fm | api | 6 | 3,000 | 600 | $0.3500 |" in text
    assert "| would_approve | 1 |" in text
    assert "| #7 | 2 | 3 | $0.1800 | approve |" in text
    assert "API-equivalent" not in text


def test_the_report_shows_notional_subscription_spend_apart_from_real_spend():
    records = [make_record(total_usd=0.1, subscription_usd=0.25), make_record(total_usd=0.1)]
    text = render_report(aggregate(records), repository=REPO, days=7)
    assert "| Total cost | $0.2000 |" in text
    assert "| Subscription cost, not billed | $0.2500 |" in text
    assert "Subscription cost" not in render_report(aggregate([make_record()]), repository=REPO, days=7)


def test_bad_records_are_named_in_the_report_and_an_empty_week_says_so():
    text = render_report(aggregate([]), repository=REPO, days=7, unreadable=2, unsupported=1)
    assert "2 unreadable record(s) and 1 record(s) from another schema version" in text
    assert "No Sift runs in this period." in text and "| Runs |" not in text


def archive(**files: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipped:
        for name, text in files.items():
            zipped.writestr(name, text)
    return buffer.getvalue()


def entry(artifact_id: int, name: str | None = None, created="2026-01-08T09:00:00Z", expired=False):
    return {
        "id": artifact_id,
        "name": name or f"{ARTIFACT_PREFIX}{artifact_id}-100-1",
        "expired": expired,
        "created_at": created,
    }


@pytest.fixture
def github():
    with respx.mock(base_url=API, assert_all_called=False) as mock:
        yield GitHub("tok", REPO, api_url=API), mock


def serve_artifacts(mock, entries):
    route = mock.get(f"/repos/{REPO}/actions/artifacts")
    pages = [entries[i : i + 100] for i in range(0, max(len(entries), 1), 100)]
    route.side_effect = [httpx.Response(200, json={"total_count": len(entries), "artifacts": page}) for page in pages]
    return route


def serve_zip(mock, artifact_id, content: bytes):
    mock.get(f"/repos/{REPO}/actions/artifacts/{artifact_id}/zip").respond(content=content)


def test_only_live_sift_artifacts_inside_the_window_are_chosen():
    chosen, unreadable = in_window(
        [
            entry(1),
            entry(2, created="2026-01-02T00:00:00Z"),
            entry(3, expired=True),
            entry(4, name="coverage-report"),
            entry(5, created="not a date"),
            entry(6, created="2026-01-03T12:00:00Z"),
        ],
        SINCE,
    )
    assert [a["id"] for a in chosen] == [1, 6] and unreadable == 1


def test_fetch_lists_every_page_downloads_each_zip_and_parses_the_records(github):
    client, mock = github
    entries = [entry(n) for n in range(1, 131)]
    route = serve_artifacts(mock, entries)
    for n in range(1, 131):
        serve_zip(mock, n, archive(**{"sift-run.json": make_record(pr_number=n).to_json()}))

    fetched = fetch_records(client, SINCE)

    assert [r.pr_number for r in fetched.records] == list(range(1, 131))
    assert (fetched.unreadable, fetched.unsupported) == (0, 0)
    assert [c.request.url.params["page"] for c in route.calls] == ["1", "2"]
    assert route.calls[0].request.url.params["per_page"] == "100"


def test_fetch_counts_bad_records_without_failing(github):
    client, mock = github
    serve_artifacts(mock, [entry(n) for n in range(1, 8)] + [entry(8, expired=True), entry(9, name="other")])
    good = make_record().to_json()
    future = json.dumps({**json.loads(good), "schema_version": 2})
    serve_zip(mock, 1, archive(**{"sift-run.json": good}))
    serve_zip(mock, 2, archive(**{"sift-run.json": future}))
    serve_zip(mock, 3, archive(**{"sift-run.json": "{not json"}))
    serve_zip(mock, 4, b"this is not a zip")
    serve_zip(mock, 5, archive(**{"notes.txt": "no record here"}))
    serve_zip(mock, 6, archive(**{"sift-run.json": json.dumps({**json.loads(good), "pr_number": "x"})}))
    mock.get(f"/repos/{REPO}/actions/artifacts/7/zip").respond(410, json={"message": "gone"})

    fetched = fetch_records(client, SINCE)

    assert len(fetched.records) == 1 and fetched.unsupported == 1 and fetched.unreadable == 5
    assert not any(c.request.url.path.endswith(("/8/zip", "/9/zip")) for c in mock.calls)


def test_a_failing_download_that_is_not_a_missing_artifact_stops_the_report(github):
    client, mock = github
    serve_artifacts(mock, [entry(1)])
    mock.get(f"/repos/{REPO}/actions/artifacts/1/zip").respond(403, json={"message": "Resource not accessible"})
    with pytest.raises(GitHubError, match="403"):
        fetch_records(client, SINCE)


def test_the_zip_redirect_is_followed_without_sending_the_token_to_the_storage_host(github):
    client, mock = github
    storage = "https://storage.test"
    mock.get(f"/repos/{REPO}/actions/artifacts/1/zip").respond(302, headers={"Location": f"{storage}/blob/1?sig=abc"})
    blob = mock.get(f"{storage}/blob/1").respond(content=b"PK-bytes")
    assert client.artifact_zip(1) == b"PK-bytes"
    assert "Authorization" not in blob.calls[0].request.headers


def test_the_report_command_prints_markdown_or_writes_it_to_a_file(github, monkeypatch, tmp_path, capsys):
    _, mock = github
    monkeypatch.setenv("GITHUB_API_URL", API)
    recent = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    serve_artifacts(mock, [entry(1, created=recent)])
    serve_zip(mock, 1, archive(**{"sift-run.json": make_record(pr_number=42).to_json()}))
    env = {"GITHUB_TOKEN": "tok"}

    assert main(["report", "--repo", REPO, "--days", "7"], env=env) == 0
    out = capsys.readouterr().out
    assert "## Sift usage for acme/widgets, last 7 days" in out and "| #42 |" in out

    serve_artifacts(mock, [entry(1, created=recent)])
    target = tmp_path / "report.md"
    assert main(["report", "--repo", REPO, "--output", str(target)], env=env) == 0
    assert "| #42 |" in target.read_text() and str(target) in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["report"],
        ["report", "--repo", "nope"],
        ["report", "--repo", REPO, "--days", "0"],
        ["report", "--repo", REPO, "--days", "x"],
    ],
)
def test_the_report_command_rejects_bad_arguments(argv, capsys):
    with pytest.raises(SystemExit) as stop:
        main(argv, env={"GITHUB_TOKEN": "tok"})
    assert stop.value.code == 2


def test_the_report_command_needs_a_token(capsys):
    assert main(["report", "--repo", REPO], env={}, token_lookup=lambda: None) == 2
    assert "GITHUB_TOKEN is not set and `gh auth token` gave no token" in capsys.readouterr().err
