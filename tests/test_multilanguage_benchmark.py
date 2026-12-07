"""Small deterministic benchmark corpus for the languages marketed as supported."""
import pytest

from backend.analysis.static_analyzer import StaticAnalysisEngine
from backend.analysis.tree_sitter_engine import TreeSitterAnalysisEngine, normalize_language_id
from backend.agents.orchestrator import DebuggingOrchestrator
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel, ValidationStatus


BUGGY_FIXTURES = [
    ("python", "sample.py", "def read(xs):\n    for i in range(len(xs) + 1):\n        print(xs[i])\n", "Off-by-One"),
    ("javascript", "sample.js", "function read(xs) { for (let i = 0; i <= xs.length; i++) { console.log(xs[i]); } }\n", "Off-by-One"),
    ("typescript", "sample.ts", "function read(xs: number[]) { for (let i = 0; i <= xs.length; i++) { console.log(xs[i]); } }\n", "Off-by-One"),
    ("java", "Sample.java", "class Sample { void read(int[] xs) { for (int i = 0; i <= xs.length; i++) { System.out.println(xs[i]); } } }\n", "Off-by-One"),
    ("go", "sample.go", "package main\nfunc read(xs []int) { for i := 0; i <= len(xs); i++ { println(xs[i]) } }\n", "Off-by-One"),
    ("cpp", "sample.cpp", "void read(std::vector<int> xs) { for (int i = 0; i <= xs.size(); i++) { consume(xs[i]); } }\n", "Off-by-One"),
    ("c", "sample.c", "void read(int *xs, int length) { for (int i = 0; i <= length; i++) { consume(xs[i]); } }\n", "Off-by-One"),
    ("rust", "sample.rs", "fn read(xs: Vec<i32>) { for i in 0..=xs.len() { println!(\"{}\", xs[i]); } }\n", "Off-by-One"),
    ("csharp", "Sample.cs", "class Sample { void Read(int[] xs) { for (int i = 0; i <= xs.Length; i++) { System.Console.WriteLine(xs[i]); } } }\n", "Off-by-One"),
]


@pytest.mark.parametrize("language,path,source,title_fragment", BUGGY_FIXTURES)
def test_benchmark_detects_known_collection_boundary_bug(language, path, source, title_fragment):
    assert TreeSitterAnalysisEngine.is_supported(language, path)
    findings = StaticAnalysisEngine.analyze(source, path, "benchmark", language_id=language)
    assert any(title_fragment in issue.title for issue in findings), (language, [i.title for i in findings])
    for issue in findings:
        guidance = issue.fix_guidance
        assert guidance and guidance.summary and guidance.strategy and guidance.do_not_change


@pytest.mark.parametrize("language,path", [(x[0], x[1]) for x in BUGGY_FIXTURES])
def test_language_aliases_and_extensions_resolve(language, path):
    assert normalize_language_id(language, path) == language


def test_javascript_comment_and_string_examples_do_not_create_token_findings():
    source = '''// eval(userInput); value == other;\nconst text = "eval(userInput); value == other;";\nfunction safe(a, b) { return a === b; }\n'''
    issues = StaticAnalysisEngine.analyze(source, "safe.js", "benchmark", language_id="javascript")
    assert not any("Dynamic Code Execution" in issue.title or "Loose Equality" in issue.title for issue in issues)


def test_two_same_line_findings_keep_separate_columns_and_issue_ids():
    source = "function f(a, b, c, d, xs) { if (a == b && c == d) return xs[0] / xs.length; }\n"
    findings = StaticAnalysisEngine.analyze(source, "same.js", "benchmark", language_id="javascript")
    assert len({(i.title, i.location.col_start) for i in findings}) == len(findings)
    loose_equality = [issue for issue in findings if issue.title == "Use of Loose Equality (==)"]
    assert len(loose_equality) == 2
    assert loose_equality[0].location.col_start != loose_equality[1].location.col_start


def test_issue_contract_always_has_specific_structured_fix_direction():
    issue = DetectedIssue(
        issue_id="fixture", project_id="benchmark",
        location=IssueLocation(file_path="sample.rs", line_start=1, line_end=1),
        category=BugCategory.BOUNDARY_ERROR, severity=SeverityLevel.WARNING,
        confidence=ConfidenceLevel.HIGH, title="Index boundary error",
        description="An index may reach the collection length.",
    )
    assert issue.fix_guidance.summary
    assert "Index boundary error" in issue.fix_guidance.summary
    assert issue.fix_guidance.strategy
    assert issue.fix_guidance.do_not_change


def test_python_ast_benchmark_catches_common_runtime_defects_from_review_sample():
    source = '''\
def display(page_num: int):
    return "Page " + page_num

def extract(values):
    list_val = sorted(set(values))
    return list

def find(conn, invoice_id):
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM invoices WHERE id = ?")

def notify(message, queue=None):
    if list is None:
        queue = []
    queue.append(message)
'''
    findings = StaticAnalysisEngine.analyze(source, "sample.py", "benchmark", language_id="python")
    titles = {issue.title for issue in findings}
    assert "String and Number Concatenation TypeError" in titles
    assert "Return Uses Built-in 'list' Instead of Local Result" in titles
    assert "SQL Query Placeholders Have No Bound Parameters" in titles
    assert "None Guard Checks 'list' Instead of Parameter 'queue'" in titles


@pytest.mark.parametrize("result,expected", [
    ({"status": ValidationStatus.FAILED,
      "tests_failed": 1, "output": "AssertionError: expected 4, got 5"}, True),
    ({"status": ValidationStatus.FAILED,
      "tests_failed": 1, "output": "Java Compilation Error: cannot find symbol"}, False),
])
def test_baseline_needs_real_assertion_failure_not_compile_error(result, expected):
    assert DebuggingOrchestrator._demonstrates_regression_failure(result) is expected
