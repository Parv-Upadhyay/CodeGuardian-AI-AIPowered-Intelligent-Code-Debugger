const test = require('node:test');
const assert = require('node:assert/strict');
const { runSequentialFixAll } = require('../out/services/sequentialFixAll');

test('Fix All requests, previews, confirms, applies, and refreshes one fake-provider response at a time', async () => {
  const issues = [
    { issue_id: 'issue-1', title: 'First backend bug' },
    { issue_id: 'issue-2', title: 'Second backend bug' },
  ];
  const events = [];
  let active = 0;
  let maximumActive = 0;
  const summary = await runSequentialFixAll(() => issues, 5, async (issue) => {
    active++;
    maximumActive = Math.max(maximumActive, active);
    events.push(`request:${issue.issue_id}`);
    const fakeProviderResponse = {
      fix: { fix_id: `fix-${issue.issue_id}`, issue_id: issue.issue_id, original_code: 'old()', replacement_code: 'new()', diff_patch: '-old()\\n+new()', explanation: 'fake provider', iteration: 1 },
      validation: { status: issue.issue_id === 'issue-1' ? 'VERIFIED' : 'NOT_ENOUGH_EVIDENCE', tests_generated: 1, tests_passed: 1, static_checks_passed: true },
      tests: [], provider_used: 'fake-provider', model_used: 'fake-model',
    };
    events.push(`preview:${fakeProviderResponse.fix.issue_id}`);
    if (fakeProviderResponse.validation.status !== 'VERIFIED') {
      active--;
      return { outcome: 'skipped', reason: `validation ${fakeProviderResponse.validation.status}` };
    }
    events.push(`confirm:${issue.issue_id}`);
    events.push(`recheck:${issue.issue_id}`);
    events.push(`apply:${issue.issue_id}`);
    issues.splice(issues.findIndex((item) => item.issue_id === issue.issue_id), 1);
    events.push(`refresh:${issue.issue_id}`);
    active--;
    return { outcome: 'applied' };
  });

  assert.equal(maximumActive, 1);
  assert.deepEqual(events, ['request:issue-1', 'preview:issue-1', 'confirm:issue-1', 'recheck:issue-1', 'apply:issue-1', 'refresh:issue-1',
    'request:issue-2', 'preview:issue-2']);
  assert.equal(summary.applied, 1);
  assert.deepEqual(summary.skipped, ['Second backend bug: validation NOT_ENOUGH_EVIDENCE']);
  assert.equal(issues.length, 1);
});

test('Fix All stops after cancel or document interruption and records the skipped candidate', async () => {
  for (const outcome of ['cancelled', 'interrupted']) {
    const issues = [{ issue_id: outcome, title: 'Candidate' }];
    const summary = await runSequentialFixAll(() => issues, 5, async () => ({ outcome, reason: 'source changed or user cancelled', applied: outcome === 'interrupted' }));
    assert.equal(summary[outcome], true);
    assert.equal(summary.skipped.length, 1);
    assert.equal(summary.applied, outcome === 'interrupted' ? 1 : 0);
  }
});
