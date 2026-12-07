const test = require('node:test');
const assert = require('node:assert/strict');
const { SaveScanCoordinator } = require('../out/services/saveScanCoordinator');

function issue(id, line) {
  return { issue_id: id, title: id, location: { file_path: '/a.py', line_start: line, line_end: line } };
}

function setup() {
  const updates = [];
  const coordinator = new SaveScanCoordinator((state) => updates.push(state));
  return { coordinator, updates };
}

test('a saved bug is shown with its current line and the file scan completes once', async () => {
  const { coordinator, updates } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'bug' }, async () => [issue('bug', 3)]);
  assert.equal(updates[0].phase, 'scanning');
  assert.equal(updates.at(-1).issues[0].location.line_start, 3);
  assert.equal(updates.at(-1).phase, 'complete');
  assert.equal(coordinator.scanCount, 1);
});

test('fixed issues disappear when the next save replaces the previous results', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'bug' }, async () => [issue('bug', 1)]);
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 2, content: 'fixed' }, async () => []);
  assert.deepEqual(coordinator.getState('file:///a.py').issues, []);
  assert.equal(coordinator.getState('file:///a.py').phase, 'complete');
});

test('a clean save reports zero issues as a successful scan', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'clean' }, async () => []);
  assert.equal(coordinator.getState('file:///a.py').issues.length, 0);
  assert.equal(coordinator.getState('file:///a.py').phase, 'complete');
  assert.equal(coordinator.scanCount, 1);
});

test('a failed scan reports an error and does not present old findings as current', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'old' }, async () => [issue('old', 1)]);
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 2, content: 'failed' }, async () => { throw new Error('provider unavailable'); });
  const state = coordinator.getState('file:///a.py');
  assert.equal(state.phase, 'failed');
  assert.match(state.error, /provider unavailable/);
  assert.equal(state.outOfDate, true);
  assert.equal(coordinator.scanCount, 2);
});

test('AI rate limits are reported explicitly and keep static findings marked partial', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save(
    { key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'source' },
    async () => [issue('static', 4)],
    async () => { throw new Error('API request failed with HTTP 429.'); },
  );
  const state = coordinator.getState('file:///a.py');
  assert.equal(state.phase, 'failed');
  assert.match(state.error, /rate limited/i);
  assert.deepEqual(state.issues.map((item) => item.issue_id), ['static']);
  assert.equal(state.outOfDate, false);
});

test('rapid saves allow only the newest saved content to update results', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  let finishFirst;
  const first = coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'old' }, () => new Promise((resolve) => { finishFirst = resolve; }));
  const second = coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 2, content: 'new' }, async () => [issue('new', 8)]);
  await second;
  finishFirst([issue('old', 2)]);
  await first;
  assert.deepEqual(coordinator.getState('file:///a.py').issues.map((item) => item.issue_id), ['new']);
  assert.equal(coordinator.scanCount, 1);
});

test('unsaved edits mark the saved results out of date until another save', async () => {
  const { coordinator } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'saved' }, async () => []);
  coordinator.markDirty('file:///a.py');
  assert.equal(coordinator.getState('file:///a.py').outOfDate, true);
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 2, content: 'saved again' }, async () => []);
  assert.equal(coordinator.getState('file:///a.py').outOfDate, false);
});

test('switching files restores that file results and background saves do not replace active state', async () => {
  const { coordinator, updates } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save({ key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'a' }, async () => [issue('a', 1)]);
  coordinator.setActiveDocument('file:///b.py');
  coordinator.setActiveDocument('file:///a.py');
  const beforeBackgroundSave = updates.length;
  await coordinator.save({ key: 'file:///b.py', fileName: 'b.py', version: 1, content: 'b' }, async () => [issue('b', 2)]);
  assert.equal(updates.length, beforeBackgroundSave);
  assert.deepEqual(coordinator.getState('file:///a.py').issues.map((item) => item.issue_id), ['a']);
  coordinator.setActiveDocument('file:///b.py');
  const lastUpdate = updates.at(-1);
  assert.equal(lastUpdate.fileName, 'b.py');
  assert.deepEqual(lastUpdate.issues.map((item) => item.issue_id), ['b']);
  coordinator.setActiveDocument('file:///a.py');
  assert.deepEqual(coordinator.getState('file:///a.py').issues.map((item) => item.issue_id), ['a']);
});

test('static and deep results count as one completed save scan', async () => {
  const { coordinator, updates } = setup();
  coordinator.setActiveDocument('file:///a.py');
  await coordinator.save(
    { key: 'file:///a.py', fileName: 'a.py', version: 1, content: 'source' },
    async () => [issue('static', 1)],
    async () => [issue('deep', 2)],
  );
  assert.equal(coordinator.getState('file:///a.py').issues.length, 2);
  assert.ok(updates.some((state) => state.phase === 'partial' && state.issues.length === 1));
  assert.equal(coordinator.scanCount, 1);
});
