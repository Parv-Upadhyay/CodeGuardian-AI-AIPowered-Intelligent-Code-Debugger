const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');

function withVscodeStub(callback) {
  const Module = require('node:module');
  const originalLoad = Module._load;
  const outputLines = [];
  const executed = [];
  const providerModule = require.resolve('../out/providers/panelViewProvider');
  delete require.cache[providerModule];
  Module._load = function (request, parent, isMain) {
    if (request === 'vscode') return {
      window: { createOutputChannel: () => ({ appendLine: (line) => outputLines.push(line), show() {} }) },
      commands: { executeCommand: (...args) => executed.push(args) },
    };
    return originalLoad.call(this, request, parent, isMain);
  };
  try { return callback({ outputLines, executed }); }
  finally { Module._load = originalLoad; delete require.cache[providerModule]; }
}

function makeHarness(html) {
  const elements = new Map();
  const messages = [];
  const windowListeners = {};
  const documentListeners = {};
  class FakeElement {
    constructor(id) {
      this.id = id;
      this.textContent = id === 'cg-initial-state' ? '{}' : '';
      this.innerHTML = '';
      this.dataset = {};
      this.style = {};
      this.classList = { toggle() {}, add() {}, remove() {} };
    }
    closest(selector) { return this.matches?.[selector] || null; }
  }
  const context = {
    window: { acquireVsCodeApi: () => ({ postMessage: (payload) => messages.push(payload) }),
      addEventListener: (type, handler) => { windowListeners[type] = handler; } },
    document: {
      getElementById: (id) => { if (!elements.has(id)) elements.set(id, new FakeElement(id)); return elements.get(id); },
      addEventListener: (type, handler) => { documentListeners[type] = handler; },
    },
    Element: FakeElement,
    console,
  };
  const script = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/gi)][0]?.[1];
  assert.ok(script, 'webview HTML must contain the compiled panel script');
  vm.runInNewContext(script, context);
  return { context, elements, messages, windowListeners, documentListeners, FakeElement };
}

function backendIssue(id = 'issue-1', title = 'Avoid division by zero', line = 8) {
  return {
    issue_id: id, project_id: 'test-project',
    location: { file_path: 'E:/test/sample.py', line_start: line, line_end: line, col_start: 0, col_end: 4 },
    category: 'DIVISION_BY_ZERO', severity: 'ERROR', confidence: 'HIGH', title,
    description: 'A zero divisor can raise an exception.', root_cause: 'The divisor may be zero.',
    source: 'static', status: 'OPEN', evidence: 'x / y',
  };
}

function backendFix(issueId = 'issue-1', status = 'VERIFIED') {
  return {
    fix: { fix_id: 'fix-1', issue_id: issueId, original_code: 'x / y', replacement_code: 'safe_divide(x, y)',
      diff_patch: '-x / y\n+safe_divide(x, y)', explanation: 'Check the divisor.', side_effects: '', iteration: 1 },
    validation: { validation_id: 'validation-1', fix_id: 'fix-1', status, tests_generated: 1,
      tests_passed: status === 'VERIFIED' ? 1 : 0, static_checks_passed: status === 'VERIFIED', details: 'Fake provider validation result.' },
    tests: [], provider_used: 'fake-provider', model_used: 'fake-model',
  };
}

function makeProvider() {
  const { CodeGuardianPanelProvider } = require('../out/providers/panelViewProvider');
  const provider = new CodeGuardianPanelProvider({});
  provider.setActiveDocument('file-one');
  provider.updateIssues([backendIssue()], 'file-one');
  return provider;
}

function sendState(harness, state) {
  harness.windowListeners.message({ data: { type: 'stateUpdate', state } });
}

function clickCommand(harness, command, issueAction, issueId = 'issue-1') {
  const target = new harness.FakeElement('button');
  target.matches = {
    '[data-panel-command]': command ? Object.assign(new harness.FakeElement('button'), { dataset: { panelCommand: command } }) : null,
    '[data-issue-action]': issueAction ? Object.assign(new harness.FakeElement('button'), { dataset: { issueAction, issueId } }) : null,
    '[data-select-issue]': !command && !issueAction ? Object.assign(new harness.FakeElement('button'), { dataset: { selectIssue: issueId } }) : null,
  };
  harness.documentListeners.click({ target });
  return harness.messages.pop();
}

