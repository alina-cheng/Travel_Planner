"""Tests for /build (build.py) and the harness's new tools and hooks.

Run: harness/.venv-harness/bin/python -m pytest harness/tests -q
They use a temporary git repository and fake agents: no model calls.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import build  # noqa: E402

APPROVE = '{"verdict": "APPROVE", "summary": "Looks right.", "issues": []}'
CHANGES = '{"verdict": "REQUEST_CHANGES", "summary": "Missing X.", "issues": [{"severity": "major", "file": "a.py", "problem": "no X", "fix": "add X"}]}'


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "T")
    (root / ".gitignore").write_text("build/state.json\nbuild/logs/\nbuild/COMMIT_MSG.txt\n")
    (root / "README.md").write_text("hi\n")
    (root / "build").mkdir()
    for name in ("M1", "M2", "M5"):
        (root / "build" / f"{name}.md").write_text(f"spec for {name}\n")
    milestones = [
        {"id": "M1", "title": "Core", "lane": "core", "builder": "haiku", "spec": "build/M1.md", "paths": ["backend/"], "tests": [{"cmd": "true", "cwd": "."}]},
        {"id": "M2", "title": "Tools", "lane": "backend", "builder": "haiku", "spec": "build/M2.md", "paths": ["backend/"], "depends_on": ["M1"], "tests": [{"cmd": "true", "cwd": "."}]},
        {"id": "M5", "title": "Frontend", "lane": "frontend", "builder": "sonnet", "spec": "build/M5.md", "paths": ["frontend/"], "depends_on": ["M1"], "tests": [{"cmd": "true", "cwd": "."}]},
    ]
    (root / "build" / "milestones.json").write_text(json.dumps({"milestones": milestones}))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


SETTINGS = {
    "milestones": "build/milestones.json",
    "state": "build/state.json",
    "models": {"haiku": "H", "sonnet": "S"},
    "reviewer_model": "R",
    "switch_to_sonnet_after_failed_rounds": 2,
    "max_rounds": 4,
    "max_model_calls_per_milestone": 300,
}


class Fake:
    """Fake builder/reviewer/tests. The builder writes a file in its first path."""

    def __init__(self, root: Path, verdicts=None, test_codes=None, builder_report="done", delay=0.0):
        self.root = root
        self.verdicts = list(verdicts or [])
        self.test_codes = list(test_codes or [])
        self.builder_report = builder_report
        self.delay = delay
        self.calls: list[tuple] = []
        self.spans: dict[str, list[float]] = {}
        self.messages: list[str] = []

    async def run_agent(self, role, model, task, paths, log_name):
        self.calls.append((role, model, log_name, task))
        start = time.monotonic()
        await asyncio.sleep(self.delay)
        if role == "builder":
            folder = self.root / paths[0]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{log_name}.txt").write_text(f"work from {log_name}\n")
            self.spans.setdefault(log_name.split("-")[0], [start, time.monotonic()])
            return self.builder_report, 0, 3
        verdict = self.verdicts.pop(0) if self.verdicts else APPROVE
        return f"I checked.\n{verdict}", 0, 2

    async def run_test(self, cmd, cwd):
        return (self.test_codes.pop(0) if self.test_codes else 0), "ok"

    def deps(self, **settings):
        return build.Deps(
            root=self.root, settings={**SETTINGS, **settings}, run_agent=self.run_agent,
            run_test=self.run_test, say=self.messages.append,
        )


def run(coro):
    return asyncio.run(coro)


def state(root):
    return json.loads((root / "build" / "state.json").read_text())["milestones"]


# ------------------------------------------------------------------ parsing


def test_parse_verdict_takes_the_last_valid_json():
    text = 'thinking {"verdict": "REQUEST_CHANGES", "summary": "a"} more\n```json\n' + APPROVE + "\n```"
    assert build.parse_verdict(text)["verdict"] == "APPROVE"
    assert build.parse_verdict("no json") is None
    assert build.parse_verdict('{"verdict": "MAYBE"}') is None


def test_escalation_line():
    assert build.escalation("did stuff\nESCALATE: need the leaflet package") == "need the leaflet package"
    assert build.escalation("all good") is None


def test_drop_lockfiles():
    diff = "diff --git a/x.py b/x.py\n+1\ndiff --git a/frontend/package-lock.json b/frontend/package-lock.json\n+lots\n"
    out = build.drop_lockfiles(diff)
    assert "x.py" in out and "+lots" not in out and "package-lock.json" in out


# --------------------------------------------------------------- the loop


def test_approved_milestone_is_staged_and_waits_for_the_user(repo):
    fake = Fake(repo)
    (repo / "stray.txt").write_text("outside")
    run(build.command("", fake.deps()))
    st = state(repo)
    assert st["M1"]["status"] == "awaiting_commit"
    assert st["M2"]["status"] == "pending" and st["M5"]["status"] == "pending"  # M1 is not committed yet
    staged = git(repo, "diff", "--cached", "--name-only").split()
    assert "backend/M1-r1-builder.txt" in staged and "build/approvals/M1.json" not in staged  # the review record stays local
    assert "stray.txt" not in staged  # outside the milestone's paths
    message = (repo / "build" / "COMMIT_MSG.txt").read_text()
    assert message.startswith("M1: Core") and "Looks right." in message and "backend/M1-r1-builder.txt" in message
    assert "Reviewed-by" not in message and "Built by" not in message  # kept locally in build/approvals/M1.json
    approval = json.loads((repo / "build" / "approvals" / "M1.json").read_text())
    assert approval["builder_model"] == "H" and approval["reviewer_model"] == "R" and approval["verdict"]["verdict"] == "APPROVE"
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "1"  # nothing was committed
    reviewer_task = [c for c in fake.calls if c[0] == "reviewer"][0][3]
    assert "stray.txt" in reviewer_task and "spec for M1" in reviewer_task


def test_after_the_commit_two_lanes_run_in_parallel_and_share_a_message(repo):
    fake = Fake(repo, delay=0.3)
    run(build.command("", fake.deps()))
    git(repo, "commit", "-q", "-F", "build/COMMIT_MSG.txt")  # the user's commit, in this temp repo
    run(build.command("", fake.deps()))
    st = state(repo)
    assert st["M1"]["status"] == "done"
    assert st["M2"]["status"] == "awaiting_commit" and st["M5"]["status"] == "awaiting_commit"
    m2, m5 = fake.spans["M2"], fake.spans["M5"]
    assert m2[0] < m5[1] and m5[0] < m2[1], "lanes did not overlap"
    message = (repo / "build" / "COMMIT_MSG.txt").read_text()
    assert message.splitlines()[0] == "M2: Tools; M5: Frontend"
    assert "## M2: Tools" in message and "## M5: Frontend" in message
    assert "frontend/M5-r1-builder.txt" in message.split("## M5")[1]
    assert [c[1] for c in fake.calls if c[0] == "builder" and c[2].startswith("M5")] == ["S"]


def test_changes_requested_twice_switches_haiku_to_sonnet(repo):
    fake = Fake(repo, verdicts=[CHANGES, CHANGES, APPROVE])
    run(build.command("only M1", fake.deps()))
    builders = [c for c in fake.calls if c[0] == "builder"]
    assert [c[1] for c in builders] == ["H", "H", "S"]
    assert "no X" in builders[1][3] and "This is a retry" in builders[1][3]
    st = state(repo)["M1"]
    assert st["status"] == "awaiting_commit" and st["round"] == 3
    assert json.loads((repo / "build" / "approvals" / "M1.json").read_text())["builder_model"] == "S"


def test_red_tests_skip_the_review_and_count_as_a_failed_round(repo):
    fake = Fake(repo, test_codes=[1, 0])
    run(build.command("only M1", fake.deps()))
    roles = [(c[0], c[2]) for c in fake.calls]
    assert roles == [("builder", "M1-r1-builder"), ("builder", "M1-r2-builder"), ("reviewer", "M1-r2-review1")]
    assert state(repo)["M1"]["status"] == "awaiting_commit"


def test_four_failed_rounds_stop_and_ask_the_user(repo):
    fake = Fake(repo, verdicts=[CHANGES] * 4)
    run(build.command("only M1", fake.deps()))
    st = state(repo)["M1"]
    assert st["status"] == "needs_user" and "4 rounds" in st["reason"]
    assert [c[1] for c in fake.calls if c[0] == "builder"] == ["H", "H", "S", "S"]
    assert git(repo, "diff", "--cached", "--name-only").strip() == ""  # nothing staged


def test_builder_escalation_stops_without_review(repo):
    fake = Fake(repo, builder_report="I need a decision.\nESCALATE: add the leaflet package?")
    run(build.command("only M1", fake.deps()))
    st = state(repo)["M1"]
    assert st["status"] == "needs_user" and "leaflet" in st["reason"]
    assert not [c for c in fake.calls if c[0] == "reviewer"]


def test_reviewer_escalation_and_unreadable_verdicts(repo):
    fake = Fake(repo, verdicts=['{"verdict": "ESCALATE", "summary": "spec contradicts tests", "issues": []}'])
    run(build.command("only M1", fake.deps()))
    assert "spec contradicts tests" in state(repo)["M1"]["reason"]
    build.Builder(fake.deps()).reset("M1")
    fake2 = Fake(repo, verdicts=["no verdict", "still none"])
    run(build.command("only M1", fake2.deps()))
    assert "no readable verdict" in state(repo)["M1"]["reason"]


def test_edited_after_review_is_flagged_on_commit(repo):
    fake = Fake(repo)
    run(build.command("only M1", fake.deps()))
    (repo / "backend" / "M1-r1-builder.txt").write_text("changed by hand\n")
    git(repo, "add", "-A", "backend")
    git(repo, "commit", "-q", "-F", "build/COMMIT_MSG.txt")
    run(build.command("status", fake.deps()))
    assert state(repo)["M1"]["status"] == "done"
    assert any("differs from what the reviewer approved" in m for m in fake.messages)


def test_only_refuses_when_dependencies_are_not_done(repo):
    fake = Fake(repo)
    run(build.command("only M2", fake.deps()))
    assert not fake.calls and any("needs M1" in m for m in fake.messages)


def test_model_call_budget_escalates(repo):
    fake = Fake(repo)
    run(build.command("only M1", fake.deps(max_model_calls_per_milestone=2)))
    assert "model calls" in state(repo)["M1"]["reason"]


def test_resume_continues_from_the_saved_round(repo):
    fake = Fake(repo, verdicts=[CHANGES])
    deps = fake.deps(max_rounds=1)
    run(build.command("only M1", deps))
    assert state(repo)["M1"]["status"] == "needs_user"
    entry = json.loads((repo / "build" / "state.json").read_text())
    entry["milestones"]["M1"]["status"] = "in_progress"  # e.g. the harness was stopped mid-milestone
    (repo / "build" / "state.json").write_text(json.dumps(entry))
    fake2 = Fake(repo)
    run(build.command("only M1", fake2.deps()))
    assert [c[2] for c in fake2.calls if c[0] == "builder"] == ["M1-r2-builder"]


# ------------------------------------------------------- harness tools/hooks


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import harness as module

    monkeypatch.setattr(module, "PROJECT", tmp_path.resolve())
    monkeypatch.setitem(module.AGENT, "role", "builder")
    monkeypatch.delenv("HARNESS_ALLOWED_PATHS", raising=False)
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "a.py").write_text("x = 1\ny = 2\n")
    return module


def test_edit_file(harness):
    assert harness.edit_file("backend/a.py", "y = 2", "y = 3").startswith("Edited")
    assert Path("backend/a.py").read_text() == "x = 1\ny = 3\n"
    assert "not found" in harness.edit_file("backend/a.py", "zzz", "q")
    Path("backend/b.py").write_text("a\na\n")
    assert "2 times" in harness.edit_file("backend/b.py", "a", "b")


def test_list_and_search(harness):
    Path("node_modules").mkdir()
    Path("node_modules/skip.js").write_text("x = 1")
    listed = harness.list_files(".")
    assert "backend/a.py" in listed and "node_modules" not in listed
    assert "backend/a.py:1: x = 1" in harness.search_code(r"x = \d", ".")


def test_command_allowlist(harness):
    def refuse(cmd, role="builder"):
        return harness.command_refusal(cmd.split(), role)

    assert refuse("python -m pytest -q") is None
    assert refuse("npm run build") is None
    assert refuse("npx vitest run") is None
    assert refuse("git diff") is None
    for bad in ["git commit -m x", "git push", "git reset --hard", "git checkout main", "curl http://x", "rm -rf /", "npx cowsay"]:
        assert refuse(bad), bad
    assert refuse("pip install fastapi") is None
    assert "not in pip_allow" in refuse("pip install requests-evil")
    assert refuse("npm install leaflet react-leaflet") is None
    assert "not in npm_allow" in refuse("npm install left-pad")
    assert refuse("python -m pytest", role="reviewer") is None
    assert refuse("npm run build", role="reviewer") is None
    assert refuse("pip install fastapi", role="reviewer")
    assert refuse("git add -A", role="reviewer")
    assert refuse("git commit -m x", role=None)  # not even the chat commits
    assert "no shell" in harness.run_command("ls && rm x", ".")


def test_pip_requirements_file_is_checked(harness):
    Path("requirements.txt").write_text("fastapi>=0.110\nuvicorn[standard]\n# comment\n")
    assert harness.command_refusal(["pip", "install", "-r", "requirements.txt"], "builder") is None
    Path("requirements.txt").write_text("fastapi\nsomething-unknown==1.0\n")
    assert "something-unknown" in harness.command_refusal(["pip", "install", "-r", "requirements.txt"], "builder")


def test_hooks_protect_paths_and_enforce_milestone_paths(harness, monkeypatch):
    monkeypatch.setitem(harness.SETTINGS, "build", {**harness.SETTINGS.get("build", {}), "protected": ["tests/acceptance/**", "harness/**", ".env"]})
    assert "protected" in harness.pre_tool_use("write_file", {"path": "tests/acceptance/test_m1.py", "content": ""})
    assert "protected" in harness.pre_tool_use("edit_file", {"path": "harness/harness.py", "old": "a", "new": "b"})
    assert harness.pre_tool_use("write_file", {"path": "backend/new.py", "content": ""}) is None
    monkeypatch.setenv("HARNESS_ALLOWED_PATHS", json.dumps(["frontend/"]))
    assert "outside this milestone" in harness.pre_tool_use("write_file", {"path": "backend/new.py", "content": ""})
    assert harness.pre_tool_use("write_file", {"path": "frontend/src/App.tsx", "content": ""}) is None
    assert "outside" in harness.pre_tool_use("run_command", {"command": "git rm backend/a.py", "cwd": "."})
    monkeypatch.setitem(harness.AGENT, "role", None)  # the chat itself is not limited
    assert harness.pre_tool_use("write_file", {"path": "backend/new.py", "content": ""}) is None


def test_reviewer_cannot_write(harness):
    assert {"write_file", "edit_file", "execute"} <= harness.ROLES["reviewer"]["deny"]


def test_command_env_hides_keys(harness, monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "secret")
    monkeypatch.setenv("TAVILY_API_KEY", "secret2")
    env = harness.command_env()
    assert "LITELLM_API_KEY" not in env and "TAVILY_API_KEY" not in env
    assert env["PATH"].startswith(str(harness.PROJECT / ".venv" / "bin"))


def test_minor_only_issues_do_not_cost_a_round(repo):
    minor = '{"verdict": "REQUEST_CHANGES", "summary": "Nits.", "issues": [{"severity": "minor", "file": "a.py", "problem": "rename x"}]}'
    fake = Fake(repo, verdicts=[minor])
    run(build.command("only M1", fake.deps()))
    assert state(repo)["M1"]["status"] == "awaiting_commit" and state(repo)["M1"]["round"] == 1
    assert "a.py: rename x" in (repo / "build" / "COMMIT_MSG.txt").read_text()


def test_builder_disputes_reach_the_next_reviewer(repo):
    fake = Fake(repo, verdicts=[CHANGES, APPROVE])
    first = fake.builder_report
    reports = iter([first, "Checked.\nDISPUTE: no X -- X is defined in a.py line 3"])
    original = fake.run_agent

    async def run_agent(role, model, task, paths, log_name):
        report, code, calls = await original(role, model, task, paths, log_name)
        return (next(reports) if role == "builder" else report), code, calls

    fake.run_agent = run_agent
    run(build.command("only M1", fake.deps()))
    second_review = [c[3] for c in fake.calls if c[0] == "reviewer"][1]
    assert "X is defined in a.py line 3" in second_review and "previous round" in second_review


def test_a_cut_off_reply_is_retried_not_taken_as_the_answer(harness, monkeypatch):
    replies = iter([
        {"role": "assistant", "content": "", "_finish_reason": "length"},
        {"role": "assistant", "content": "finished", "_finish_reason": "stop"},
    ])
    monkeypatch.setattr(harness, "call_model", lambda context, tools, model=None: next(replies))
    monkeypatch.setitem(harness.AGENT, "task", None)
    context = [{"role": "system", "content": "s"}, {"role": "user", "content": "build it"}]
    assert asyncio.run(harness.answer(context, [], {}, set())) == "finished"
    assert any("cut off" in (m.get("content") or "") for m in context if m["role"] == "user")
    assert all("_finish_reason" not in m for m in context)


def test_env_example_is_readable_but_env_is_not(harness):
    Path(".env.example").write_text("KEY=\n")
    Path(".env").write_text("KEY=secret\n")
    assert harness.read_file(".env.example") == "KEY=\n"
    with pytest.raises(ValueError):
        harness.read_file(".env")


def test_invalid_tool_arguments_are_cleaned_from_the_history(harness, monkeypatch):
    replies = iter([
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": '{"path": "." oops'}}], "_finish_reason": "tool_calls"},
        {"role": "assistant", "content": "done", "_finish_reason": "stop"},
    ])
    sent = []

    def fake_call(context, tools, model=None):
        sent.append(json.loads(json.dumps(context)))
        return next(replies)

    monkeypatch.setattr(harness, "call_model", fake_call)
    monkeypatch.setitem(harness.AGENT, "task", None)
    context = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    assert asyncio.run(harness.answer(context, [], {}, set())) == "done"
    call = sent[1][2]["tool_calls"][0]
    assert call["function"]["arguments"] == "{}" and "_raw_arguments" not in call
    assert "not a JSON object" in sent[1][3]["content"]
