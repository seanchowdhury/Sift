from pathlib import Path

import pytest
import yaml

from sift.config import parse_config

ROOT = Path(__file__).resolve().parent.parent


def test_example_config_is_valid_and_spells_out_exactly_the_defaults():
    text = (ROOT / "examples" / ".sift.yml").read_text()
    assert parse_config(text) == parse_config(None)


def test_example_config_documents_every_option():
    from sift import config

    documented = yaml.safe_load((ROOT / "examples" / ".sift.yml").read_text())
    defaults = parse_config(None)
    for section in ("roles", "review", "scope", "approval", "budget", "check", "orchestrate", "context", "risk"):
        assert set(documented[section]) == set(vars(getattr(defaults, section))) - {"guidance"}, section
    assert config.DEFAULT_REUSE == documented["approval"]["reuse"]


def test_example_workflow_reads_approvals_from_the_variable_and_skips_forks():
    text = (ROOT / "examples" / "workflow.yml").read_text()
    workflow = yaml.safe_load(text)
    step = workflow["jobs"]["sift"]["steps"][0]
    assert step["with"]["approvals"] == "${{ vars.SIFT_APPROVALS }}"
    assert "head.repo.full_name == github.repository" in workflow["jobs"]["sift"]["if"]
    assert workflow["permissions"] == {"contents": "write", "pull-requests": "write", "checks": "write"}


def _uses(step: dict, action: str) -> bool:
    return step.get("uses", "").partition("@")[0] == action


def test_action_declares_the_documented_inputs_and_installs_from_its_own_path():
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    assert set(action["inputs"]) == {
        "anthropic-api-key",
        "gemini-api-key",
        "openai-api-key",
        "app-id",
        "app-private-key",
        "github-token",
        "approvals",
        "agents",
        "thumbs-up-pr",
        "python-version",
        "record-retention-days",
    }
    assert action["inputs"]["github-token"]["default"] == "${{ github.token }}"
    assert action["inputs"]["approvals"]["default"] == ""
    steps = action["runs"]["steps"]
    assert action["runs"]["using"] == "composite"
    minting = {s["id"]: s for s in steps if _uses(s, "actions/create-github-app-token")}
    assert set(minting) == {"app", "app-look"}
    assert all(step["if"].startswith("inputs.app-id != ''") for step in minting.values())
    assert "permission-contents" not in minting["app"]["with"]
    assert minting["app-look"]["with"]["permission-contents"] == "read"
    assert minting["app-look"]["with"]["permission-pull-requests"] == "read"
    assert set(minting["app-look"]["with"]) == {
        "app-id",
        "private-key",
        "permission-contents",
        "permission-pull-requests",
    }
    assert any('pip install "${{ github.action_path }}"' in s.get("run", "") for s in steps)
    (final,) = [s for s in steps if s.get("run") == "sift"]
    assert set(final["env"]) == {
        "GITHUB_TOKEN",
        "SIFT_BOT_LOGIN",
        "SIFT_APPROVALS",
        "SIFT_THUMBS_UP_PR",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "SIFT_RECORD_PATH",
    }


def test_action_installs_an_agent_cli_only_when_it_is_listed_and_rejects_unknown_names():
    steps = yaml.safe_load((ROOT / "action.yml").read_text())["runs"]["steps"]
    (install,) = [s for s in steps if s.get("name") == "Install the coding agents"]
    assert install["if"] == "inputs.agents != ''" and install["env"] == {"AGENTS": "${{ inputs.agents }}"}
    assert "@anthropic-ai/claude-code" in install["run"] and "@openai/codex" in install["run"]
    assert "exit 1" in install["run"] and "${{" not in install["run"]
    run_index = next(i for i, s in enumerate(steps) if s.get("run") == "sift")
    assert steps.index(install) < run_index


