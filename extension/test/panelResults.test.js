const test = require('node:test');
const assert = require('node:assert/strict');
const { PanelResults } = require('../out/services/panelResults');

test('sidebar restores the latest results for the selected file without leaking another file', () => {
  const results = new PanelResults();
  const issuesA = [{ issue_id: 'a' }];
  const issuesB = [{ issue_id: 'b' }];
  results.set('file:///a.js', issuesA, { deep_scan_status: 'completed' });
  results.set('file:///b.js', issuesB, { deep_scan_status: 'skipped' });

  assert.deepEqual(results.get('file:///a.js').issues, issuesA);
  assert.deepEqual(results.get('file:///b.js').issues, issuesB);
  assert.equal(results.get('file:///missing.js'), undefined);
});
