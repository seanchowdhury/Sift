from pathlib import Path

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
    for section in ("roles", "review", "scope", "approval", "budget", "check"):
        assert set(documented[section]) == set(vars(getattr(defaults, section))) - {"guidance"}, section
    assert config.DEFAULT_REUSE == documented["approval"]["reuse"]


def test_example_workflow_reads_approvals_from_the_variable_and_skips_forks():
    text = (ROOT / "examples" / "workflow.yml").read_text()
    workflow = yaml.safe_load(text)
    step = workflow["jobs"]["sift"]["steps"][0]
    assert step["with"]["approvals"] == "${{ vars.SIFT_APPROVALS }}"
    assert "head.repo.full_name == github.repository" in workflow["jobs"]["sift"]["if"]
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write", "checks": "write"}


def test_action_declares_the_documented_inputs_and_installs_from_its_own_path():
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    assert set(action["inputs"]) == {"anthropic-api-key", "gemini-api-key", "app-id", "app-private-key",
                                     "github-token", "approvals", "python-version"}
    assert action["inputs"]["github-token"]["default"] == "${{ github.token }}"
    assert action["inputs"]["approvals"]["default"] == ""
    steps = action["runs"]["steps"]
    assert action["runs"]["using"] == "composite"
    minting = [s for s in steps if s.get("uses") == "actions/create-github-app-token@v1"]
    assert len(minting) == 1 and minting[0]["if"] == "inputs.app-id != ''"
    assert any('pip install "${{ github.action_path }}"' in s.get("run", "") for s in steps)
    final = steps[-1]
    assert final["run"] == "sift"
    assert set(final["env"]) == {"GITHUB_TOKEN", "SIFT_BOT_LOGIN", "SIFT_APPROVALS", "ANTHROPIC_API_KEY",
                                 "GEMINI_API_KEY"}
