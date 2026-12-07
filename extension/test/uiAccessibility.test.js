const test = require('node:test');
const assert = require('node:assert/strict');
const {
  getOneIssuePerLine,
  renderIssueCard,
  PANEL_ACCESSIBILITY_CSS,
  CODE_LENS_ACTION_LABELS,
} = require('../out/ui/accessibility');

test('CodeLens labels stay short and keep Fix before Explain', () => {
  assert.deepEqual(CODE_LENS_ACTION_LABELS, ['Fix', 'Explain']);
});

test('multiple findings on one source line produce one CodeLens issue target', () => {
  const findings = [
    { issue_id: 'first', location: { line_start: 7 } },
    { issue_id: 'second', location: { line_start: 7 } },
    { issue_id: 'third', location: { line_start: 9 } },
  ];
  assert.deepEqual(getOneIssuePerLine(findings).map((issue) => issue.issue_id), ['first', 'third']);
});

test('each issue card exposes actions and status without overflowing long titles', () => {
  const title = 'A very long diagnostic title that must wrap inside a narrow sidebar without hiding any controls';
  const html = renderIssueCard({
    id: 'issue-1', title, severity: 'ERROR', category: 'RUNTIME_ERROR', line: 4,
    selected: true, isProcessing: true, validationStatus: 'NOT_ENOUGH_EVIDENCE',
    validationReason: 'The generated test did not reproduce the reported problem.', hasFix: false,
  });
  assert.match(html, /Explain/);
  assert.match(html, /Suggest fix/);
  assert.match(html, /Apply fix/);
  assert.match(html, /aria-live="polite"/);
  assert.match(html, /Not confirmed - review before applying/);
  assert.doesNotMatch(html, /NOT_ENOUGH_EVIDENCE|VERIFIED|Verified/);
  assert.match(html, /generated test did not reproduce/);
  assert.match(html, /A very long diagnostic title/);
  assert.match(PANEL_ACCESSIBILITY_CSS, /flex-wrap:\s*wrap/);
  assert.match(PANEL_ACCESSIBILITY_CSS, /overflow-wrap:\s*anywhere/);
  assert.match(PANEL_ACCESSIBILITY_CSS, /@media\s*\(max-width:\s*320px\)/);
});

test('validation labels distinguish passed, failed, and unconfirmed generated tests', () => {
  const render = (validationStatus, validationReason) => renderIssueCard({
    id: 'issue-2', title: 'Issue', severity: 'WARNING', category: 'RUNTIME', line: 1,
    selected: false, isProcessing: false, validationStatus, validationReason, hasFix: true,
  });
  assert.match(render('VERIFIED', 'Tests passed.'), /Passed generated tests - review before applying/);
  assert.match(render('FAILED', 'Assertion failed.'), /Failed generated tests - review before applying/);
  assert.match(render('NOT_ENOUGH_EVIDENCE', 'No assertion reached the target.'), /Not confirmed - review before applying/);
  assert.doesNotMatch(render('VERIFIED', 'Tests passed.'), /VERIFIED|Verified/);
  assert.doesNotMatch(render('FAILED', 'Assertion failed.'), /FAILED/);
});
