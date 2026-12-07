# CodeGuardian AI — REST API Specification (v1)

Base URL: `http://127.0.0.1:8000/api/v1`

---

## 1. Analysis Endpoint

### `POST /api/v1/analyze`
Executes deterministic AST and static analysis on provided source code.

#### Request Body
```json
{
  "project_id": "my-project",
  "file_path": "demo.py",
  "code": "def discount(price, d):\n    if d > 100:\n        return price - (price * d / 100)\n    return price",
  "cursor_line": 2,
  "cursor_col": 8
}
```

#### Response (200 OK)
```json
{
  "issues": [
    {
      "issue_id": "cg-ast-a1b2c3d4",
      "project_id": "my-project",
      "location": {
        "file_path": "demo.py",
        "line_start": 2,
        "line_end": 2,
        "col_start": 4,
        "col_end": 24
      },
      "category": "LOGIC_ERROR",
      "severity": "ERROR",
      "confidence": "HIGH",
      "title": "Inverted Boundary Condition in Discount Logic",
      "description": "Condition 'd > 100' triggers discount subtraction only when discount exceeds 100%.",
      "root_cause": "The comparison operator is inverted (> 100 instead of <= 100).",
      "source": "AST",
      "status": "OPEN",
      "evidence": "    if d > 100:"
    }
  ],
  "total_issues": 1,
  "analysis_duration_ms": 2.45
}
```

---

## 2. Fix & Validation Endpoint

### `POST /api/v1/fixes/generate-and-validate`
Runs multi-agent reasoning, minimal patch synthesis, unit test generation, and sandbox verification.

#### Request Body
```json
{
  "project_id": "my-project",
  "issue_id": "cg-ast-a1b2c3d4",
  "file_path": "demo.py",
  "code": "def discount(price, d):\n    if d > 100:\n        return price - (price * d / 100)\n    return price"
}
```

#### Response (200 OK)
```json
{
  "fix": {
    "fix_id": "cg-fix-e5f6g7h8",
    "issue_id": "cg-ast-a1b2c3d4",
    "original_code": "    if discount > 100:\n        return price - (price * discount / 100)",
    "replacement_code": "    if 0 <= discount <= 100:\n        return price - (price * discount / 100)",
    "diff_patch": "--- original.py\n+++ fixed.py\n@@ -2,2 +2,2 @@\n-    if discount > 100:\n+    if 0 <= discount <= 100:\n         return price - (price * discount / 100)",
    "explanation": "Corrected inverted boundary condition: discount should be subtracted when 0 <= discount <= 100.",
    "side_effects": "Valid discounts between 0 and 100 will now correctly reduce the price.",
    "iteration": 1
  },
  "validation": {
    "validation_id": "cg-val-12345678",
    "fix_id": "cg-fix-e5f6g7h8",
    "status": "VERIFIED",
    "tests_generated": 1,
    "tests_passed": 1,
    "test_output": "test_codeguardian_regression.py::test_discount_normal PASSED [100%]\n1 passed in 0.05s",
    "static_checks_passed": true,
    "details": "Validation iteration 1/3 completed."
  },
  "tests": [
    {
      "test_id": "cg-test-87654321",
      "issue_id": "cg-ast-a1b2c3d4",
      "test_file_path": "test_codeguardian_regression.py",
      "test_code": "import pytest\nfrom demo import calculate_discount\n\ndef test_discount_normal():\n    assert calculate_discount(100, 20) == 80.0\n",
      "test_framework": "pytest",
      "test_type": "REGRESSION"
    }
  ]
}
```

---

## 3. Apply Fix Endpoint

### `POST /api/v1/fixes/apply`
Explicit developer action writing the verified replacement code to disk.

#### Request Body
```json
{
  "project_id": "my-project",
  "issue_id": "cg-ast-a1b2c3d4",
  "file_path": "demo.py",
  "code": "",
  "original_code": "    if discount > 100:\n        return price - (price * discount / 100)",
  "replacement_code": "    if 0 <= discount <= 100:\n        return price - (price * discount / 100)"
}
```

#### Response (200 OK)
```json
{
  "status": "SUCCESS",
  "message": "Successfully applied fix to demo.py"
}
```

---

## 4. Feedback Endpoint

### `POST /api/v1/feedback`
Records developer action: `ACCEPT`, `REJECT`, `NOT_USEFUL`, `FALSE_POSITIVE`, `ALREADY_FIXED`.

#### Request Body
```json
{
  "feedback_id": "fb-98765",
  "issue_id": "cg-ast-a1b2c3d4",
  "fix_id": "cg-fix-e5f6g7h8",
  "action": "ACCEPT",
  "comments": "Exact fix needed."
}
```

#### Response (200 OK)
```json
{
  "status": "RECORDED",
  "feedback_id": "fb-98765",
  "action": "ACCEPT"
}
```
