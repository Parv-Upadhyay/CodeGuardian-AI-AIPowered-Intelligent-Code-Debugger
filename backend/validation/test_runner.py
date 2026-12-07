"""CodeGuardian AI - Multi-Language Test Execution & Validation Runner.
Supports Python (pytest), JavaScript/TypeScript (node --test), Java (javac), C++ (g++), and Go (go test).
Gracefully falls back with NOT_SUPPORTED_IN_SANDBOX when local compilers are missing.
"""
import sys
import os
import re
import json
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional
from shared.taxonomy.categories import ValidationStatus
from backend.core.config import settings


_PYTEST_TARGET_PLUGIN = r'''import importlib.util
import inspect
import json
import os
import sys
import types
import pytest
from pathlib import Path

TARGET = Path(os.environ.get("CODEGUARDIAN_TARGET_SOURCE", "")).resolve()
TELEMETRY = Path(os.environ.get("CODEGUARDIAN_TARGET_TELEMETRY", "pytest_telemetry.json"))
MODULE = None
LOAD_ERROR = None
TEST_RESULTS = []
_CURRENT_ITEM = None
_CURRENT_REACHED = False

try:
    if not TARGET.is_file():
        raise FileNotFoundError(f"Target source file does not exist: {TARGET.name}")
    sys.path.insert(0, str(TARGET.parent))
    module_name = TARGET.stem
    spec = importlib.util.spec_from_file_location(module_name, TARGET)
    if spec is None or spec.loader is None:
        raise ImportError(f"No Python loader is available for {TARGET.name}")
    MODULE = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = MODULE
    spec.loader.exec_module(MODULE)
except Exception as exc:
    LOAD_ERROR = f"{type(exc).__name__}: {exc}"

def _injected_symbols():
    if MODULE is None:
        return {}
    symbols = {}
    for name, value in vars(MODULE).items():
        if name.startswith("_") or isinstance(value, types.ModuleType):
            continue
        if (inspect.isfunction(value) or inspect.isclass(value)) and getattr(value, "__module__", None) != MODULE.__name__:
            continue
        symbols[name] = value
    return symbols

class TargetPlugin:
    def pytest_collection_modifyitems(self, items):
        if LOAD_ERROR:
            return
        symbols = _injected_symbols()
        for item in items:
            namespace = getattr(item, "module", None)
            if namespace is not None:
                for name, value in symbols.items():
                    namespace.__dict__.setdefault(name, value)

    def pytest_runtest_setup(self, item):
        item._cg_target_reached = False

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        global _CURRENT_ITEM, _CURRENT_REACHED
        _CURRENT_ITEM = item
        _CURRENT_REACHED = False
        previous_trace = sys.gettrace()
        target_name = str(TARGET)
        def trace(frame, event, arg):
            global _CURRENT_REACHED
            if event == "call" and frame.f_code.co_name != "<module>":
                try:
                    if str(Path(frame.f_code.co_filename).resolve()) == target_name:
                        _CURRENT_REACHED = True
                except Exception:
                    pass
            return trace
        sys.settrace(trace)
        try:
            yield
        finally:
            sys.settrace(previous_trace)
            item._cg_target_reached = _CURRENT_REACHED
            _CURRENT_ITEM = None

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        if report.when in ("setup", "call", "teardown"):
            TEST_RESULTS.append({
                "nodeid": report.nodeid,
                "when": report.when,
                "outcome": report.outcome,
                "target_reached": bool(getattr(item, "_cg_target_reached", False)),
                "longrepr": str(report.longrepr)[:1200] if report.failed else None,
            })

    def pytest_sessionfinish(self, session, exitstatus):
        call_results = [row for row in TEST_RESULTS if row["when"] == "call"]
        payload = {
            "target_loaded": MODULE is not None and LOAD_ERROR is None,
            "load_error": LOAD_ERROR,
            "target_reached": any(row["target_reached"] for row in call_results),
            "failing_tests_reached_target": any(row["outcome"] == "failed" and row["target_reached"] for row in call_results),
            "passed_tests_reached_target": any(row["outcome"] == "passed" and row["target_reached"] for row in call_results),
            "tests": call_results,
        }
        TELEMETRY.write_text(json.dumps(payload), encoding="utf-8")

def pytest_configure(config):
    config.pluginmanager.register(TargetPlugin(), "codeguardian-target-plugin")
'''


