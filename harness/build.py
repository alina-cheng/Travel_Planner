"""/build: build the project milestone by milestone, each one reviewed before it is staged.

    /build              run every milestone that can run now (lanes in parallel)
    /build status       show each milestone's state
    /build only M3      run one milestone (its dependencies must be done)
    /build reset M3     put a milestone back to pending (keeps the code on disk)

For each milestone:

    builder (fresh context, model from milestones.json; haiku -> sonnet after 2 failed rounds)
        |  implements the spec, runs the tests
    harness runs the milestone's test commands itself
        |  red -> failed round (no review)
    reviewer (different model, fresh context, read-only) sees spec + diff + test output
        |  APPROVE -> stage the milestone's paths, write build/COMMIT_MSG.txt, wait for the user
        |  REQUEST_CHANGES -> failed round, issues go to the next builder round
        |  ESCALATE -> stop and ask the user
    after max_rounds failed rounds -> stop and ask the user

Nothing here ever commits. A milestone waiting for a commit is done once HEAD has moved
and its paths are no longer staged. Milestones run in lanes: within a lane in order, and
lanes at the same time, so one lane can wait for a commit while another keeps working.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

PENDING, RUNNING, AWAITING, DONE, NEEDS_USER = (
    "pending", "in_progress", "awaiting_commit", "done", "needs_user",
)
TEST_TAIL_CHARS = 6000


# ------------------------------------------------------------------ milestones


@dataclass
class Milestone:
    id: str
    title: str
    lane: str
    builder: str  # a key under build.models: "haiku" or "sonnet"
    paths: list[str]
    tests: list[dict]  # {"cmd": "...", "cwd": "."}
    spec: str  # path of the spec file
    depends_on: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)  # the fixed test files, for the prompts


def load_milestones(path: Path) -> list[Milestone]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Milestone(**entry) for entry in data["milestones"]]


# ----------------------------------------------------------------------- state


class State:
    """build/state.json: one entry per milestone. Saved after every step, so a build can resume."""

    def __init__(self, path: Path, milestones: list[Milestone]) -> None:
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        self.entries: dict[str, dict] = data.get("milestones", {})
        for m in milestones:
            self.entries.setdefault(m.id, {"status": PENDING, "round": 0, "issues": []})

    def __getitem__(self, key: str) -> dict:
        return self.entries[key]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"milestones": self.entries}, indent=2), encoding="utf-8")
        tmp.replace(self.path)


# ------------------------------------------------------------------------- git


class Git:
    """The few git commands /build needs. None of them commit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = asyncio.Lock()  # one git command at a time: the index has one lock

    def run(self, *args: str, check: bool = True) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, text=True, check=False
        )
        if check and result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result.stdout

    def head(self) -> str:
        return self.run("rev-parse", "HEAD").strip()

    def existing(self, paths: list[str]) -> list[str]:
        return [p for p in paths if (self.root / p.rstrip("/")).exists() or self.tracked(p)]

    def tracked(self, path: str) -> bool:
        return bool(self.run("ls-files", "--", path, check=False).strip())

    def untracked(self, paths: list[str]) -> list[str]:
        found = self.existing(paths)
        if not found:
            return []
        out = self.run("ls-files", "--others", "--exclude-standard", "--", *found)
        return [line for line in out.splitlines() if line]

    def working_diff(self, paths: list[str]) -> str:
        """Every change under the paths against HEAD, new files included, without touching the index."""
        found = self.existing(paths)
        if not found:
            return ""
        diff = self.run("diff", "HEAD", "--", *found)
        for name in self.untracked(paths):
            result = subprocess.run(
                ["git", "diff", "--no-index", "--", "/dev/null", name],
                cwd=self.root, capture_output=True, text=True, check=False,
            )
            diff += result.stdout
        return diff

    def changed_outside(self, paths: list[str]) -> list[str]:
        out = self.run("status", "--porcelain", "--untracked-files=all")
        names = [line[3:].split(" -> ")[-1].strip('"') for line in out.splitlines() if line]
        inside = lambda name: any(  # noqa: E731
            name == p.rstrip("/") or name.startswith(p.rstrip("/") + "/") for p in paths
        )
        return [n for n in names if not inside(n)]

    def stage(self, paths: list[str]) -> None:
        found = self.existing(paths)
        if found:
            self.run("add", "-A", "--", *found)

    def staged_diff(self, paths: list[str]) -> str:
        found = self.existing(paths)
        return self.run("diff", "--cached", "--", *found) if found else ""

    def staged_stat(self, paths: list[str]) -> str:
        found = self.existing(paths)
        return self.run("diff", "--cached", "--stat", "--", *found).rstrip() if found else ""

    def committed_diff(self, base: str, paths: list[str]) -> str:
        found = self.existing(paths)
        return self.run("diff", base, "HEAD", "--", *found) if found else ""


