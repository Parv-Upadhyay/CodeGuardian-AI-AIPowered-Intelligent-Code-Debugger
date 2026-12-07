import asyncio
import shutil
import json

import pytest

from backend.analysis.static_analyzer import StaticAnalysisEngine
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.providers.mock_provider import MockAIProvider
from shared.taxonomy.categories import ValidationStatus


SAMPLE_WITH_SEVEN_ISSUES = '''\
const fs = require("fs");
const path = require("path");

function calculateAverage(values) {
  let sum = 0;
  for (let i = 0; i <= values.length; i++) {
    sum += values[i];
  }
  return sum / values.length;
}

function applyDiscount(price, discountPercent) {
  if (price < 0) {
    return 0;
  }
  return price - (price * discountPercent) / 100;
}

async function loadConfig(filePath) {
  const fullPath = path.join("/app/config", filePath);
  const raw = fs.promises.readFile(fullPath, "utf8");
  return JSON.parse(raw);
}

function recordOrder(orderId) {
  auditCount = auditCount + 1;
  return { id: orderId, auditCount };
}

module.exports = { calculateAverage, applyDiscount, loadConfig, recordOrder };
'''


def test_javascript_sample_reports_all_seven_actionable_findings():
    issues = StaticAnalysisEngine.analyze(
        SAMPLE_WITH_SEVEN_ISSUES, "Test-2.js", "test-project", language_id="javascript"
    )
    titles = {issue.title for issue in issues}

    assert len(issues) == 7
    assert any("Off-by-One Loop Boundary" in title for title in titles)
    assert any("Empty Collection" in title for title in titles)
    assert any("Discount Percentage" in title for title in titles)
    assert any("File Read Promise" in title for title in titles)
    assert any("JSON.parse" in title for title in titles)
    assert any("Path Traversal" in title for title in titles)
    assert any("undeclared variable 'auditCount'" in title for title in titles)


def test_javascript_analysis_keeps_distinct_findings_on_same_line():
    code = "const result = total / values.length; // don't skip a second analyzer finding on this line\n"
    issues = StaticAnalysisEngine.analyze(code, "same-line.js", "test-project", language_id="javascript")
    titles = {issue.title for issue in issues}
    assert "Possible Division by Zero for Empty Collection" in titles


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_offline_provider_repairs_and_validates_all_sample_findings():
    issues = StaticAnalysisEngine.analyze(
        SAMPLE_WITH_SEVEN_ISSUES, "Test-2.js", "test-project", language_id="javascript"
    )

    async def verify_each_issue():
        orchestrator = DebuggingOrchestrator(MockAIProvider())
        results = []
        for issue in issues:
            fix, validation, _, _ = await orchestrator.execute_repair_loop(
                issue, SAMPLE_WITH_SEVEN_ISSUES, mode="technical"
            )
            results.append((issue.title, bool(fix.replacement_code), validation.status, validation.details))
        return results

    results = asyncio.run(verify_each_issue())
    assert all(result[1] for result in results), results
    non_executable_test_titles = {
        "File Read Promise Used as File Contents",
        "JSON.parse Receives an Unresolved Promise",
    }
    for title, _has_fix, status, details in results:
        if title in non_executable_test_titles:
            assert status == ValidationStatus.NOT_ENOUGH_EVIDENCE, (title, status, details)
            assert "did not execute the copied target" in details.lower(), details
        else:
            assert status == ValidationStatus.NOT_ENOUGH_EVIDENCE, (title, status, details)
            assert any(reason in details.lower() for reason in ("preservation", "individually matched", "target")), details


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="A JDK is needed for Java sandbox validation")
def test_offline_provider_repairs_and_validates_java_array_boundary():
    source = '''\
class Sample {
  static int sum(int[] values) {
    int total = 0;
    for (int i = 0; i <= values.length; i++) {
      total += values[i];
    }
    return total;
  }
}
'''
    issues = StaticAnalysisEngine.analyze(source, "Sample.java", "test-project", language_id="java")
    issue = next(issue for issue in issues if "Off-by-One" in issue.title)

    async def verify():
        return await DebuggingOrchestrator(MockAIProvider()).execute_repair_loop(issue, source, mode="technical")

    fix, validation, _, _ = asyncio.run(verify())
    assert "i <= values.length" in fix.original_code
    assert "i < values.length" in fix.replacement_code
    assert validation.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, validation.details
    assert any(reason in validation.details.lower() for reason in ("preservation", "individually matched"))


@pytest.mark.parametrize(
    "file_path,source,loop_limit",
    [
        ("Sample.cpp", "for (int i = 0; i <= values.size(); ++i) { use(values[i]); }", "values.size"),
        ("sample.go", "for i := 0; i <= len(values); i++ { use(values[i]) }", "len(values)"),
    ],
)
def test_offline_mock_generates_language_syntax_for_boundary_repairs(file_path, source, loop_limit):
    provider = MockAIProvider()
    result = json.loads(provider._generate_dynamic_fix(
        "Off-by-One Loop Boundary", "Inclusive bound indexes past collection length.",
        source, "sample", "sample", file_path,
    ))
    assert result["original_code"]
    assert loop_limit in result["original_code"]
    assert "<=" not in result["replacement_code"]


def test_c_array_length_loop_is_reported_and_repaired_as_c():
    source = '''\
int sum(int *values, int length) {
  int total = 0;
  for (int i = 0; i <= length; i++) {
    total += values[i];
  }
  return total;
}
'''
    issues = StaticAnalysisEngine.analyze(source, "sample.c", "test-project", language_id="c")
    issue = next(issue for issue in issues if "Off-by-One" in issue.title)
    result = json.loads(MockAIProvider()._generate_dynamic_fix(
        issue.title, issue.root_cause, source, "sample", "sum", "sample.c"
    ))
    assert "i <= length" in result["original_code"]
    assert "i < length" in result["replacement_code"]
