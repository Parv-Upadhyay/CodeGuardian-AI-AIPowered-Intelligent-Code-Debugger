const test = require('node:test');
const assert = require('node:assert/strict');
const { isAnalyzableFile } = require('../out/services/fileEligibility');

test('only real files with a supported language and matching extension are scanned', () => {
  assert.equal(isAnalyzableFile({ scheme: 'file' }, 'E:/project/app.py', 'python'), true);
  assert.equal(isAnalyzableFile({ scheme: 'file' }, 'E:/project/app.js', 'javascript'), true);
  assert.equal(isAnalyzableFile({ scheme: 'file' }, 'E:/project/query.sql', 'sql'), false);
  assert.equal(isAnalyzableFile({ scheme: 'file' }, 'E:/project/query.sql', 'javascript'), false);
  for (const scheme of ['untitled', 'output', 'git', 'vscode-diff']) {
    assert.equal(isAnalyzableFile({ scheme }, 'E:/project/app.py', 'python'), false, `${scheme} documents must not be scanned`);
  }
});
