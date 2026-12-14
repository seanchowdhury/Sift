from conftest import make_pr

from sift.config import parse_config
from sift.harness import plan_tasks
from sift.plan import ROOT_AREA, plan, split_areas

DEEP = make_pr(labels=("sift:multi-agent",))


def planned(pr, files, cfg, *args, **kwargs):
    """A plan on a backend that runs the configured agents, as the API backend does."""
    return plan(pr, files, cfg, *args, team=cfg.orchestrate.agents, **kwargs)


def test_a_pr_without_the_label_plans_exactly_todays_tasks():
    cfg = parse_config("review:\n  level: deep", guidance="Rule A")
    result = planned(make_pr(labels=("bug",)), ["src/a.py"], cfg, "ctx", hidden=("gen.py",))
    assert result.mode == "single" and "no `sift:multi-agent` label" in result.reason
    (assignment,) = result.assignments
    assert assignment.agent.harness == "pr-agent"
    assert list(assignment.tasks) == plan_tasks(cfg, ("gen.py",))


def test_the_label_triggers_it_regardless_of_case():
    cfg = parse_config(None)
    assert planned(make_pr(labels=("Sift:Multi-Agent",)), ["a.py"], cfg).mode == "orchestrated"
    assert planned(make_pr(additions=9000), ["a.py"], cfg).mode == "single"
    custom = parse_config("orchestrate:\n  label: review:deep")
    assert planned(DEEP, ["a.py"], custom).mode == "single"
    assert planned(make_pr(labels=("review:deep",)), ["a.py"], custom).mode == "orchestrated"


def test_each_agent_gets_its_concerns_and_pr_agent_without_concerns_keeps_the_lens_tasks():
    cfg = parse_config(None)
    result = planned(DEEP, ["src/a.py", "src/b.py"], cfg, "CONTEXT")
    pr_agent, claude = result.assignments
    assert [t.name for t in pr_agent.tasks] == ["logic+api_contract@src", "security+concurrency@src"]
    assert [t.name for t in claude.tasks] == ["logic+security+api_contract@src"]
    assert all(t.context == "CONTEXT" for a in result.assignments for t in a.tasks)
    assert "label" in result.reason and "3 task(s)" in result.reason


def test_a_directory_over_the_limit_is_cut_and_the_rest_of_the_pr_is_hidden_from_each_task():
    cfg = parse_config("orchestrate:\n  max_files_per_task: 2\n  agents: [{harness: claude-code}]")
    files = ["a/1.py", "a/2.py", "a/3.py", "b/1.py", "top.py"]
    (assignment,) = planned(DEEP, files, cfg, hidden=("gen.py",)).assignments
    assert [t.area for t in assignment.tasks] == ["(root)", "a (1/2)", "a (2/2)", "b"]
    first = assignment.tasks[1]
    assert first.hidden == ("a/3.py", "b/1.py", "gen.py", "top.py")
    assert assignment.tasks[3].hidden == ("a/1.py", "a/2.py", "a/3.py", "gen.py", "top.py")


def test_small_directories_are_packed_into_one_area():
    assert split_areas(["x/1", "y/1", "z/1", "w.py"], 25) == [("(root)+x+y+z", ("w.py", "x/1", "y/1", "z/1"))]
    assert split_areas(["x/1", "y/1", "z/1"], 2) == [("x+y", ("x/1", "y/1")), ("z", ("z/1",))]
    assert ROOT_AREA == "(root)"


def test_review_guidance_reaches_an_agent_with_concerns():
    cfg = parse_config(None, guidance="Always use rule A")
    claude = planned(DEEP, ["a.py"], cfg).assignments[1]
    assert "Always use rule A" in claude.tasks[0].guidance


def test_review_type_multi_agent_orchestrates_a_pr_without_the_label():
    cfg = parse_config("review:\n  type: multi-agent")
    result = planned(make_pr(), ["a.py"], cfg)
    assert result.mode == "orchestrated" and "`review.type` is multi-agent" in result.reason


def test_a_backend_with_no_team_keeps_the_single_review_and_says_why():
    result = plan(DEEP, ["a.py"], parse_config(None))
    assert result.mode == "single" and "cannot orchestrate" in result.reason


def test_focus_narrows_each_agent_and_drops_one_left_with_nothing_to_review():
    cfg = parse_config(
        "review:\n  focus: [security, tests]\n"
        "orchestrate:\n  agents:\n"
        "    - {harness: pr-agent}\n"
        "    - {harness: claude-code, concerns: [logic, security]}\n"
        "    - {harness: codex, model: openai/gpt-x, concerns: [concurrency]}"
    )
    pr_agent, claude = planned(DEEP, ["a.py"], cfg).assignments
    assert [t.name for t in pr_agent.tasks] == ["security@(root)", "tests@(root)"]
    assert [t.name for t in claude.tasks] == ["security@(root)"]


def test_no_agent_left_after_focus_falls_back_to_the_single_review():
    cfg = parse_config("review:\n  focus: [tests]\norchestrate:\n  agents: [{harness: claude-code, concerns: [logic]}]")
    result = planned(DEEP, ["a.py"], cfg)
    assert result.mode == "single" and "no agent reviews any concern" in result.reason