LOCKFILES = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml")


def drop_lockfiles(diff: str) -> str:
    """Leave lock files out of the diff a reviewer reads; they are long and machine-written."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    kept, dropped = [], []
    for part in parts:
        first = part.split("\n", 1)[0]
        if part.startswith("diff --git ") and first.endswith(LOCKFILES):
            dropped.append(first.split(" b/")[-1])
        else:
            kept.append(part)
    note = f"\n[lock files changed, not shown: {', '.join(dropped)}]\n" if dropped else ""
    return "".join(kept) + note


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# --------------------------------------------------------------------- verdict


def parse_verdict(report: str) -> dict | None:
    """Return the reviewer's last JSON object with a valid verdict, or None."""
    decoder = json.JSONDecoder()
    found = None
    for match in re.finditer(r"\{", report):
        try:
            value, _ = decoder.raw_decode(report[match.start():])
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("verdict") in {"APPROVE", "REQUEST_CHANGES", "ESCALATE"}:
            found = value
    if found is not None:
        found.setdefault("issues", [])
        found.setdefault("summary", "")
    return found


def disputes(report: str) -> list[str]:
    """Return the builder's DISPUTE lines: reviewer issues it says are wrong, with its evidence."""
    return [d.strip() for d in re.findall(r"(?m)^\s*DISPUTE:\s*(.+)$", report)]


def only_minor(verdict: dict) -> bool:
    """A REQUEST_CHANGES whose issues are all minor does not block: minor issues never cost a round."""
    issues = verdict.get("issues") or []
    return verdict["verdict"] == "REQUEST_CHANGES" and bool(issues) and all(
        str(i.get("severity", "")).lower() == "minor" for i in issues
    )


def escalation(report: str) -> str | None:
    """Return the builder's ESCALATE question, if its report ends with one."""
    matches = re.findall(r"(?m)^\s*ESCALATE:\s*(.+)$", report)
    return matches[-1].strip() if matches else None


# ---------------------------------------------------------------------- deps


@dataclass
class Deps:
    """What /build needs from the outside: lets tests run it with fakes."""

    root: Path
    settings: dict
    # (role, model, task text, allowed paths, log name) -> (report, exit code, model calls)
    run_agent: Callable[[str, str, str, list[str], str], Awaitable[tuple[str, Any, int]]]
    # (cmd, cwd) -> (exit code, output)
    run_test: Callable[[str, str], Awaitable[tuple[int, str]]]
    say: Callable[[str], None] = print


