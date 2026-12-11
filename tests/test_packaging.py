import importlib


def test_pr_agent_github_provider_is_installed():
    importlib.import_module("github")