_NODE_TARGET_BOOTSTRAP = r'''import fs from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { beforeEach, afterEach } from "node:test";

const source = process.env.CODEGUARDIAN_TARGET_SOURCE;
const format = process.env.CODEGUARDIAN_TARGET_FORMAT;
const telemetry = process.env.CODEGUARDIAN_TARGET_TELEMETRY;
globalThis.__cgTargetReached = false;
globalThis.__cgTargetLoaded = false;
globalThis.__cgTargetLoadError = null;
const writeTelemetry = (row) => {
  if (!telemetry) return;
  try { fs.appendFileSync(telemetry, JSON.stringify(row) + "\n", "utf8"); } catch (_) {}
};
beforeEach((context) => {
  globalThis.__cgTargetCurrentReached = false;
  globalThis.__cgTargetCurrentTest = context.name;
});
afterEach((context) => {
  writeTelemetry({kind:"test", name:context.name, target_reached:Boolean(globalThis.__cgTargetCurrentReached)});
});

try {
  if (!source || !fs.existsSync(source)) throw new Error("Target source file is missing from the sandbox copy");
  let exportsObject;
  if (format === "esm") {
    exportsObject = await import(pathToFileURL(source).href);
  } else {
    exportsObject = createRequire(import.meta.url)(source);
  }
  globalThis.__cgTargetLoaded = true;
  const bindings = globalThis.__cgTargetBindings ||
    (exportsObject && typeof exportsObject === "object" ? exportsObject : {});
  for (const [name, value] of Object.entries(bindings)) {
    if (!(name in globalThis)) globalThis[name] = value;
  }
  if (exportsObject && typeof exportsObject === "object") {
    for (const [name, value] of Object.entries(exportsObject)) {
      if (!(name in globalThis)) globalThis[name] = value;
    }
  }
} catch (error) {
  globalThis.__cgTargetLoadError = `${error?.name || "Error"}: ${error?.message || error}`;
}

process.on("exit", () => {
  writeTelemetry({
    kind:"process",
    target_loaded: globalThis.__cgTargetLoaded,
    target_load_error: globalThis.__cgTargetLoadError,
    target_reached: globalThis.__cgTargetReached,
  });
});
'''


def _harness_error(output: str) -> Optional[str]:
    patterns = (
        r"(?m)(?:NameError|ModuleNotFoundError|ImportError|SyntaxError):[^\r\n]*",
        r"(?m)(?:ReferenceError|SyntaxError|ERR_MODULE_NOT_FOUND):[^\r\n]*",
        r"(?m)Cannot find module[^\r\n]*",
        r"(?m)Error \[ERR_MODULE_NOT_FOUND\][^\r\n]*",
    )
    for pattern in patterns:
        match = re.search(pattern, output or "")
        if match:
            return match.group(0).strip()
    return None


