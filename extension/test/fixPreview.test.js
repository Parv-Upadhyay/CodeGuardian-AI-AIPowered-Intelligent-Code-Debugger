const test = require('node:test');
const assert = require('node:assert/strict');
const { FixPreviewController, applyInPlaceFix } = require('../out/services/fixPreviewController');
const { buildFixPreviewLines } = require('../out/services/fixPreviewDecorations');

function makeHost(text = 'keep\nold code\nleave') {
  const state = { text, version: 1, context: false, shown: [], cleared: [], messages: [], edits: 0, completed: [], failShow: false };
  const host = {
    setPendingContext(pending) { state.context = pending; },
    show(request) { if (state.failShow) throw new Error('decoration failure'); state.shown.push(request); },
    clear(request) { state.cleared.push(request); },
    isCurrent(request) { return state.version === request.documentVersion && state.text.slice(5, 13) === request.original; },
    async apply(request) {
      state.edits++;
      state.text = state.text.slice(0, 5) + request.replacement + state.text.slice(13);
      state.version++;
      return true;
    },
    notify(message) { state.messages.push(message); },
    completed(request, outcome) { state.completed.push([request.issueId, outcome]); },
  };
  const controller = new FixPreviewController(host);
  const request = (issueId = 'issue-1') => ({
    editor: {}, documentKey: 'file:///sample.py', documentVersion: 1, issueId,
    range: { start: { line: 1, character: 0 }, end: { line: 1, character: 8 } },
    original: 'old code', replacement: 'new code',
  });
  return { state, controller, request };
}

async function letPreviewStart() { await new Promise((resolve) => setImmediate(resolve)); }

test('preview appears once, only one fix can be pending, and accept applies only its source range', async () => {
  const { state, controller, request } = makeHost();
  const completion = controller.begin(request());
  await letPreviewStart();
  assert.equal(state.context, true);
  assert.equal(state.shown.length, 1);
  assert.equal(await controller.begin(request('issue-2')), 'busy');
  assert.equal(state.text, 'keep\nold code\nleave');

  assert.equal(await controller.accept(), 'accepted');
  assert.equal(await completion, 'accepted');
  assert.equal(state.text, 'keep\nnew code\nleave');
  assert.equal(state.edits, 1);
  assert.equal(state.context, false);
  assert.deepEqual(state.completed, [['issue-1', 'accepted']]);
});

test('Esc rejects without changing source and clears the preview context', async () => {
  const { state, controller, request } = makeHost();
  const completion = controller.begin(request());
  await letPreviewStart();
  assert.equal(await controller.reject(), 'rejected');
  assert.equal(await completion, 'rejected');
  assert.equal(state.text, 'keep\nold code\nleave');
  assert.equal(state.edits, 0);
  assert.equal(state.context, false);
  assert.match(state.messages.at(-1), /file was not changed/);
});

test('editing, moving outside the exact range, and stale text cancel without applying', async () => {
  for (const cancel of [
    (controller) => controller.cancelForDocument('file:///sample.py'),
    (controller) => controller.cancelForCursor('file:///sample.py', 5),
  ]) {
    const { state, controller, request } = makeHost();
    const completion = controller.begin(request());
    await letPreviewStart();
    await cancel(controller);
    assert.equal(await completion, 'interrupted');
    assert.equal(state.text, 'keep\nold code\nleave');
    assert.equal(state.context, false);
  }

  const stale = makeHost();
  const completion = stale.controller.begin(stale.request());
  await letPreviewStart();
  stale.state.text = 'keep\nold code!\nleave';
  stale.state.version++;
  assert.equal(await stale.controller.accept(), 'stale');
  assert.equal(await completion, 'stale');
  assert.equal(stale.state.edits, 0);
});

test('a thrown preview decoration failure is caught, clears context, and settles the action', async () => {
  const { state, controller, request } = makeHost();
  state.failShow = true;
  const completion = controller.begin(request());
  assert.equal(await completion, 'failed');
  assert.equal(controller.hasPending(), false);
  assert.equal(state.context, false);
  assert.match(state.messages.at(-1), /remains available in the panel/);
  assert.equal(state.text, 'keep\nold code\nleave');
});

test('accept uses one editor edit transaction, so one undo restores the original text', async () => {
  const editor = {
    text: 'before old after',
    undo: [],
    edit(callback, options) {
      this.undo.push(this.text);
      const builder = { replace: ([start, end], replacement) => { this.text = this.text.slice(0, start) + replacement + this.text.slice(end); } };
      callback(builder);
      this.options = options;
      return Promise.resolve(true);
    },
  };
  assert.equal(await applyInPlaceFix(editor, [7, 10], 'new'), true);
  assert.equal(editor.text, 'before new after');
  assert.equal(editor.undo.length, 1);
  assert.deepEqual(editor.options, { undoStopBefore: true, undoStopAfter: true });
  editor.text = editor.undo.pop();
  assert.equal(editor.text, 'before old after');
});

test('decoration prototype emits struck-source-aligned replacement rows, including added lines', () => {
  assert.deepEqual(buildFixPreviewLines(3, 4, 'first\nsecond\nthird'), [
    { line: 3, text: '  + first' },
    { line: 4, text: '  + second' },
    { line: 4, text: '\n  + third' },
  ]);
});