class Builder:
    def __init__(self, deps: Deps) -> None:
        self.deps = deps
        self.root = deps.root
        self.cfg = deps.settings
        self.milestones = load_milestones(self.root / self.cfg.get("milestones", "build/MILESTONES.json"))
        self.by_id = {m.id: m for m in self.milestones}
        self.state = State(self.root / self.cfg.get("state", "build/state.json"), self.milestones)
        self.git = Git(self.root)
        self.say = deps.say

    # ---------------------------------------------------------------- models

    def model_for(self, m: Milestone, round_: int) -> str:
        models = self.cfg.get("models", {})
        switch = self.cfg.get("switch_to_sonnet_after_failed_rounds", 2)
        key = m.builder
        if key == "haiku" and round_ > switch:
            key = "sonnet"
        return models.get(key, key)

    # ------------------------------------------------------------- commits

    async def refresh_commits(self) -> None:
        """Mark each milestone awaiting a commit as done once the user has committed it."""
        async with self.git.lock:
            head = self.git.head()
            for m in self.milestones:
                entry = self.state[m.id]
                if entry["status"] != AWAITING:
                    continue
                approval = entry.get("approval", {})
                if head == approval.get("head") or self.git.staged_diff(m.paths):
                    continue
                committed = self.git.committed_diff(approval["head"], m.paths)
                if sha(committed) != approval.get("staged_sha"):
                    self.say(
                        f"[build] {m.id}: committed, but what was committed under its paths differs "
                        "from what the reviewer approved (edited after review?). Marked done; "
                        f"use /build reset {m.id} to build and review it again."
                    )
                else:
                    self.say(f"[build] {m.id}: your commit is in; marked done.")
                entry["status"] = DONE
                entry["commit"] = head
            self.state.save()
            self.write_commit_message()

    def write_commit_message(self) -> None:
        path = self.root / "build" / "COMMIT_MSG.txt"
        waiting = [m for m in self.milestones if self.state[m.id]["status"] == AWAITING]
        if not waiting:
            path.unlink(missing_ok=True)
            return
        subject = "; ".join(f"{m.id}: {m.title}" for m in waiting)
        sections = []
        for m in waiting:
            entry = self.state[m.id]
            approval = entry["approval"]
            sections.append(
                "\n".join(
                    [
                        f"## {m.id}: {m.title}",
                        "",
                        approval.get("summary", "").strip() or "(no summary)",
                        "",
                        "Files changed:",
                        approval.get("stat", "").strip() or "(none)",
                        "",
                        *(["Reviewer notes (minor, not blocking):", *[f"- {n}" for n in approval["notes"]], ""] if approval.get("notes") else []),
                        f"Built by: {approval.get('builder_model')} in {entry['round']} round(s)",
                        f"Reviewed-by: {approval.get('reviewer_model')} (APPROVE)",
                    ]
                )
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(subject + "\n\n" + "\n\n".join(sections) + "\n", encoding="utf-8")

    # ------------------------------------------------------------- scheduling

    def runnable(self, m: Milestone, running: set[str]) -> bool:
        entry = self.state[m.id]
        if entry["status"] not in {PENDING, RUNNING} or m.id in running:
            return False
        lane = [x for x in self.milestones if x.lane == m.lane]
        earlier = lane[: lane.index(m)]
        if any(self.state[x.id]["status"] != DONE for x in earlier):
            return False
        if any(x.id in running for x in lane):
            return False
        return all(self.state[d]["status"] == DONE for d in m.depends_on)

    async def run(self, only: str | None = None) -> None:
        await self.refresh_commits()
        if only:
            m = self.by_id.get(only)
            if m is None:
                self.say(f"[build] no milestone {only}: {', '.join(self.by_id)}")
                return
            if self.state[m.id]["status"] not in {PENDING, RUNNING}:
                self.say(f"[build] {m.id} is {self.state[m.id]['status']}; /build reset {m.id} to redo it")
                return
            missing = [d for d in m.depends_on if self.state[d]["status"] != DONE]
            if missing:
                self.say(f"[build] {m.id} needs {', '.join(missing)} done (committed) first")
                return
            await self.run_milestone(m)
            self.report()
            return

        running: dict[str, asyncio.Task] = {}
        while True:
            for m in self.milestones:
                if self.runnable(m, set(running)):
                    running[m.id] = asyncio.create_task(self.run_milestone(m))
            if not running:
                break
            done, _ = await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # a crash in one milestone is shown, not swallowed
            running = {k: t for k, t in running.items() if not t.done()}
        self.report()

    def report(self) -> None:
        lines = ["[build] status:"]
        for m in self.milestones:
            entry = self.state[m.id]
            extra = ""
            if entry["status"] == NEEDS_USER:
                extra = f"  <- {entry.get('reason', '')}"
            elif entry["status"] == AWAITING:
                extra = "  <- staged; commit with: git commit -F build/COMMIT_MSG.txt"
            elif entry["status"] == PENDING:
                waits = [d for d in m.depends_on if self.state[d]["status"] != DONE]
                lane = [x for x in self.milestones if x.lane == m.lane]
                waits += [x.id for x in lane[: lane.index(m)] if self.state[x.id]["status"] != DONE]
                if waits:
                    extra = f"  (waits for {', '.join(sorted(set(waits)))})"
            lines.append(f"  {m.id:<4} {m.lane:<9} {entry['status']:<16} {m.title}{extra}")
        if any(self.state[m.id]["status"] == AWAITING for m in self.milestones):
            lines.append("  Review the staged changes (git diff --cached), then: git commit -F build/COMMIT_MSG.txt")
            lines.append("  Do not use git commit -a: it would also take another lane's unfinished work.")
        self.say("\n".join(lines))

    def reset(self, key: str) -> None:
        if key not in self.by_id:
            self.say(f"[build] no milestone {key}")
            return
        self.state.entries[key] = {"status": PENDING, "round": 0, "issues": []}
        self.state.save()
        self.write_commit_message()
        self.say(f"[build] {key} is pending again (its code stays on disk; unstage it with git restore --staged if needed)")

    # ------------------------------------------------------------- one milestone

    async def run_milestone(self, m: Milestone) -> None:
        entry = self.state[m.id]
        entry["status"] = RUNNING
        entry.setdefault("run", uuid.uuid4().hex[:8])
        entry.setdefault("model_calls", 0)
        self.state.save()
        max_rounds = self.cfg.get("max_rounds", 4)
        max_calls = self.cfg.get("max_model_calls_per_milestone", 300)
        reviewer_model = self.cfg.get("reviewer_model", "external/gpt-6.1-sol")

        while entry["round"] < max_rounds:
            entry["round"] += 1
            round_ = entry["round"]
            model = self.model_for(m, round_)
            entry["model"] = model
            self.state.save()
            self.say(f"[build] {m.id} round {round_}/{max_rounds}: builder on {model}")

            report, code, calls = await self.deps.run_agent(
                "builder", model, self.builder_task(m, entry), m.paths, f"{m.id}-r{round_}-builder"
            )
            entry["model_calls"] += calls
            entry["last_builder_report"] = report[-3000:]
            entry["disputes"] = disputes(report)
            question = escalation(report)
            if question:
                return self.stop(m, f"builder asks: {question}")
            if entry["model_calls"] > max_calls:
                return self.stop(m, f"{entry['model_calls']} model calls is over max_model_calls_per_milestone {max_calls}")

            ok, test_output = await self.run_tests(m)
            if not ok:
                self.say(f"[build] {m.id} round {round_}: tests failed; no review this round")
                entry["issues"] = [
                    {
                        "severity": "blocker",
                        "file": "",
                        "problem": "The milestone's test commands failed when the harness ran them.",
                        "fix": "Make every test command pass. Output (end):\n" + test_output[-TEST_TAIL_CHARS:],
                    }
                ]
                self.state.save()
                continue

            async with self.git.lock:
                diff = self.git.working_diff(m.paths)
                outside = self.git.changed_outside(m.paths)
            if not diff.strip():
                entry["issues"] = [{"severity": "blocker", "file": "", "problem": "No changes under the milestone's paths.", "fix": "Implement the milestone."}]
                self.state.save()
                continue

            self.say(f"[build] {m.id} round {round_}: tests pass; reviewer on {reviewer_model}")
            verdict = None
            for attempt in (1, 2):  # a reviewer reply without a readable verdict is asked once more
                review, _, calls = await self.deps.run_agent(
                    "reviewer", reviewer_model, self.reviewer_task(m, diff, test_output, outside, entry),
                    [], f"{m.id}-r{round_}-review{attempt}",
                )
                entry["model_calls"] += calls
                verdict = parse_verdict(review)
                if verdict:
                    break
            if verdict is None:
                return self.stop(m, "the reviewer gave no readable verdict twice")
            entry["last_verdict"] = verdict
            self.say(f"[build] {m.id} round {round_}: reviewer says {verdict['verdict']}: {verdict['summary'][:300]}")

            if verdict["verdict"] == "ESCALATE":
                return self.stop(m, f"reviewer escalates: {verdict['summary']}")
            if only_minor(verdict):
                self.say(f"[build] {m.id}: only minor issues; approving and noting them in the commit message")
                verdict = {**verdict, "verdict": "APPROVE"}
            if verdict["verdict"] == "APPROVE":
                return await self.approve(m, entry, verdict, model, reviewer_model)
            entry["issues"] = verdict["issues"] or [{"severity": "major", "file": "", "problem": verdict["summary"], "fix": ""}]
            self.state.save()

        return self.stop(m, f"still failing after {max_rounds} rounds; last issues are in build/state.json")

    async def approve(self, m: Milestone, entry: dict, verdict: dict, model: str, reviewer_model: str) -> None:
        async with self.git.lock:
            self.git.stage(m.paths)
            entry["approval"] = {
                "head": self.git.head(),
                "staged_sha": sha(self.git.staged_diff(m.paths)),
                "stat": self.git.staged_stat(m.paths),
                "summary": verdict["summary"],
                "builder_model": model,
                "reviewer_model": reviewer_model,
                "notes": [f"{i.get('file', '')}: {i.get('problem', '')}".strip(": ") for i in verdict.get("issues") or []],
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            entry["status"] = AWAITING
            entry["issues"] = []
            self.state.save()
            approvals = self.root / "build" / "approvals"
            approvals.mkdir(parents=True, exist_ok=True)
            (approvals / f"{m.id}.json").write_text(
                json.dumps({"milestone": m.id, "verdict": verdict, **entry["approval"]}, indent=2),
                encoding="utf-8",
            )
            self.git.run("add", "-f", "--", f"build/approvals/{m.id}.json")  # the review record goes in the same commit
            self.write_commit_message()
        self.say(
            f"[build] {m.id} APPROVED and staged. Commit it when ready:\n"
            "    git commit -F build/COMMIT_MSG.txt\n"
            "  then run /build again. Other lanes keep going meanwhile."
        )

    def stop(self, m: Milestone, reason: str) -> None:
        entry = self.state[m.id]
        entry["status"] = NEEDS_USER
        entry["reason"] = reason
        self.state.save()
        self.say(f"[build] {m.id} needs you: {reason}\n  Decide, then /build reset {m.id} (or edit and /build reset) to continue.")

    async def run_tests(self, m: Milestone) -> tuple[bool, str]:
        outputs, ok = [], True
        for test in m.tests:
            code, output = await self.deps.run_test(test["cmd"], test.get("cwd", "."))
            outputs.append(f"$ (cd {test.get('cwd', '.')} && {test['cmd']})\nexit {code}\n{output[-TEST_TAIL_CHARS:]}")
            if code != 0:
                ok = False
                break  # later commands usually depend on earlier ones
        return ok, "\n\n".join(outputs)

    # ------------------------------------------------------------------ prompts

    def spec_text(self, m: Milestone) -> str:
        return (self.root / m.spec).read_text(encoding="utf-8")

    def test_lines(self, m: Milestone) -> str:
        return "\n".join(f"- `{t['cmd']}` (in `{t.get('cwd', '.')}`)" for t in m.tests)

    def builder_task(self, m: Milestone, entry: dict) -> str:
        issues = entry.get("issues") or []
        parts = [
            f"# Build milestone {m.id}: {m.title} (round {entry['round']})",
            "",
            "You may write only under these paths: " + ", ".join(f"`{p}`" for p in m.paths),
            "Fixed acceptance tests you must make pass (read them first; do not edit them): "
            + (", ".join(f"`{a}`" for a in m.acceptance) or "(see spec)"),
            "The harness will run these test commands after you finish; all must exit 0:",
            self.test_lines(m),
            "",
            "Earlier milestones are committed; read their code rather than guessing. The overall "
            "design is in plan.md (section 4 has the data contracts).",
        ]
        if entry["round"] > 1:
            parts += [
                "",
                "## This is a retry",
                "Your earlier rounds' code is still on disk. Fix these issues (from the harness's "
                "test run or the independent reviewer) first:",
                json.dumps(issues, indent=2),
            ]
        parts += ["", "## Milestone spec", "", self.spec_text(m)]
        return "\n".join(parts)

    def reviewer_task(self, m: Milestone, diff: str, test_output: str, outside: list[str], entry: dict | None = None) -> str:
        limit = self.cfg.get("review_diff_chars", 120000)
        diff = drop_lockfiles(diff)
        shown = diff if len(diff) <= limit else diff[:limit] + f"\n[diff cut at {limit} of {len(diff)} chars: read the files for the rest]"
        parts = [
            f"# Review milestone {m.id}: {m.title}",
            "",
            "## Milestone spec",
            self.spec_text(m),
            "",
            "## Fixed acceptance tests (written before the build; the builder cannot edit them)",
            ", ".join(m.acceptance) or "(see spec)",
            "",
            "## Test commands the harness ran, and their output (all passed)",
            test_output[-12000:],
            "",
            "## The change: git diff against HEAD, limited to the milestone's paths "
            + ", ".join(m.paths),
            "```diff",
            shown,
            "```",
        ]
        entry = entry or {}
        if entry.get("round", 1) > 1 and entry.get("issues"):
            parts += [
                "",
                "## Issues raised in the previous round (check whether each is now fixed)",
                json.dumps(entry["issues"], indent=2)[:8000],
            ]
        if entry.get("disputes"):
            parts += [
                "",
                "## The builder disputes these issues (verify its evidence yourself; drop an issue when the dispute is right)",
                "\n".join(f"- {d}" for d in entry["disputes"]),
            ]
        if outside:
            parts += [
                "",
                "## Files changed OUTSIDE the milestone's paths (these will not be staged)",
                "\n".join(outside[:50]),
            ]
        parts += [
            "",
            "Check the work against the spec and the rubric in your instructions. You may read "
            "files and rerun tests. End with the JSON verdict object.",
        ]
        return "\n".join(parts)


# ---------------------------------------------------------------------- command


async def command(args: str, deps: Deps) -> None:
    words = args.split()
    builder = Builder(deps)
    if not words:
        await builder.run()
    elif words[0] == "status":
        await builder.refresh_commits()
        builder.report()
    elif words[0] == "only" and len(words) == 2:
        await builder.run(only=words[1])
    elif words[0] == "reset" and len(words) == 2:
        builder.reset(words[1])
    else:
        deps.say("[build] usage: /build | /build status | /build only M3 | /build reset M3")


# ------------------------------------------------- real agents and tests (used by harness.py)


async def run_child(
    command_line: list[str], env: dict[str, str], cwd: Path, log_path: Path,
    prefix: str, timeout: float, report_mark: str, say: Callable[[str], None],
) -> tuple[str, Any]:
    """Run a harness copy, echo its lines with a prefix, log them, and return (report, exit code)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    process = await asyncio.create_subprocess_exec(
        *command_line, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        start_new_session=True, limit=2**22,
    )
    lines: list[str] = []
    code: Any
    with log_path.open("w", encoding="utf-8") as log:
        try:
            async with asyncio.timeout(timeout):
                async for raw in process.stdout:
                    line = raw.decode(errors="replace").rstrip("\n")
                    lines.append(line)
                    log.write(line + "\n")
                    log.flush()
                    if report_mark not in lines and line.startswith("[harness]"):
                        say(f"  {prefix} {line[:160]}")
                code = await process.wait()
        except TimeoutError:
            code = "stopped at the time limit"
        finally:
            with_suppress_kill(process)
    text = "\n".join(lines)
    if report_mark in lines:
        return text.rsplit(report_mark, 1)[1].strip(), code
    return f"(no report; it ended with: {code})\n{text[-3000:]}", code


def with_suppress_kill(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            os.killpg(process.pid, 9)
        except OSError:
            pass


def count_model_calls(trace: Path, run: str, since: int) -> int:
    """Count model_call lines for one run written after byte offset `since`."""
    if not trace.is_file():
        return 0
    with trace.open("rb") as handle:
        handle.seek(since)
        data = handle.read().decode(errors="replace")
    return sum(1 for line in data.splitlines() if f'"run": "{run}"' in line and '"type": "model_call"' in line)


async def run_test_command(cmd: str, cwd: Path, env: dict[str, str], timeout: float) -> tuple[int, str]:
    tokens = shlex.split(cmd)
    if tokens and tokens[0] in {"python", "python3", "pip", "pytest"}:
        local = Path(env.get("VIRTUAL_ENV", "")) / "bin" / tokens[0]
        if local.exists():
            tokens[0] = str(local)
    try:
        process = await asyncio.create_subprocess_exec(
            *tokens, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except FileNotFoundError:
        return 127, f"{tokens[0]} is not installed"
    try:
        async with asyncio.timeout(timeout):
            out, _ = await process.communicate()
    except TimeoutError:
        with_suppress_kill(process)
        return 124, f"timed out after {timeout} s"
    return process.returncode or 0, out.decode(errors="replace")