def _with_target_telemetry(result: Dict[str, Any], telemetry_path: Optional[Path], output: str) -> Dict[str, Any]:
    if telemetry_path is None:
        return result
    telemetry = {}
    if telemetry_path.suffix == ".jsonl":
        missing_error = None
        try:
            rows = [json.loads(line) for line in telemetry_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not rows:
                harness_error = _harness_error(output)
                suffix = f" Test loading error: {harness_error}" if harness_error else ""
                missing_error = "No JavaScript target telemetry was emitted; the test worker may have failed while loading." + suffix
            test_rows = [row for row in rows if row.get("kind") == "test"]
            process_rows = [row for row in rows if row.get("kind") == "process"]
            tap_results = re.findall(r"(?m)^\s*(not )?ok\s+\d+\s+-\s+(.+?)\s*$", output or "")
            per_test = []
            if test_rows and len(test_rows) == len(tap_results):
                per_test = [
                    {"name": tap[1], "passed": not bool(tap[0]), "target_reached": bool(row.get("target_reached"))}
                    for tap, row in zip(tap_results, test_rows)
                ]
            telemetry = {
                "target_loaded": bool(process_rows) and any(row.get("target_loaded") for row in process_rows),
                "target_load_error": next((row.get("target_load_error") for row in process_rows if row.get("target_load_error")), missing_error),
                "target_reached": any(row.get("target_reached") for row in test_rows),
                "failing_tests_reached_target": any(not row["passed"] and row["target_reached"] for row in per_test),
                "passed_tests_reached_target": any(row["passed"] and row["target_reached"] for row in per_test),
                "tests": per_test or test_rows,
                "test_outcome_telemetry_matched": bool(test_rows) and len(test_rows) == len(tap_results),
            }
        except Exception as exc:
            harness_error = _harness_error(output)
            suffix = f" Test loading error: {harness_error}" if harness_error else ""
            telemetry = {"target_loaded": False, "target_load_error": "No JavaScript target telemetry was emitted; the test worker may have failed while loading." + suffix}
    else:
        try:
            telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
        except Exception as exc:
            telemetry = {"target_loaded": False, "load_error": f"Could not read target telemetry: {type(exc).__name__}: {exc}"}
    load_error = telemetry.get("load_error") or telemetry.get("target_load_error")
    result.update({
        "target_telemetry_supported": True,
        "target_loaded": bool(telemetry.get("target_loaded")),
        "target_reached": bool(telemetry.get("target_reached")),
        "failing_tests_reached_target": bool(telemetry.get("failing_tests_reached_target")),
        "passed_tests_reached_target": bool(telemetry.get("passed_tests_reached_target")),
        "target_load_error": load_error,
        "test_telemetry": telemetry,
    })
    if telemetry_path.suffix == ".jsonl":
        telemetry_tests = telemetry.get("tests", [])
        result["per_test"] = [
            {"name": f"js-test:{row.get('name', index)}", "passed": bool(row.get("passed")),
             "target_reached": bool(row.get("target_reached"))}
            for index, row in enumerate(telemetry_tests)
        ]
    elif telemetry.get("tests"):
        result["per_test"] = [
            {"name": f"pytest:{row.get('nodeid', index)}", "passed": row.get("outcome") == "passed",
             "target_reached": bool(row.get("target_reached"))}
            for index, row in enumerate(telemetry["tests"]) if row.get("when") == "call"
        ]
    if load_error:
        result["details"] = f"Target loading failed in the sandbox: {load_error}"
    elif not telemetry.get("target_loaded"):
        result["details"] = "The test runner could not load the copied target source; no regression evidence was collected."
    elif telemetry_path.suffix == ".jsonl" and result.get("tests_failed", 0) and not telemetry.get("test_outcome_telemetry_matched"):
        result["details"] = "Node test outcomes could not be matched to per-test target-call records; regression evidence is insufficient."
    elif result.get("tests_failed", 0) and telemetry.get("target_reached") and not telemetry.get("failing_tests_reached_target"):
        result["details"] = "The runner could not match a failing JavaScript test to target-call telemetry; regression evidence is insufficient."
    elif result.get("tests_failed", 0) and not telemetry.get("failing_tests_reached_target"):
        error = _harness_error(output)
        suffix = f" First test/harness error: {error}" if error else ""
        result["details"] = "Failing test did not execute the copied target; test/import/syntax failure is not regression evidence." + suffix
    elif (result.get("tests_passed", 0) and not telemetry.get("passed_tests_reached_target")
          and not telemetry.get("failing_tests_reached_target")):
        result["details"] = "Passing tests did not execute the copied target; the generated test cannot verify this fix."
    elif result.get("status") == ValidationStatus.NOT_ENOUGH_EVIDENCE and not telemetry.get("target_reached"):
        error = _harness_error(output)
        suffix = f" Test collection/loading error: {error}" if error else ""
        result["details"] = "Test loading or collection ended before copied target code ran." + suffix
    if result.get("details") and (
        load_error or not telemetry.get("target_loaded")
        or (result.get("tests_failed", 0) and not telemetry.get("failing_tests_reached_target"))
        or (result.get("tests_passed", 0) and not telemetry.get("passed_tests_reached_target"))
    ):
        result["status"] = ValidationStatus.NOT_ENOUGH_EVIDENCE
        result["passed"] = False
    return result


def _prepare_javascript_target(directory: Path, source_file_name: str, test_file_name: str) -> Dict[str, Any]:
    """Instrument only the disposable sandbox copy and prepare target bindings for node --test."""
    source_path = directory / source_file_name
    if not source_path.is_file():
        return {"ok": False, "error": f"Target source {source_path.name!r} is missing from the sandbox copy."}
    try:
        from backend.analysis.tree_sitter_engine import _init_tree_sitter, _PARSERS
        _init_tree_sitter()
        parser = _PARSERS.get("javascript")
        if parser is None:
            return {"ok": False, "error": "JavaScript parser is unavailable; target loading cannot be verified."}
        original = source_path.read_bytes()
        tree = parser.parse(original)
        if tree.root_node.has_error:
            return {"ok": False, "error": f"Syntax error in copied target source {source_path.name}; target was not loaded."}

        names = []
        is_esm = source_path.suffix.lower() in (".mjs", ".mts")
        edits = []

        def identifier_child(node):
            return next((child for child in node.named_children if child.type in ("identifier", "type_identifier")), None)

        def visit(node, top_level=False):
            nonlocal is_esm
            if node.type in ("import_statement", "export_statement") and node.parent == tree.root_node:
                is_esm = True
            if node.parent == tree.root_node or (node.parent and node.parent.type == "export_statement" and node.parent.parent == tree.root_node):
                if node.type in ("function_declaration", "class_declaration"):
                    ident = identifier_child(node)
                    if ident:
                        name = original[ident.start_byte:ident.end_byte].decode("utf-8")
                        if name not in names:
                            names.append(name)
                elif node.type in ("lexical_declaration", "variable_declaration"):
                    for child in node.named_children:
                        if child.type == "variable_declarator":
                            ident = identifier_child(child)
                            value_node = next((part for part in child.named_children if part != ident), None)
                            if ident and value_node and value_node.type in (
                                "arrow_function", "function_expression", "class",
                            ):
                                name = original[ident.start_byte:ident.end_byte].decode("utf-8")
                                if name not in names:
                                    names.append(name)
            if node.type in ("function_declaration", "function_expression", "generator_function", "generator_function_declaration", "method_definition", "arrow_function"):
                body = next((child for child in node.named_children if child.type == "statement_block"), None)
                if body:
                    insert_at = body.start_byte + 1
                    if body.named_children:
                        first = body.named_children[0]
                        first_text = original[first.start_byte:first.end_byte].decode("utf-8", errors="replace").strip()
                        if first.type == "expression_statement" and first_text in ('"use strict"', "'use strict'", '"use strict";', "'use strict';"):
                            insert_at = first.end_byte
                    edits.append((insert_at, insert_at, b"\n;globalThis.__cgTargetReached=true;globalThis.__cgTargetCurrentReached=true;\n"))
                elif node.type == "arrow_function":
                    body_node = node.named_children[-1] if node.named_children else None
                    if body_node:
                        edits.append((body_node.start_byte, body_node.start_byte, b"(globalThis.__cgTargetReached=true,globalThis.__cgTargetCurrentReached=true, "))
                        edits.append((body_node.end_byte, body_node.end_byte, b")"))
            for child in node.named_children:
                visit(child)

        for child in tree.root_node.named_children:
            visit(child, top_level=True)

        if not names:
            return {"ok": False, "error": f"No top-level JavaScript function, class, or variable could be loaded from {source_path.name}."}
        bindings = ", ".join(f"{name}: {name}" for name in names)
        suffix = (f"\n;globalThis.__cgTargetBindings = {{{bindings}}};\n" if is_esm else
                  "\n;globalThis.__cgTargetBindings = {" + bindings + "};\n" +
                  "if (typeof module !== 'undefined') {\n" +
                  "  if (!module.exports || (typeof module.exports !== 'object' && typeof module.exports !== 'function')) module.exports = {};\n" +
                  "  " + "\n  ".join(f"module.exports.{name} = {name};" for name in names) + "\n}\n")
        edits.append((len(original), len(original), suffix.encode("utf-8")))
        transformed = original
        for start, end, replacement in sorted(edits, key=lambda edit: (edit[0], edit[1]), reverse=True):
            transformed = transformed[:start] + replacement + transformed[end:]
        source_path.write_bytes(transformed)

        if is_esm and source_path.suffix.lower() == ".js":
            package_json = directory / "package.json"
            package_json.write_text('{"type":"module"}\n', encoding="utf-8")

        test_path = directory / test_file_name
        test_text = test_path.read_text(encoding="utf-8") if test_path.exists() else ""
        has_cjs = bool(re.search(r"\brequire\s*\(|\bmodule\.exports\b", test_text))
        has_esm = bool(re.search(r"(?m)^\s*(?:import\s.+\sfrom\s|import\s*\(|export\s)", test_text))
        execution_test = test_file_name
        if has_cjs and has_esm:
            return {"ok": False, "error": "Generated JavaScript test mixes CommonJS require and ES module syntax; test module format is unsupported."}
        if has_cjs and (is_esm or Path(test_file_name).suffix.lower() == ".mjs"):
            execution_test = str(Path(test_file_name).with_suffix(".cjs"))
            (directory / execution_test).write_text(test_text, encoding="utf-8")
        elif has_esm and Path(test_file_name).suffix.lower() != ".mjs":
            execution_test = str(Path(test_file_name).with_suffix(".mjs"))
            (directory / execution_test).write_text(test_text, encoding="utf-8")
        return {"ok": True, "format": "esm" if is_esm else "commonjs", "test_file_name": execution_test, "symbols": names}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


class TestRunner:
    @classmethod
    def run_tests(
        cls,
        directory: Path,
        test_file_name: str,
        language_id: str = "python",
        source_file_name: str = ""
    ) -> Dict[str, Any]:
        """Dispatch test execution based on normalized languageId."""
        lang = (language_id or "python").lower()

        if lang in ("python", "py"):
            result = cls.run_pytest(directory, test_file_name, source_file_name)
        elif lang in ("javascript", "typescript", "javascriptreact", "typescriptreact", "js", "ts"):
            result = cls.run_node_test(directory, test_file_name, source_file_name)
        elif lang in ("java",):
            result = cls.run_java_test(directory, test_file_name, source_file_name)
        elif lang in ("c",):
            result = cls.run_c_test(directory, test_file_name, source_file_name)
        elif lang in ("cpp", "c++", "cxx"):
            result = cls.run_cpp_test(directory, test_file_name, source_file_name)
        elif lang in ("go", "golang"):
            result = cls.run_go_test(directory, test_file_name, source_file_name)
        elif lang == "rust":
            result = cls.run_rust_test(directory, test_file_name)
        elif lang in ("csharp", "c#"):
            result = cls.run_csharp_test(directory, test_file_name, source_file_name)
        else:
            result = {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "tests_collected": 0,
                "output": f"Automated sandbox testing is not configured for '{lang}'.",
                "details": f"Language '{lang}' is not supported for automated sandbox test execution."
            }
        if result.get("status") == ValidationStatus.NOT_ENOUGH_EVIDENCE and not result.get("details"):
            output = str(result.get("output", "")).strip()
            result["details"] = output or "The runner could not collect or execute an assertion, so there is not enough evidence to verify the fix."
        return result

    @staticmethod
    def run_rust_test(directory: Path, test_file_name: str) -> Dict[str, Any]:
        compiler = shutil.which("rustc")
        if not compiler:
            return {"status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX, "passed": False,
                    "tests_passed": 0, "tests_failed": 0, "tests_collected": 0,
                    "output": "Rust compiler (rustc) was not found in PATH.",
                    "details": "Install the Rust toolchain to compile and run this regression harness."}
        binary = "codeguardian_rust_tests.exe" if os.name == "nt" else "codeguardian_rust_tests"
        try:
            compiled = subprocess.run([compiler, "--edition=2021", "--test", test_file_name, "-o", binary],
                                      cwd=directory, capture_output=True, text=True,
                                      timeout=settings.EXECUTION_TIMEOUT_SECONDS)
            if compiled.returncode:
                return {"status": ValidationStatus.FAILED, "passed": False, "tests_passed": 0,
                        "tests_failed": 1, "tests_collected": 1,
                        "output": f"Rust test compilation failed:\n{compiled.stderr}"}
            ran = subprocess.run([str(directory / binary)], cwd=directory, capture_output=True,
                                 text=True, timeout=settings.EXECUTION_TIMEOUT_SECONDS)
            output = (ran.stdout + "\n" + ran.stderr).strip()
            passed = len(re.findall(r"(?m)^test .* \.\.\. ok$", output))
            failed = len(re.findall(r"(?m)^test .* \.\.\. FAILED$", output))
            collected = passed + failed
            status = ValidationStatus.VERIFIED if ran.returncode == 0 and collected else (
                ValidationStatus.FAILED if ran.returncode else ValidationStatus.NOT_ENOUGH_EVIDENCE)
            return {"status": status, "passed": status == ValidationStatus.VERIFIED,
                    "tests_passed": passed, "tests_failed": failed, "tests_collected": collected,
                    "output": output or "Rust test binary completed without reporting tests."}
        except subprocess.TimeoutExpired:
            return {"status": ValidationStatus.FAILED, "passed": False, "tests_passed": 0,
                    "tests_failed": 1, "tests_collected": 1,
                    "output": f"Rust test execution timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"}

    @staticmethod
    def run_csharp_test(directory: Path, test_file_name: str, source_file_name: str) -> Dict[str, Any]:
        dotnet = shutil.which("dotnet")
        if not dotnet:
            return {"status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX, "passed": False,
                    "tests_passed": 0, "tests_failed": 0, "tests_collected": 0,
                    "output": ".NET SDK (dotnet) was not found in PATH.",
                    "details": "Install the .NET SDK to build and execute this standalone C# assertion harness."}
        project = directory / "CodeGuardianValidation.csproj"
        project.write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
            '<TargetFramework>net8.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
            '<EnableDefaultCompileItems>false</EnableDefaultCompileItems></PropertyGroup><ItemGroup>'
            f'<Compile Include="{test_file_name}" />'
            + (f'<Compile Include="{source_file_name}" />' if source_file_name and source_file_name != test_file_name else "")
            + '</ItemGroup></Project>', encoding="utf-8")
        try:
            ran = subprocess.run([dotnet, "run", "--project", str(project), "--verbosity", "quiet"],
                                 cwd=directory, capture_output=True, text=True,
                                 timeout=settings.EXECUTION_TIMEOUT_SECONDS)
            output = (ran.stdout + "\n" + ran.stderr).strip()
            passed = ran.returncode == 0
            # This harness is intentionally dependency-free: assertions must be in executable Main.
            test_source = (directory / test_file_name).read_text(encoding="utf-8")
            has_assertions = "Assert." in test_source or "Debug.Assert(" in test_source or "throw new Exception" in test_source
            status = ValidationStatus.VERIFIED if passed and has_assertions else (
                ValidationStatus.FAILED if not passed else ValidationStatus.NOT_ENOUGH_EVIDENCE)
            return {"status": status, "passed": status == ValidationStatus.VERIFIED,
                    "tests_passed": int(status == ValidationStatus.VERIFIED),
                    "tests_failed": int(status == ValidationStatus.FAILED),
                    "tests_collected": int(has_assertions),
                    "output": output or "C# harness completed; no assertion output was emitted.",
                    "details": "C# validation requires executable assertions in the harness Main method." if not has_assertions else None}
        except subprocess.TimeoutExpired:
            return {"status": ValidationStatus.FAILED, "passed": False, "tests_passed": 0,
                    "tests_failed": 1, "tests_collected": 1,
                    "output": f"C# harness timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"}

    @staticmethod
    def run_pytest(directory: Path, test_file_name: str, source_file_name: str = "") -> Dict[str, Any]:
        """Execute pytest in the given directory with isolation and timeout."""
        python_exe = sys.executable
        cmd = [python_exe, "-m", "pytest", test_file_name, "-v"]
        env = os.environ.copy()
        telemetry_path = directory / ".codeguardian_pytest_telemetry.json"
        if source_file_name:
            target_path = (directory / source_file_name).resolve()
            telemetry_path.unlink(missing_ok=True)
            (directory / "_codeguardian_pytest_plugin.py").write_text(
                _PYTEST_TARGET_PLUGIN, encoding="utf-8"
            )
            (directory / "conftest.py").write_text(
                'pytest_plugins = ["_codeguardian_pytest_plugin"]\n', encoding="utf-8"
            )
            env["CODEGUARDIAN_TARGET_SOURCE"] = str(target_path)
            env["CODEGUARDIAN_TARGET_TELEMETRY"] = str(telemetry_path)

        try:
            res = subprocess.run(
                cmd,
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS,
                env=env,
            )
            passed = res.returncode == 0
            output = (res.stdout + "\n" + res.stderr).strip()

            tests_passed = len(re.findall(r"\bPASSED\b", output))
            tests_failed = len(re.findall(r"\bFAILED\b", output))
            if tests_passed + tests_failed == 0:
                summary = re.search(r"(\d+)\s+passed(?:,\s*(\d+)\s+failed)?", output, re.IGNORECASE)
                if summary:
                    tests_passed = int(summary.group(1))
                    tests_failed = int(summary.group(2) or 0)
            tests_collected = tests_passed + tests_failed
            per_test = [
                {"name": match.group(1), "passed": match.group(2) == "PASSED"}
                for match in re.finditer(r"(?m)^(.+?::[^\r\n]+?)\s+(PASSED|FAILED)(?:\s|$)", output)
            ]

            if tests_collected == 0 or tests_passed == 0:
                if tests_failed > 0:
                    status = ValidationStatus.FAILED
                else:
                    status = ValidationStatus.NOT_ENOUGH_EVIDENCE
                passed = False
            elif tests_passed > 0 and tests_failed > 0:
                status = ValidationStatus.PARTIALLY_VERIFIED
                passed = False
            else:
                status = ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED

            result = {
                "status": status,
                "passed": passed,
                "tests_passed": tests_passed,
                "tests_failed": tests_failed,
                "tests_collected": tests_collected,
                "per_test": per_test,
                "output": output
            }
            return _with_target_telemetry(result, telemetry_path if source_file_name else None, output)
        except subprocess.TimeoutExpired:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE if source_file_name else ValidationStatus.FAILED,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0 if source_file_name else 1,
                "tests_collected": 0 if source_file_name else 1,
                "output": f"Execution timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s",
                "target_telemetry_supported": bool(source_file_name),
                "target_loaded": False,
                "target_reached": False,
                "failing_tests_reached_target": False,
                "passed_tests_reached_target": False,
                "details": "Execution timed out before the runner could confirm that a test reached the copied target. This is not regression evidence." if source_file_name else None,
            }
        except Exception as e:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "output": f"Validation execution error: {str(e)}"
            }

    @staticmethod
    def run_node_test(directory: Path, test_file_name: str, source_file_name: str = "") -> Dict[str, Any]:
        """Execute Node.js built-in test runner (node --test) for JS and TS."""
        node_bin = shutil.which("node")
        if not node_bin:
            return {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "tests_collected": 0,
                "output": "Node.js executable ('node') was not found in PATH.",
                "details": "Sandbox test runner requires Node.js (v18+) to execute JS/TS test suites."
            }

        cmd = [node_bin]
        env = os.environ.copy()
        telemetry_path = directory / ".codeguardian_node_telemetry.jsonl"
        if source_file_name:
            prepared = _prepare_javascript_target(directory, source_file_name, test_file_name)
            if not prepared["ok"]:
                return {
                    "status": ValidationStatus.NOT_ENOUGH_EVIDENCE, "passed": False,
                    "tests_passed": 0, "tests_failed": 0, "tests_collected": 0,
                    "output": "", "target_telemetry_supported": True,
                    "target_loaded": False, "target_reached": False,
                    "failing_tests_reached_target": False, "passed_tests_reached_target": False,
                    "target_load_error": prepared["error"],
                    "details": f"Target loading/instrumentation failed in the sandbox: {prepared['error']}",
                }
            test_file_name = prepared["test_file_name"]
            telemetry_path.unlink(missing_ok=True)
            bootstrap_path = directory / ".codeguardian_node_bootstrap.mjs"
            bootstrap_path.write_text(_NODE_TARGET_BOOTSTRAP, encoding="utf-8")
            cmd.extend(["--import", bootstrap_path.resolve().as_uri()])
            env["CODEGUARDIAN_TARGET_SOURCE"] = str((directory / source_file_name).resolve())
            env["CODEGUARDIAN_TARGET_FORMAT"] = prepared["format"]
            env["CODEGUARDIAN_TARGET_TELEMETRY"] = str(telemetry_path.resolve())
        if source_file_name:
            cmd.extend(["--test-reporter=tap"])
        cmd.extend(["--test", test_file_name])
        try:
            res = subprocess.run(
                cmd,
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS,
                env=env,
            )
            output = (res.stdout + "\n" + res.stderr).strip()

            # Parse Node test output
            m_pass = re.search(r"(?:pass|passed)\s+(\d+)", output, re.IGNORECASE)
            m_fail = re.search(r"(?:fail|failed)\s+(\d+)", output, re.IGNORECASE)

            tap_pass = re.search(r"^#\s*pass\s+(\d+)\s*$", output, re.MULTILINE | re.IGNORECASE)
            tap_fail = re.search(r"^#\s*fail\s+(\d+)\s*$", output, re.MULTILINE | re.IGNORECASE)
            tests_passed = int(tap_pass.group(1)) if tap_pass else (int(m_pass.group(1)) if m_pass else 0)
            tests_failed = int(tap_fail.group(1)) if tap_fail else (int(m_fail.group(1)) if m_fail else 0)
            if tests_passed + tests_failed == 0:
                # Newer Node versions may use the spec reporter instead of TAP.
                tests_passed = len(re.findall(r"(?m)^\s*✔\s+", output))
                tests_failed = len(re.findall(r"(?m)^\s*[✖×]\s+", output))
            tests_collected = tests_passed + tests_failed

            passed = (res.returncode == 0) and (tests_failed == 0)

            if tests_collected == 0:
                status = ValidationStatus.NOT_ENOUGH_EVIDENCE if res.returncode == 0 else ValidationStatus.FAILED
                if res.returncode != 0:
                    tests_failed = tests_collected = 1
                passed = False
            elif tests_passed > 0 and tests_failed == 0:
                status = ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED
            elif tests_passed > 0 and tests_failed > 0:
                status = ValidationStatus.PARTIALLY_VERIFIED
                passed = False
            else:
                status = ValidationStatus.FAILED
                passed = False

            result = {
                "status": status,
                "passed": passed,
                "tests_passed": tests_passed,
                "tests_failed": tests_failed,
                "tests_collected": tests_collected,
                "per_test": [
                    {"name": f"node-test:{match.group(2)}", "passed": not bool(match.group(1))}
                    for match in re.finditer(r"(?m)^\s*(not )?ok\s+\d+\s+-\s+(.+?)\s*$", output)
                ],
                "output": output or ("Node completed successfully but discovered no tests." if res.returncode == 0 else "Node test runner failed without reporting test results.")
            }
            result = _with_target_telemetry(result, telemetry_path if source_file_name else None, output)
            if result.get("test_telemetry"):
                result["per_test"] = [
                    {"name": f"node-test:{row.get('name', index)}", "passed": bool(row.get("passed")),
                     "target_reached": bool(row.get("target_reached"))}
                    for index, row in enumerate(result["test_telemetry"].get("tests", []))
                ]
            return result
        except subprocess.TimeoutExpired:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE if source_file_name else ValidationStatus.FAILED,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0 if source_file_name else 1,
                "tests_collected": 0 if source_file_name else 1,
                "output": f"Node test execution timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s",
                "target_telemetry_supported": bool(source_file_name),
                "target_loaded": False,
                "target_reached": False,
                "failing_tests_reached_target": False,
                "passed_tests_reached_target": False,
                "details": "Node test execution timed out before the runner could confirm that a test reached the copied target. This is not regression evidence." if source_file_name else None,
            }
        except Exception as e:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "output": f"Node test execution error: {str(e)}"
            }

    @staticmethod
    def run_java_test(directory: Path, test_file_name: str, source_file_name: str) -> Dict[str, Any]:
        """Compile and execute Java test with javac + java -ea, with graceful fallback if missing."""
        javac = shutil.which("javac")
        java = shutil.which("java")

        if not javac or not java:
            return {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "tests_collected": 0,
                "output": "Java compiler ('javac') or runtime ('java') was not found in PATH.",
                "details": "Sandbox test runner requires a local JDK ('javac' and 'java') to compile and run Java tests."
            }

        try:
            # 1. Compile
            compile_files = [test_file_name]
            if source_file_name and source_file_name != test_file_name:
                compile_files.append(source_file_name)

            c_res = subprocess.run(
                [javac, "-cp", "."] + compile_files,
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS
            )
            if c_res.returncode != 0:
                # If compiler failed with NTSTATUS crash (broken shim) or produced no output, treat as unsupported compiler
                if c_res.returncode > 2000000000 or c_res.returncode < 0 or (not c_res.stderr.strip() and not c_res.stdout.strip()):
                    return {
                        "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                        "passed": False,
                        "tests_passed": 0,
                        "tests_failed": 0,
                        "tests_collected": 0,
                        "output": f"Java compiler ('{javac}') failed to execute on this host (exit code {c_res.returncode}).",
                        "details": "Local Java compiler ('javac') is not functional on host. Sandbox test execution deferred."
                    }
                return {
                    "status": ValidationStatus.FAILED,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_failed": 1,
                    "tests_collected": 1,
                    "output": f"Java Compilation Error:\n{c_res.stderr}\n{c_res.stdout}"
                }

            # 2. Execute with assertions enabled (-ea)
            class_name = Path(test_file_name).stem
            r_res = subprocess.run(
                [java, "-ea", "-cp", ".", class_name],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS
            )
            output = (r_res.stdout + "\n" + r_res.stderr).strip()
            passed = r_res.returncode == 0

            return {
                "status": ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED,
                "passed": passed,
                "tests_passed": 1 if passed else 0,
                "tests_failed": 0 if passed else 1,
                "tests_collected": 1,
                "output": output or ("Java tests executed successfully with assertions." if passed else "Java assertion error.")
            }
        except subprocess.TimeoutExpired:
            return {
                "status": ValidationStatus.FAILED,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 1,
                "output": f"Java test timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"
            }
        except Exception as e:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "output": f"Java test error: {str(e)}"
            }

    @staticmethod
    def run_cpp_test(directory: Path, test_file_name: str, source_file_name: str) -> Dict[str, Any]:
        """Compile and execute C++ test using g++ or clang++, with graceful fallback if missing."""
        compiler = shutil.which("g++") or shutil.which("clang++")

        if not compiler:
            return {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "tests_collected": 0,
                "output": "C++ compiler ('g++' or 'clang++') was not found in PATH.",
                "details": "Sandbox test runner requires a local C++ compiler ('g++' or 'clang++') to build and execute test harnesses."
            }

        binary_name = "test_runner.exe" if os.name == "nt" else "test_runner"
        try:
            # 1. Compile
            compile_cmd = [compiler, "-std=c++17", "-o", binary_name, test_file_name]
            if source_file_name and source_file_name != test_file_name:
                compile_cmd.append(source_file_name)

            c_res = subprocess.run(
                compile_cmd,
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS
            )
            if c_res.returncode != 0:
                return {
                    "status": ValidationStatus.FAILED,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_failed": 1,
                    "tests_collected": 1,
                    "output": f"C++ Compilation Error:\n{c_res.stderr}\n{c_res.stdout}"
                }

            # 2. Run
            bin_path = directory / binary_name
            r_res = subprocess.run(
                [str(bin_path)],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS
            )
            output = (r_res.stdout + "\n" + r_res.stderr).strip()
            passed = r_res.returncode == 0

            return {
                "status": ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED,
                "passed": passed,
                "tests_passed": 1 if passed else 0,
                "tests_failed": 0 if passed else 1,
                "tests_collected": 1,
                "output": output or ("C++ test assertions verified cleanly." if passed else "C++ test execution failed.")
            }
        except subprocess.TimeoutExpired:
            return {
                "status": ValidationStatus.FAILED,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 1,
                "output": f"C++ test timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"
            }
        except Exception as e:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "output": f"C++ test error: {str(e)}"
            }

    @staticmethod
    def run_c_test(directory: Path, test_file_name: str, source_file_name: str) -> Dict[str, Any]:
        """Compile and execute a C assertion harness using gcc or clang."""
        compiler = shutil.which("gcc") or shutil.which("clang")
        if not compiler:
            return {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX, "passed": False,
                "tests_passed": 0, "tests_failed": 0, "tests_collected": 0,
                "output": "C compiler ('gcc' or 'clang') was not found in PATH.",
                "details": "Install a local C compiler to run generated C test harnesses."
            }
        binary_name = "test_runner.exe" if os.name == "nt" else "test_runner"
        try:
            compile_cmd = [compiler, "-std=c11", "-o", binary_name, test_file_name]
            if source_file_name and source_file_name != test_file_name:
                compile_cmd.append(source_file_name)
            compiled = subprocess.run(compile_cmd, cwd=directory, capture_output=True, text=True,
                                      timeout=settings.EXECUTION_TIMEOUT_SECONDS)
            if compiled.returncode != 0:
                return {"status": ValidationStatus.FAILED, "passed": False, "tests_passed": 0,
                        "tests_failed": 1, "tests_collected": 1,
                        "output": f"C Compilation Error:\n{compiled.stderr}\n{compiled.stdout}"}
            executed = subprocess.run([str(directory / binary_name)], cwd=directory, capture_output=True,
                                      text=True, timeout=settings.EXECUTION_TIMEOUT_SECONDS)
            output = (executed.stdout + "\n" + executed.stderr).strip()
            passed = executed.returncode == 0
            return {"status": ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED,
                    "passed": passed, "tests_passed": int(passed), "tests_failed": int(not passed),
                    "tests_collected": 1, "output": output or ("C assertions passed." if passed else "C test execution failed.")}
        except subprocess.TimeoutExpired:
            return {"status": ValidationStatus.FAILED, "passed": False, "tests_passed": 0,
                    "tests_failed": 1, "tests_collected": 1,
                    "output": f"C test timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"}
        except Exception as exc:
            return {"status": ValidationStatus.NOT_ENOUGH_EVIDENCE, "passed": False,
                    "tests_passed": 0, "tests_failed": 0, "tests_collected": 0,
                    "output": f"C test error: {exc}"}

    @staticmethod
    def run_go_test(directory: Path, test_file_name: str, source_file_name: str = "") -> Dict[str, Any]:
        """Execute Go tests with 'go test', with graceful fallback if missing."""
        go_bin = shutil.which("go")

        if not go_bin:
            return {
                "status": ValidationStatus.NOT_SUPPORTED_IN_SANDBOX,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "tests_collected": 0,
                "output": "Go toolchain ('go') was not found in PATH.",
                "details": "Sandbox test runner requires a local Go installation to execute 'go test'."
            }

        try:
            # Keep generated tests in the same package as the copied source.
            source_path = directory / source_file_name if source_file_name else None
            test_path = directory / test_file_name
            if source_path and source_path.exists() and test_path.exists():
                source_text = source_path.read_text(encoding="utf-8")
                package_match = re.search(r"(?m)^\s*package\s+([A-Za-z_]\w*)", source_text)
                test_text = test_path.read_text(encoding="utf-8")
                if package_match:
                    test_text = re.sub(r"(?m)^\s*package\s+[A-Za-z_]\w*", f"package {package_match.group(1)}", test_text, count=1)
                    test_path.write_text(test_text, encoding="utf-8")
            # `go test .` requires module mode on modern Go installations. The
            # sandbox is disposable, so provide a minimal module when needed.
            if not (directory / "go.mod").exists():
                (directory / "go.mod").write_text("module codeguardian-sandbox\n\ngo 1.18\n", encoding="utf-8")
            res = subprocess.run(
                [go_bin, "test", "-v", "."],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=settings.EXECUTION_TIMEOUT_SECONDS
            )
            output = (res.stdout + "\n" + res.stderr).strip()

            tests_passed = output.count("--- PASS:")
            tests_failed = output.count("--- FAIL:")
            tests_collected = tests_passed + tests_failed
            passed = (res.returncode == 0)

            if tests_collected == 0:
                return {
                    "status": ValidationStatus.NOT_ENOUGH_EVIDENCE if passed else ValidationStatus.FAILED,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_failed": 0 if passed else 1,
                    "tests_collected": 0 if passed else 1,
                    "output": output or ("Go completed successfully but discovered no tests." if passed else "Go test failed without reporting results.")
                }

            return {
                "status": ValidationStatus.VERIFIED if passed else ValidationStatus.FAILED,
                "passed": passed,
                "tests_passed": tests_passed if tests_passed > 0 else (1 if passed else 0),
                "tests_failed": tests_failed,
                "tests_collected": max(1, tests_collected),
                "output": output
            }
        except subprocess.TimeoutExpired:
            return {
                "status": ValidationStatus.FAILED,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 1,
                "output": f"Go test timed out after {settings.EXECUTION_TIMEOUT_SECONDS}s"
            }
        except Exception as e:
            return {
                "status": ValidationStatus.NOT_ENOUGH_EVIDENCE,
                "passed": False,
                "tests_passed": 0,
                "tests_failed": 0,
                "output": f"Go test error: {str(e)}"
            }