def test_action_uploads_the_run_record_even_after_a_failure_but_only_when_it_exists():
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    steps = action["runs"]["steps"]
    assert action["inputs"]["record-retention-days"]["default"] == "90"
    (run_step,) = [s for s in steps if s.get("run") == "sift"]
    (look,) = [s for s in steps if s.get("id") == "record"]
    (upload,) = [s for s in steps if _uses(s, "actions/upload-artifact")]
    assert steps.index(run_step) < steps.index(look) < steps.index(upload)
    assert look["if"] == "always()"
    assert upload["if"] == "always() && steps.record.outputs.exists == 'true'"
    assert upload["with"]["name"] == (
        "sift-run-${{ github.event.pull_request.number || github.event.issue.number"
        " || inputs.thumbs-up-pr || 'thumbs-up' }}"
        "-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    assert upload["with"]["path"] == run_step["env"]["SIFT_RECORD_PATH"] == "${{ runner.temp }}/sift-run.json"
    assert upload["with"]["retention-days"] == "${{ inputs.record-retention-days }}"


@pytest.mark.parametrize("path", ["examples/report-workflow.yml", ".github/workflows/sift-report.yml"])
def test_report_workflows_run_weekly_or_on_demand_with_read_only_permissions(path):
    workflow = yaml.safe_load((ROOT / path).read_text())
    triggers = workflow.get("on") or workflow[True]
    assert triggers["schedule"] == [{"cron": "0 9 * * 1"}] and "workflow_dispatch" in triggers
    assert workflow["permissions"] == {"actions": "read", "contents": "read"}
    (report,) = [s for s in workflow["jobs"]["report"]["steps"] if "sift report" in s.get("run", "")]
    assert report["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    assert report["run"].endswith('>> "$GITHUB_STEP_SUMMARY"')


def test_benchmark_review_step_gets_a_key_for_every_provider_its_mappings_use():
    mappings = yaml.safe_load((ROOT / "benchmark" / "mappings.yml").read_text())["mappings"]
    models = [m for roles in mappings.values() for m in roles.values() if isinstance(m, str)]
    models += [
        a["model"]
        for roles in mappings.values()
        for a in roles.get("orchestrate", {}).get("agents", [])
        if "model" in a
    ]
    providers = {model.split("/")[0] for model in models}
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "benchmark.yml").read_text())
    (review,) = [s for s in workflow["jobs"]["benchmark"]["steps"] if s.get("name") == "Review"]
    keys = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}
    assert providers <= set(keys)
    for provider in providers:
        assert review["env"][keys[provider]] == f"${{{{ secrets.{keys[provider]} }}}}"


def test_benchmark_installs_the_agent_clis_before_the_review_and_only_those_the_mappings_name():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "benchmark.yml").read_text())
    steps = workflow["jobs"]["benchmark"]["steps"]
    names = [s.get("name") for s in steps]
    (install,) = [s for s in steps if s.get("name") == "Install the coding agent CLIs"]
    assert names.index(install["name"]) < names.index("Review") and "--list-agents" in install["run"]
    assert "@anthropic-ai/claude-code" in install["run"] and "@openai/codex" in install["run"]
    assert install["env"] == {"ARGS": "${{ steps.plan.outputs.args }}"}


def test_example_workflow_passes_a_key_for_each_supported_provider():
    workflow = yaml.safe_load((ROOT / "examples" / "workflow.yml").read_text())
    given = workflow["jobs"]["sift"]["steps"][0]["with"]
    for name, secret in [
        ("anthropic-api-key", "ANTHROPIC_API_KEY"),
        ("gemini-api-key", "GEMINI_API_KEY"),
        ("openai-api-key", "OPENAI_API_KEY"),
    ]:
        assert given[name] == f"${{{{ secrets.{secret} }}}}"


@pytest.mark.parametrize("path", ["examples/workflow.yml", ".github/workflows/sift.yml"])
def test_every_review_job_shares_its_prs_concurrency_group(path):
    """A push, a comment and a thumbs-up review of one PR must queue or cancel each other, never run side by side."""
    jobs = yaml.safe_load((ROOT / path).read_text())["jobs"]
    assert (
        jobs["sift"]["concurrency"]["group"]
        == "sift-${{ github.event.pull_request.number || github.event.issue.number }}"
    )
    assert jobs["thumbs-up-review"]["concurrency"]["group"] == "sift-${{ matrix.pr }}"
    assert jobs["thumbs-up-review"]["concurrency"]["cancel-in-progress"] is False
    assert jobs["sift"]["concurrency"]["cancel-in-progress"] is True
    assert jobs["thumbs-up-look"]["permissions"] == {"contents": "read", "pull-requests": "read"}
    look_steps = [s for s in jobs["thumbs-up-look"]["steps"] if s.get("id") == "look"]
    assert "api-key" not in " ".join(look_steps[0].get("with", {})), "the look uses no model"
    review_with = [s for s in jobs["thumbs-up-review"]["steps"] if "with" in s][0]["with"]
    assert review_with["thumbs-up-pr"] == "${{ matrix.pr }}"