test('typed compiled webview renders every backend validation state without disabling other cards', () => {
  withVscodeStub(() => {
    const provider = makeProvider();
    const { html } = provider._getHtmlForWebview ? { html: provider._getHtmlForWebview() } : {};
    const harness = makeHarness(html);
    const plain = provider._buildState();
    sendState(harness, plain);
    assert.match(harness.elements.get('detail-panel').innerHTML, /Synthesize &amp; Validate Fix/);
    assert.match(plain.issue_cards_markup, /Apply fix disabled: no candidate fix exists/);

    provider.setIssueActionProgress('issue-1', true);
    sendState(harness, provider._buildState());
    assert.match(provider._buildState().issue_cards_markup, /disabled aria-label="Suggest fix disabled: a fix is already being generated"/);
    assert.match(harness.elements.get('detail-panel').innerHTML, /disabled aria-label="Synthesize and validate disabled/);
    assert.match(harness.elements.get('detail-panel').innerHTML, /in progress/);
    assert.equal(clickCommand(harness, 'requestFix').type, 'requestFix');

    for (const status of ['VERIFIED', 'NOT_ENOUGH_EVIDENCE', 'FAILED']) {
      provider.displayFixAndValidation(backendIssue(), backendFix('issue-1', status));
      assert.doesNotThrow(() => sendState(harness, provider._buildState()));
      const detail = harness.elements.get('detail-panel').innerHTML;
      if (status === 'VERIFIED') assert.match(detail, /Passed generated tests - review before applying/);
      if (status === 'NOT_ENOUGH_EVIDENCE') assert.match(detail, /Not confirmed - review before applying/);
      if (status === 'FAILED') assert.match(detail, /Failed generated tests - review before applying/);
      assert.equal(clickCommand(harness, 'applyFix').type, 'applyFix');
    }

    provider.setIssueActionError('issue-1', 'Fake provider rejected the request.');
    assert.match(provider._buildState().issue_cards_markup, /Fake provider rejected the request/);
    sendState(harness, provider._buildState());
    assert.match(harness.elements.get('detail-panel').innerHTML, /Fake provider rejected the request/);
    assert.equal(clickCommand(harness, 'requestFix').type, 'requestFix');
    provider.recordFixApplied(backendIssue());
    assert.match(provider._buildState().issue_cards_markup, /Fix applied/);
    sendState(harness, provider._buildState());
    assert.match(harness.elements.get('detail-panel').innerHTML, /Fix applied/);
    provider.setActiveDocument('file-two');
    provider.updateIssues([backendIssue('issue-2', 'Different bug', 12)], 'file-two');
    sendState(harness, provider._buildState());
    assert.match(harness.elements.get('issues-list').innerHTML, /Different bug/);
    assert.doesNotMatch(harness.elements.get('detail-panel').innerHTML, /Fake provider validation result/);

    const malformedSelectedIssue = { ...backendIssue('issue-2'), root_cause: undefined, description: { toString() { throw new Error('malformed card data'); } } };
    sendState(harness, { ...provider._buildState(), issues: [malformedSelectedIssue], issue: malformedSelectedIssue,
      issue_cards_markup: '<article>Healthy neighboring finding</article>', fix: null, validation: null });
    assert.match(harness.elements.get('issues-list').innerHTML, /Healthy neighboring finding/);
    assert.match(harness.elements.get('detail-panel').innerHTML, /Other findings remain available/);
    assert.match(harness.elements.get('webview-error').textContent, /Could not draw selected issue/);
  });
});

test('every panel button routes through the real compiled script without inline handlers', () => {
  withVscodeStub(() => {
    const provider = makeProvider();
    const html = provider._getHtmlForWebview();
    assert.doesNotMatch(html, /\sonclick=/i, 'CSP-safe webview has no inline event handlers');
    assert.match(html, /script-src 'nonce-[^']+'/);
    const harness = makeHarness(html);
    const commands = [
      'openSettings', 'sessionSummary', 'teamInsights', 'returnToWork', 'fixAll',
      'applyFix', 'previewFix', 'jumpToIssue', 'generateTests', 'requestFix',
    ];
    for (const command of commands) assert.equal(clickCommand(harness, command).type, command);
    for (const action of ['explain', 'suggest', 'apply']) {
      const payload = clickCommand(harness, undefined, action);
      assert.equal(payload.type, 'issueAction');
      assert.equal(payload.action, action);
    }
    const selectMessage = clickCommand(harness, undefined, undefined, 'issue-1');
    assert.equal(selectMessage.type, 'selectIssue');
    assert.equal(selectMessage.issueId, 'issue-1');
  });
});

test('panel host handles every inbound message and logs runtime errors', async () => {
  await withVscodeStub(async ({ executed, outputLines }) => {
    const provider = makeProvider();
    const messages = [
      'applyFix', 'previewFix', 'generateTests', 'requestFix', 'feedback', 'selectIssue', 'jumpToIssue',
      'returnToWork', 'openSettings', 'fixAll', 'sessionSummary', 'teamInsights', 'stateUpdate',
    ];
    for (const type of messages) await provider.handleWebviewMessage({ type, issueId: 'issue-1', action: 'Accept' });
    await provider.handleWebviewMessage({ type: 'issueAction', issueId: 'issue-1', action: 'explain' });
    await provider.handleWebviewMessage({ type: 'issueAction', issueId: 'issue-1', action: 'suggest' });
    await provider.handleWebviewMessage({ type: 'issueAction', issueId: 'issue-1', action: 'apply' });
    await provider.handleWebviewMessage({ type: 'webviewError', message: 'render failed', source: 'panel.js', line: 9, column: 3 });
    assert.ok(executed.some(([name]) => name === 'workbench.action.openSettings'));
    assert.ok(executed.some(([name]) => name === 'codeguardian.fixAll'));
    assert.ok(executed.some(([name]) => name === 'codeguardian.feedbackAccept'));
    assert.ok(executed.some(([name]) => name === 'codeguardian.explainBug'));
    assert.ok(outputLines.some((line) => /render failed \(panel.js:9:3\)/.test(line)));
  });
});
