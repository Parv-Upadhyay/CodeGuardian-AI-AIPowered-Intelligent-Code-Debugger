"""Evaluation-only instrumentation for repair-loop diagnosis; does not change backend files."""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.agents.base import BaseAgent
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.analysis.tree_sitter_engine import normalize_language_id
from backend.core.config import settings
from backend.providers.base import AIProvider
from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
from backend.validation.patcher import CodePatcher
from backend.validation.sandbox import SandboxEnvironment
from backend.validation.test_runner import TestRunner
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel, ValidationStatus

from run_evaluation import CASES

EVAL_DIR = Path(__file__).resolve().parent
CHECKPOINT = EVAL_DIR / "checkpoint.json"
TARGET_CASES = ("py01", "py02", "py05", "js02", "js05", "js08")


def safe_text(value: Any) -> str:
    text = str(value)
    secret = getattr(settings, "GEMINI_API_KEY", "")
    return text.replace(secret, "[REDACTED]") if secret else text


def json_safe(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    elif hasattr(value, "value"):
        value = value.value
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, str):
        return safe_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return safe_text(value)


class AttemptCapture:
    def __init__(self, output_dir: Path, case_id: str, language: str, issue_record: dict):
        self.output_dir = output_dir
        self.case_id = case_id
        self.language = language
        self.issue_record = issue_record
        self.stages: list[dict] = []
        self.raw_replies: list[dict] = []
        self.parsed_replies: list[dict] = []
        self.patches: list[dict] = []
        self.tests: list[str] = []
        self.process_events: list[dict] = []
        self.runner_count = 0
        self.active_stage = None
        self.error = None
        self.fix = None
        self.validation = None
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "raw_replies").mkdir(exist_ok=True)
        self.flush()

    def stage(self, name: str, **fields):
        row = {
            "stage": name,
            "command": None,
            "working_directory": os.getcwd(),
            "exit_code": None,
            "stdout": "",
            "stderr": "",
        }
        row.update(json_safe(fields))
        self.stages.append(row)
        self.flush()
        return row

    def flush(self):
        payload = {
            "case_id": self.case_id,
            "language": self.language,
            "issue": json_safe(self.issue_record),
            "stages": json_safe(self.stages),
            "process_events": json_safe(self.process_events),
            "parsed_agent_replies": json_safe(self.parsed_replies),
            "patches": json_safe(self.patches),
            "generated_test_files": self.tests,
            "fix": json_safe(self.fix),
            "validation": json_safe(self.validation),
            "error": json_safe(self.error),
        }
        (self.output_dir / "attempt.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        (self.output_dir / "raw_replies.json").write_text(json.dumps(json_safe(self.raw_replies), indent=2), encoding="utf-8")


class RecordingProvider(AIProvider):
    def __init__(self, provider: AIProvider, capture: AttemptCapture, pause: float = 0.0):
        self.provider = provider
        self.capture = capture
        self.pause = pause

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        role = "provider_call"
        for key, label in (
            ("Root-Cause Analysis", "root_cause"),
            ("Minimal Code Repair", "fix_generation"),
            ("Regression & Boundary Test", "test_generation"),
            ("Pedagogical", "pedagogical_guidance"),
        ):
            if key in system_prompt:
                role = label
                break
        try:
            reply = await self.provider.generate_completion(
                system_prompt, user_prompt, temperature=temperature, response_schema=response_schema
            )
            self.capture.raw_replies.append({"stage": role, "reply": safe_text(reply)})
            idx = len(self.capture.raw_replies)
            reply_path = self.capture.output_dir / "raw_replies" / f"{idx:02d}_{role}.txt"
            reply_path.write_text(safe_text(reply), encoding="utf-8")
            self.capture.stage(role, result="reply_received", raw_reply_file=str(reply_path.relative_to(self.capture.output_dir)))
            self.capture.flush()
            return reply
        except Exception as exc:
            self.capture.stage(role, result="provider_error", error_type=type(exc).__name__, error=safe_text(exc))
            self.capture.flush()
            raise
        finally:
            if self.pause:
                await asyncio.sleep(self.pause)


class DiagnosticInstrumentation:
    """Wrap existing calls in-process to observe them without changing backend behavior."""
    def __init__(self, capture: AttemptCapture):
        self.capture = capture
        self.original_execute = BaseAgent.execute
        self.original_patch = CodePatcher.apply_patch_or_fixed
        self.original_run_tests = TestRunner.run_tests
        self.original_subprocess_run = subprocess.run

    def __enter__(self):
        capture = self.capture
        original_execute = self.original_execute
        original_patch = self.original_patch
        original_run_tests = self.original_run_tests
        original_subprocess_run = self.original_subprocess_run

        async def execute(agent, prompt, response_model):
            start = len(capture.raw_replies)
            name = response_model.__name__
            try:
                parsed = await original_execute(agent, prompt, response_model)
                capture.parsed_replies.append({"response_model": name, "status": "parsed", "parsed": json_safe(parsed)})
                capture.stage("reply_parsing", response_model=name, result="parsed")
                if name == "FixReply":
                    (capture.output_dir / "parsed_fix.json").write_text(json.dumps(json_safe(parsed), indent=2), encoding="utf-8")
                elif name == "TestReply":
                    capture.tests.append(f"generated_test_{len(capture.tests)+1}.txt")
                    (capture.output_dir / capture.tests[-1]).write_text(safe_text(parsed.get("test_code", "")), encoding="utf-8")
                capture.flush()
                return parsed
            except Exception as exc:
                provider_failed = len(capture.raw_replies) == start
                failure_stage = "provider_call" if provider_failed else "reply_parsing"
                failure_status = "provider_error" if provider_failed else "parse_error"
                capture.parsed_replies.append({"response_model": name, "status": failure_status, "error": safe_text(exc)})
                capture.stage(failure_stage, response_model=name, result=failure_status, error_type=type(exc).__name__, error=safe_text(exc))
                capture.flush()
                raise

        def patch(source, original, replacement, fixed_code="", enclosing_block=""):
            ok, patched, error = original_patch(source, original, replacement, fixed_code, enclosing_block)
            idx = len(capture.patches) + 1
            ext = Path(capture.issue_record["file_path"]).suffix or ".txt"
            patched_name = f"patched_{idx:02d}{ext}" if ok else None
            if ok:
                (capture.output_dir / patched_name).write_text(safe_text(patched), encoding="utf-8")
            row = {
                "stage": "patching", "ok": ok, "error": safe_text(error),
                "original_snippet": safe_text(original), "replacement_snippet": safe_text(replacement),
                "patched_file": patched_name,
            }
            capture.patches.append(row)
            capture.stage("patching", result="success" if ok else "failed", error=safe_text(error), patched_file=patched_name)
            capture.flush()
            return ok, patched, error

        def run_tests(directory, test_file_name, language_id="python", source_file_name=""):
            capture.runner_count += 1
            stage_name = "baseline_run" if capture.runner_count % 2 else "patched_run"
            capture.active_stage = stage_name
            before = len(capture.process_events)
            try:
                result = original_run_tests(directory, test_file_name, language_id, source_file_name)
                capture.stage(stage_name, result=json_safe(result), process_event_indexes=list(range(before, len(capture.process_events))))
                capture.flush()
                return result
            finally:
                capture.active_stage = None

        def run_process(*args, **kwargs):
            try:
                result = original_subprocess_run(*args, **kwargs)
            except subprocess.TimeoutExpired as exc:
                cwd = kwargs.get("cwd") or os.getcwd()
                if capture.active_stage:
                    capture.process_events.append({
                        "stage": capture.active_stage, "command": json_safe(args[0] if args else kwargs.get("args")),
                        "working_directory": safe_text(cwd), "exit_code": None,
                        "stdout": safe_text(exc.stdout or ""), "stderr": safe_text(exc.stderr or ""),
                        "exception": type(exc).__name__, "error": safe_text(exc),
                    })
                    capture.flush()
                raise
            cwd = kwargs.get("cwd") or os.getcwd()
            if capture.active_stage:
                capture.process_events.append({
                    "stage": capture.active_stage, "command": json_safe(args[0] if args else kwargs.get("args")),
                    "working_directory": safe_text(cwd), "exit_code": result.returncode,
                    "stdout": safe_text(result.stdout or ""), "stderr": safe_text(result.stderr or ""),
                })
                capture.flush()
            return result

        BaseAgent.execute = execute
        CodePatcher.apply_patch_or_fixed = staticmethod(patch)
        TestRunner.run_tests = staticmethod(run_tests)
        subprocess.run = run_process
        return self

    def __exit__(self, exc_type, exc, tb):
        BaseAgent.execute = self.original_execute
        CodePatcher.apply_patch_or_fixed = self.original_patch
        TestRunner.run_tests = self.original_run_tests
        subprocess.run = self.original_subprocess_run
        if exc is not None:
            self.capture.error = {"type": type(exc).__name__, "message": safe_text(exc), "traceback": safe_text("".join(traceback.format_exception(exc_type, exc, tb)))}
            self.capture.flush()


def make_issue(case_id: str, case: dict, saved: dict) -> DetectedIssue:
    category_text = str(saved.get("category", "RUNTIME_ERROR")).split(".")[-1]
    category = next((item for item in BugCategory if item.value == category_text or item.name == category_text), BugCategory.LOGIC_ERROR)
    issue = DetectedIssue(
        issue_id=f"diagnostic-{case_id}", project_id="evaluation-diagnostic",
        location=IssueLocation(file_path=case["file"], line_start=saved["line"], line_end=saved["line"]),
        category=category, severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.HIGH,
        title=saved["title"], description=saved["title"], source=saved.get("source", "AI_SEMANTIC"),
    )
    # Preserve only the original checkpointed fields; do not rerun detection or invent its prose.
    return issue


async def execute_attempt(case_id: str, case: dict, finding: dict, provider: AIProvider, output_dir: Path, pause: float = 0.0):
    capture = AttemptCapture(output_dir, case_id, case["language"], {
        "title": finding["title"], "line": finding["line"], "category": finding.get("category"),
        "source": finding.get("source"), "file_path": case["file"],
    })
    issue = make_issue(case_id, case, finding)
    capture.issue_record["issue_id"] = issue.issue_id
    capture.issue_record["description_source"] = "checkpoint did not contain finding description; title reused without rerunning detection"
    capture.flush()
    capture.stage("repair_start", result="started", language_id=case["language"], input_source_file=case["file"])
    wrapped_provider = RecordingProvider(provider, capture, pause)
    try:
        with DiagnosticInstrumentation(capture):
            fix, validation, tests, _ = await DebuggingOrchestrator(wrapped_provider).execute_repair_loop(issue, case["source"], mode="technical")
        capture.fix = json_safe(fix)
        if fix is not None:
            (output_dir / "parsed_fix_suggestion.json").write_text(json.dumps(json_safe(fix), indent=2), encoding="utf-8")
        for idx, generated in enumerate(tests, 1):
            test_name = f"generated_test_{idx}.txt"
            if test_name not in capture.tests:
                (output_dir / test_name).write_text(safe_text(generated.test_code), encoding="utf-8")
                capture.tests.append(test_name)
        capture.validation = json_safe(validation)
        capture.stage("repair_complete", result=validation.status.value, validation_details=safe_text(validation.details or ""), test_output=safe_text(validation.test_output or ""))
    except Exception as exc:
        capture.error = {"type": type(exc).__name__, "message": safe_text(exc)}
        capture.stage("repair_exception", error_type=type(exc).__name__, error=safe_text(exc))
    capture.flush()
    return capture


class FakeProvider(AIProvider):
    def __init__(self, language: str, wrong: bool = False):
        self.language = language
        self.wrong = wrong

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        if "Root-Cause Analysis" in system_prompt:
            return json.dumps({"root_cause":"Index is at collection length.","explanation":"The final valid index is length minus one.","category":"BOUNDARY_ERROR","severity":"ERROR","confidence":"HIGH"})
        if "Minimal Code Repair" in system_prompt:
            if self.language == "python":
                original = "    return xs[len(xs)]"
                replacement = "    return xs[0]" if self.wrong else "    return xs[-1] if xs else None"
                test_code = "from sample import last\n\ndef test_last_element():\n    assert last([10, 20]) == 20\n"
            else:
                original = "function last(xs) { return xs[xs.length]; }"
                replacement = "function last(xs) { return xs[0]; }" if self.wrong else "function last(xs) { return xs.length ? xs[xs.length - 1] : undefined; }"
                test_code = "const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst { last } = require('./sample.js');\ntest('last element', () => assert.equal(last([10, 20]), 20));\n"
            return json.dumps({"original_code":original,"replacement_code":replacement,"fixed_code":"","diff_patch":"","explanation":"Correct the index boundary.","side_effects":"None","unit_tests":test_code})
        raise RuntimeError("Unexpected fake-provider request")


async def self_test(root: Path):
    checks = [
        ("python_correct", "python", "sample.py", "def last(xs):\n    return xs[len(xs)]\n", False, ValidationStatus.VERIFIED),
        ("javascript_correct", "javascript", "sample.js", "function last(xs) { return xs[xs.length]; }\nmodule.exports = { last };\n", False, ValidationStatus.VERIFIED),
        ("python_wrong_fix", "python", "sample.py", "def last(xs):\n    return xs[len(xs)]\n", True, ValidationStatus.FAILED),
    ]
    for name, language, filename, source, wrong, expected in checks:
        issue = DetectedIssue(issue_id=name, project_id="diagnostic-self-test", location=IssueLocation(file_path=filename, line_start=2 if language == "python" else 1, line_end=2 if language == "python" else 1), category=BugCategory.BOUNDARY_ERROR, severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.HIGH, title="Index boundary", description="Final element access")
        capture = AttemptCapture(root / name, name, language, {"title":"Index boundary","line":issue.location.line_start,"file_path":filename})
        wrapped = RecordingProvider(FakeProvider(language, wrong), capture)
        with DiagnosticInstrumentation(capture):
            fix, validation, tests, _ = await DebuggingOrchestrator(wrapped).execute_repair_loop(issue, source)
        capture.fix = json_safe(fix)
        capture.validation = json_safe(validation)
        for idx, generated in enumerate(tests, 1):
            test_name = f"generated_test_{idx}.txt"
            (capture.output_dir / test_name).write_text(safe_text(generated.test_code), encoding="utf-8")
            capture.tests.append(test_name)
        capture.flush()
        assert validation.status == expected, (name, validation.status, validation.details)
        artifacts = json.loads((capture.output_dir / "attempt.json").read_text(encoding="utf-8"))
        assert artifacts["process_events"] and capture.raw_replies
        assert (capture.output_dir / "parsed_fix.json").exists()
        assert list(capture.output_dir.glob("generated_test_*.txt"))
        assert artifacts["patches"] and artifacts["validation"]
        assert (capture.output_dir / artifacts["patches"][0]["patched_file"]).exists()
        if expected == ValidationStatus.VERIFIED:
            assert any(event["exit_code"] == 0 for event in artifacts["process_events"])
    summary = {"provider":"fake local provider; no network", "checks":{name: expected.value for name, _, _, _, _, expected in checks}, "instrumentation":"passed"}
    (root / "SELF_TEST.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def selected_findings():
    checkpoint = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
    case_by_id = {c["id"]: c for c in CASES}
    selected = []
    # Exactly one saved finding per requested case. py01 chooses its static finding.
    preferences = {
        "py01": ("AST", "Potential Division by Zero via len()"),
        "py02": ("AI_SEMANTIC", "IndexError due to off-by-one error"),
        "py05": ("AI_SEMANTIC", "Synchronous HTTP call inside asynchronous function"),
        "js02": ("AI_SEMANTIC", "Off-by-One Index Error in Array Last Element Access"),
        "js05": ("AI_SEMANTIC", "Missing await on fetch call"),
        "js08": ("AI_SEMANTIC", "Inverted Ternary Comparison Condition"),
    }
    for case_id in TARGET_CASES:
        if case_id not in checkpoint.get("cases", {}):
            raise RuntimeError(f"Saved checkpoint is missing {case_id}; no detection will be rerun.")
        all_findings = checkpoint["cases"][case_id].get("static", []) + checkpoint["cases"][case_id].get("deep", [])
        source, title = preferences[case_id]
        finding = next((item for item in all_findings if item.get("source") == source and item.get("title") == title), None)
        if finding is None:
            raise RuntimeError(f"Saved checkpoint does not contain requested finding {case_id}: {title}")
        selected.append((case_id, case_by_id[case_id], finding))
    return selected


async def replay(root: Path, pause: float):
    if settings.AI_PROVIDER.strip().lower() not in ("gemini", "auto") or not settings.GEMINI_API_KEY.strip():
        raise RuntimeError("Configured provider is not Gemini or Gemini credentials are unavailable; replay was not started.")
    provider = get_ai_provider()
    if get_provider_label(provider) != "gemini":
        raise RuntimeError("Provider factory did not select Gemini; replay was refused.")
    summary = {"provider":get_provider_label(provider), "model":get_provider_model(provider), "completed":[], "stopped_for_rate_limit":False}
    for case_id, case, finding in selected_findings():
        folder = root / f"{case_id}_{re.sub(r'[^a-zA-Z0-9]+','_',finding['title']).strip('_')[:48]}"
        capture = await execute_attempt(case_id, case, finding, provider, folder, pause)
        status = capture.validation.get("status") if isinstance(capture.validation, dict) else None
        summary["completed"].append({"case_id":case_id,"title":finding["title"],"status":status,"folder":folder.name,"provider_error":capture.error})
        (root / "REPLAY_SUMMARY.json").write_text(json.dumps(json_safe(summary), indent=2), encoding="utf-8")
        print(f"Saved {case_id}: status={status or 'ERROR'}")
        error_text = json.dumps(capture.error or {})
        if re.search(r"(?:HTTP\s*)?429|rate.?limit", error_text, re.IGNORECASE):
            summary["stopped_for_rate_limit"] = True
            summary["rate_limit_case"] = case_id
            (root / "REPLAY_SUMMARY.json").write_text(json.dumps(json_safe(summary), indent=2), encoding="utf-8")
            print(f"Rate limit at {case_id}; saved artifacts and stopped. Resume only after quota permits.")
            break
    return summary


class SavedFixProvider(AIProvider):
    """Replays a saved parsed fix; it has no network or Gemini provider dependency."""
    def __init__(self, parsed_fix: dict):
        self.parsed_fix = parsed_fix

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        if "Root-Cause Analysis" in system_prompt:
            return json.dumps({"root_cause":"Saved finding under offline validation.","explanation":"This call is local only.","category":"LOGIC_ERROR","severity":"ERROR","confidence":"HIGH"})
        if "Minimal Code Repair" in system_prompt:
            return json.dumps(self.parsed_fix)
        raise RuntimeError("Offline saved-fix replay attempted an unexpected model stage")


async def offline_saved_fix_replay(root: Path, replay_dir: str):
    source_root = EVAL_DIR / "repair_diagnostics" / replay_dir
    source_summary = json.loads((source_root / "REPLAY_SUMMARY.json").read_text(encoding="utf-8"))
    case_by_id = {case["id"]: case for case in CASES}
    summary = {"provider":"saved structured replies; fake local provider only", "network_calls":0, "completed":[]}
    for case_id in ("py02", "py05", "js02", "js05", "js08"):
        saved_case = next((row for row in source_summary["completed"] if row["case_id"] == case_id), None)
        if not saved_case or saved_case.get("provider_error"):
            summary["completed"].append({"case_id":case_id,"status":"NOT_RUN","reason":"No saved parsed fix is available."})
            continue
        old_attempt = source_root / saved_case["folder"]
        parsed_path = old_attempt / "parsed_fix.json"
        if not parsed_path.exists():
            summary["completed"].append({"case_id":case_id,"status":"NOT_RUN","reason":"Saved parsed fix file is missing."})
            continue
        parsed_fix = json.loads(parsed_path.read_text(encoding="utf-8"))
        finding = next(item for item in selected_findings() if item[0] == case_id)[2]
        output = root / f"{case_id}_{re.sub(r'[^a-zA-Z0-9]+','_',finding['title']).strip('_')[:48]}"
        capture = await execute_attempt(case_id, case_by_id[case_id], finding, SavedFixProvider(parsed_fix), output)
        status = capture.validation.get("status") if isinstance(capture.validation, dict) else None
        summary["completed"].append({"case_id":case_id,"title":finding["title"],"status":status,"folder":output.name,"error":capture.error})
        (root / "REPLAY_SUMMARY.json").write_text(json.dumps(json_safe(summary), indent=2), encoding="utf-8")
        print(f"Offline saved-fix replay {case_id}: {status or 'ERROR'}")
    (root / "REPLAY_SUMMARY.json").write_text(json.dumps(json_safe(summary), indent=2), encoding="utf-8")
    return summary


def hand_check_specs(case_id: str, case: dict):
    if case_id == "py01":
        return ("    return sum(xs) / len(xs)", "    return sum(xs) / len(xs) if xs else 0",
                "from case_py01 import mean\n\ndef test_mean_empty_and_nonempty():\n    assert mean([]) == 0\n    assert mean([2, 4]) == 3\n", "hand-written control fix; Gemini returned no fix after HTTP 503")
    replay_root = EVAL_DIR / "repair_diagnostics" / "20261127_111345_replay"
    summary = json.loads((replay_root / "REPLAY_SUMMARY.json").read_text(encoding="utf-8"))
    record = next(x for x in summary["completed"] if x["case_id"] == case_id)
    fix = json.loads((replay_root / record["folder"] / "parsed_fix.json").read_text(encoding="utf-8"))
    if case_id == "py02":
        test = "from case_py02 import last\n\ndef test_last_nonempty():\n    assert last([1, 2, 3]) == 3\n"
    elif case_id == "py05":
        test = "import pytest\nfrom types import SimpleNamespace\nfrom unittest.mock import AsyncMock, MagicMock\nfrom case_py05 import load\n\n@pytest.mark.asyncio\nasync def test_load_awaits_client():\n    response = MagicMock()\n    response.json.return_value = {'status': 'ok'}\n    client = SimpleNamespace(get=AsyncMock(return_value=response))\n    assert await load(client, 'https://example.invalid') == {'status': 'ok'}\n    client.get.assert_awaited_once_with('https://example.invalid')\n"
    elif case_id == "js02":
        test = "const test=require('node:test'); const assert=require('node:assert/strict'); const fs=require('node:fs'); const path=require('node:path'); const vm=require('node:vm'); const last=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'case_js02.js'),'utf8')+'; last'); test('last element',()=>assert.equal(last([1,2,3]),3));\n"
    elif case_id == "js05":
        test = "const test=require('node:test'); const assert=require('node:assert/strict'); const fs=require('node:fs'); const path=require('node:path'); const vm=require('node:vm'); const load=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'case_js05.js'),'utf8')+'; load',{fetch:async()=>({json:async()=>({success:true})})}); test('awaited fetch returns parsed body',async()=>assert.deepEqual(await load('https://example.invalid'),{success:true}));\n"
    else:  # js08
        test = "const test=require('node:test'); const assert=require('node:assert/strict'); const fs=require('node:fs'); const path=require('node:path'); const vm=require('node:vm'); const percentage=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'case_js08.js'),'utf8')+'; percentage'); test('percentage and zero denominator',()=>{assert.equal(percentage(5,0),0); assert.equal(percentage(5,10),0.5)});\n"
    return fix["original_code"], fix["replacement_code"], test, "saved Gemini replacement checked independently with a hand-written regression test"


def hand_check_saved_fixes(replay_root: Path, output_root: Path):
    summary = json.loads((replay_root / "REPLAY_SUMMARY.json").read_text(encoding="utf-8"))
    case_by_id = {c["id"]: c for c in CASES}
    results = []
    for saved in summary["completed"]:
        case_id = saved["case_id"]
        case = case_by_id[case_id]
        original_snippet, replacement, test_code, fix_source = hand_check_specs(case_id, case)
        folder = output_root / case_id
        capture = AttemptCapture(folder, case_id, case["language"], {"file_path":case["file"],"title":saved["title"],"line":next(x[2]["line"] for x in selected_findings() if x[0] == case_id),"check":"hand_written_test"})
        (folder / "hand_written_test.txt").write_text(safe_text(test_code), encoding="utf-8")
        capture.stage("hand_test_generation", result="hand_written", test_file="hand_written_test.txt", fix_source=fix_source)
        status = None
        details = None
        with DiagnosticInstrumentation(capture):
            with SandboxEnvironment(case["file"], case["source"]) as sandbox:
                test_file = "test_codeguardian_regression.py" if case["language"] == "python" else "test_codeguardian_regression.test.js"
                sandbox.write_file(test_file, test_code)
                baseline = TestRunner.run_tests(sandbox.temp_dir, test_file, case["language"], sandbox.source_file_name)
                ok, patched, patch_error = CodePatcher.apply_patch_or_fixed(case["source"], original_snippet, replacement)
                if ok:
                    sandbox.write_file(sandbox.source_file_name, patched)
                    patched_run = TestRunner.run_tests(sandbox.temp_dir, test_file, case["language"], sandbox.source_file_name)
                    if baseline.get("status") == ValidationStatus.FAILED and baseline.get("tests_failed", 0) > 0 and patched_run.get("status") == ValidationStatus.VERIFIED:
                        status = ValidationStatus.VERIFIED.value
                    else:
                        status = ValidationStatus.FAILED.value
                    details = {"baseline":json_safe(baseline),"patch_ok":ok,"patch_error":patch_error,"patched":json_safe(patched_run)}
                else:
                    status = ValidationStatus.FAILED.value
                    details = {"baseline":json_safe(baseline),"patch_ok":False,"patch_error":patch_error,"patched":None}
                capture.validation = {"status":status,"details":details,"hand_written_test":True,"fix_source":fix_source}
                capture.flush()
        (folder / "hand_check.json").write_text(json.dumps(json_safe(capture.validation), indent=2), encoding="utf-8")
        results.append({"case_id":case_id,"status":status,"details":details,"fix_source":fix_source,"folder":case_id})
    (output_root / "HAND_CHECK_SUMMARY.json").write_text(json.dumps(json_safe(results), indent=2), encoding="utf-8")
    return results


def new_run_dir(label: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EVAL_DIR / "repair_diagnostics" / f"{stamp}_{label}"
    path.mkdir(parents=True, exist_ok=False)
    return path


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("self-test", "replay", "hand-check", "offline-replay"))
    parser.add_argument("--pause", type=float, default=3.0)
    parser.add_argument("--replay-dir", default="20261127_111345_replay")
    args = parser.parse_args()
    root = new_run_dir(args.mode)
    if args.mode == "self-test":
        summary = await self_test(root)
        print(json.dumps(summary, indent=2))
        print(f"Artifacts: {root}")
        return
    if args.mode == "hand-check":
        replay_root = EVAL_DIR / "repair_diagnostics" / args.replay_dir
        result = hand_check_saved_fixes(replay_root, root)
        print(json.dumps(json_safe(result), indent=2))
        print(f"Artifacts: {root}")
        return
    if args.mode == "offline-replay":
        summary = await offline_saved_fix_replay(root, args.replay_dir)
        print(json.dumps(json_safe(summary), indent=2))
        print(f"Artifacts: {root}")
        return
    summary = await replay(root, args.pause)
    print(f"Artifacts: {root}")
    print(json.dumps(json_safe(summary), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
