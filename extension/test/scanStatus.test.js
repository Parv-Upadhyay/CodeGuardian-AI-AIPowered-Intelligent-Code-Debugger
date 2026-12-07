const test = require('node:test');
const assert = require('node:assert/strict');
const { shouldApplyScanStatus } = require('../out/services/scanStatus');

test('static-only result cannot replace deep-scan status for the same document version', () => {
  const deepScan = { documentKey: 'file:///a.py', documentVersion: 7, deepScanRequested: true, status: { deep_scan_status: 'completed' } };
  const laterStatic = { documentKey: 'file:///a.py', documentVersion: 7, deepScanRequested: false, status: { deep_scan_status: 'skipped' } };
  assert.equal(shouldApplyScanStatus(deepScan, laterStatic, 'file:///a.py', 7), false);
});

test('static result applies after the document version changes', () => {
  const deepScan = { documentKey: 'file:///a.py', documentVersion: 7, deepScanRequested: true, status: { deep_scan_status: 'completed' } };
  const newStatic = { documentKey: 'file:///a.py', documentVersion: 8, deepScanRequested: false, status: { deep_scan_status: 'skipped' } };
  assert.equal(shouldApplyScanStatus(deepScan, newStatic, 'file:///a.py', 8), true);
});
