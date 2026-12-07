const test = require('node:test');
const assert = require('node:assert/strict');
const { mergeAnalysisIssues } = require('../out/services/mergeAnalysisIssues');

function issue(issueId, title, category, start, end = start) {
  return { issue_id: issueId, project_id: 'fake-project', location: { file_path: 'E:/app.js', line_start: start, line_end: end, col_start: 0, col_end: 5 },
    category, severity: 'WARNING', confidence: 'MEDIUM', title, description: `${title} based on fake provider output.`,
    source: issueId.startsWith('static') ? 'static' : 'deep', status: 'OPEN' };
}

test('near-identical static and deep provider findings merge while distinct bugs remain separate', () => {
  const findings = [
    issue('static-1', 'Division by zero', 'DIVISION_BY_ZERO', 8),
    issue('deep-1', 'Division by zero can occur', 'DIVISION_BY_ZERO', 8),
    issue('static-2', 'Unchecked array index', 'INDEX_ERROR', 12),
    issue('deep-2', 'Unchecked array index access', 'INDEX_ERROR', 12),
    issue('static-3', 'SQL injection in query', 'SQL_INJECTION', 18),
    issue('deep-3', 'SQL injection in query construction', 'SQL_INJECTION', 18),
    issue('static-4', 'Missing await on promise', 'MISSING_AWAIT', 24),
    issue('deep-4', 'Missing await on promise result', 'MISSING_AWAIT', 24),
    issue('static-5', 'Unsafe null dereference', 'NULL_DEREFERENCE', 30),
  ];
  const merged = mergeAnalysisIssues(findings);
  assert.equal(merged.length, 5);
  assert.deepEqual(merged.map((item) => item.issue_id), ['static-1', 'static-2', 'static-3', 'static-4', 'static-5']);
  const distinctSameLine = mergeAnalysisIssues([
    issue('same-line-1', 'Unchecked array index', 'INDEX_ERROR', 12),
    issue('same-line-2', 'SQL injection in query', 'SQL_INJECTION', 12),
  ]);
  assert.equal(distinctSameLine.length, 2);
});
