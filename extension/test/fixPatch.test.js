const test = require('node:test');
const assert = require('node:assert/strict');
const { resolveSafeFixPatch } = require('../out/services/fixPatch');

function issue(id, start, end = start) {
  return { issue_id: id, location: { file_path: 'E:/work/sample.py', line_start: start, line_end: end } };
}
function response(id, original, replacement) {
  return { fix: { issue_id: id, original_code: original, replacement_code: replacement } };
}
function resolve(text, sourceIssue, fixResponse, version = 4, snapshotText = text, snapshotVersion = version, eol = '\n') {
  return resolveSafeFixPatch(text, version, eol, fixResponse, sourceIssue, { version: snapshotVersion, text: snapshotText });
}

test('matches CRLF source against LF model snippets and keeps CRLF plus source indentation', () => {
  const text = 'if ready:\r\n\treturn old\r\n';
  const patch = resolve(text, issue('bug-1', 1, 2), response('bug-1', 'if ready:\n\treturn old', 'if ready:\n\treturn new'), 4, text, 4, '\r\n');
  assert.ok(patch);
  assert.deepEqual([patch.startLine, patch.endLine, patch.startCharacter], [0, 1, 0]);
  assert.equal(patch.original, 'if ready:\r\n\treturn old');
  assert.equal(patch.replacement, 'if ready:\r\n\treturn new');
});

test('preserves LF and spaces when patching one exact indented source range', () => {
  const text = 'before\n    total = count\nafter\n';
  const patch = resolve(text, issue('bug-2', 2), response('bug-2', 'total = count', 'total = count + 1'));
  assert.ok(patch);
  assert.deepEqual([patch.startLine, patch.endLine, patch.original, patch.replacement], [1, 1, '    total = count', '    total = count + 1']);
});

test('preserves a tab-indented replacement and converts multiline replacement EOL', () => {
  const text = 'if ready:\n\treturn old\n';
  const patch = resolve(text, issue('bug-3', 1, 2), response('bug-3', 'if ready:\r\n\treturn old', 'if ready:\r\n\treturn new'));
  assert.ok(patch);
  assert.equal(patch.replacement, 'if ready:\n\treturn new');
});

test('rejects a wrong issue id, ambiguous snippet, unrelated issue line, and stale snapshot', () => {
  const text = 'target = 1\nother = 2\ntarget = 1\n';
  const wrongId = resolve(text, issue('bug-1', 1), response('bug-other', 'target = 1', 'target = 2'));
  const ambiguous = resolve(text, issue('bug-1', 1), response('bug-1', 'target = 1', 'target = 2'));
  const unrelated = resolve('first = 1\ntarget = 1\n', issue('bug-1', 1), response('bug-1', 'target = 1', 'target = 2'));
  const stale = resolve('target = 2\n', issue('bug-1', 1), response('bug-1', 'target = 1', 'target = 3'), 5, 'target = 1\n', 4);
  assert.equal(wrongId, undefined);
  assert.equal(ambiguous, undefined);
  assert.equal(unrelated, undefined);
  assert.equal(stale, undefined);
});
