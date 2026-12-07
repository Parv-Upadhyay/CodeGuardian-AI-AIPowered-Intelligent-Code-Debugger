const test = require('node:test');
const assert = require('node:assert/strict');
const Module = require('node:module');

function makeVscode(text = 'before\n    total = count\nafter\n') {
  const handlers = new Map();
  const listeners = { change: [], selection: [], active: [] };
  const createdDocuments = [];
  const executed = [];
  const messages = [];
  class Position { constructor(line, character) { this.line = line; this.character = character; } }
  class Range {
    constructor(startLine, startCharacter, endLine, endCharacter) {
      this.start = typeof startLine === 'object' ? startLine : new Position(startLine, startCharacter);
      this.end = typeof startLine === 'object' ? startCharacter : new Position(endLine, endCharacter);
    }
  }
  class Selection extends Range {}
  const document = {
    uri: { toString: () => 'file:///work/sample.py' }, fileName: 'E:\\work\\sample.py', languageId: 'python',
    version: 1, eol: 1,
    getText(range) {
      if (!range) return this.text;
      return this.text.slice(this.offsetAt(range.start), this.offsetAt(range.end));
    },
    offsetAt(position) {
      const lines = this.text.split('\n');
      let offset = 0;
      for (let i = 0; i < position.line; i++) offset += lines[i].length + 1;
      return offset + position.character;
    },
    lineAt(line) { return { text: this.text.split('\n')[line].replace(/\r$/, ''), range: new Range(line, 0, line, this.text.split('\n')[line].replace(/\r$/, '').length) }; },
    get lineCount() { return this.text.split('\n').length; },
    text,
  };
  const editor = {
    document, selection: new Selection(new Position(1, 0), new Position(1, 0)), decorations: [], undoHistory: [],
    throwOnDecoration: false,
    setDecorations(type, decorations) { if (this.throwOnDecoration) throw new Error('fake decoration failed'); this.decorations.push([type, decorations]); },
    revealRange() {},
    edit(callback, options) {
      this.undoHistory.push(document.text);
      this.editOptions = options;
      let replacement;
      let range;
      callback({ replace: (target, value) => { range = target; replacement = value; } });
      const start = document.offsetAt(range.start); const end = document.offsetAt(range.end);
      document.text = document.text.slice(0, start) + replacement + document.text.slice(end);
      document.version++;
      for (const listener of listeners.change) listener({ document, contentChanges: [{ range, text: replacement }] });
      return Promise.resolve(true);
    },
  };
  const vscode = {
    Position, Range, Selection, ThemeColor: class ThemeColor { constructor(value) { this.value = value; } },
    EndOfLine: { LF: 1, CRLF: 2 },
    OverviewRulerLane: { Full: 7, Right: 4 },
    TextEditorRevealType: { InCenter: 1, InCenterIfOutsideViewport: 2 },
    ProgressLocation: { Window: 1, Notification: 2 },
    window: {
      activeTextEditor: editor, visibleTextEditors: [editor],
      createTextEditorDecorationType: () => ({ dispose() {} }),
      createOutputChannel: () => ({ appendLine() {}, clear() {}, show() {} }),
      showInformationMessage: (message) => { messages.push(message); return Promise.resolve(); },
      showWarningMessage: (message) => { messages.push(message); return Promise.resolve(); },
      showErrorMessage: (message) => { messages.push(message); return Promise.resolve(); },
      showTextDocument: async () => editor,
      setStatusBarMessage: () => ({ dispose() {} }),
      withProgress: async (_options, callback) => callback({ report() {} }),
      onDidChangeTextEditorSelection: (callback) => { listeners.selection.push(callback); return { dispose() {} }; },
      onDidChangeActiveTextEditor: (callback) => { listeners.active.push(callback); return { dispose() {} }; },
    },
    workspace: {
      textDocuments: [document],
      getConfiguration: () => ({ get: (_key, fallback) => fallback }),
      openTextDocument: async (...args) => { createdDocuments.push(args); return document; },
      applyEdit: async () => true,
      onDidChangeTextDocument: (callback) => { listeners.change.push(callback); return { dispose() {} }; },
    },
    commands: {
      registerCommand: (name, callback) => { handlers.set(name, callback); return { dispose() {} }; },
      executeCommand: (name, ...args) => {
        executed.push([name, ...args]);
        if (name === 'setContext' || name === 'editor.action.inlineSuggest.hide') return Promise.resolve();
        if (handlers.has(name)) return handlers.get(name)(...args);
        return Promise.resolve();
      },
    },
  };
  return { vscode, handlers, document, editor, listeners, createdDocuments, executed, messages };
}

function issue() {
  return { issue_id: 'issue-1', title: 'Avoid stale total', location: { file_path: 'E:/work/sample.py', line_start: 2, line_end: 2, col_start: 0, col_end: 1 }, severity: 'ERROR', category: 'LOGIC' };
}
function fixResponse() {
  return { fix: { fix_id: 'fix-1', issue_id: 'issue-1', original_code: 'total = count', replacement_code: 'total = count + 1', explanation: 'Increment the value.', diff_patch: '-total = count\n+total = count + 1' }, validation: { status: 'VERIFIED', details: 'Generated test passed.' } };
}

async function withActionHarness(callback, options = {}) {
  const fixture = makeVscode();
  fixture.editor.throwOnDecoration = Boolean(options.throwOnDecoration);
  const originalLoad = Module._load;
  const actionsPath = require.resolve('../out/commands/actions');
  delete require.cache[actionsPath];
  Module._load = function (request, parent, isMain) {
    if (request === 'vscode') return fixture.vscode;
    return originalLoad.call(this, request, parent, isMain);
  };
  try {
    const { registerCommands, registerFixDocumentSnapshot } = require('../out/commands/actions');
    const storedIssue = issue();
    let activeFix;
    const panel = {
      displayFixAndValidation: (_issue, response) => { activeFix = response; },
      getActiveFixResponse: () => activeFix,
      getSelectedIssue: () => storedIssue,
      getIssues: () => [storedIssue],
      setSelectedIssue() {}, setIssueActionProgress() {}, setIssueActionError() {}, setFixPreviewMessage(_id, message) { this.previewMessage = message; },
      recordFixApplied() { this.applied = true; }, clearFixResponse() {}, updateIssues() {}, updateScanStatus: () => true,
      setHasSavedPosition() {}, setActiveDocument() {}, getActiveDocumentKey: () => storedIssue.location.file_path,
      getSavedScanState() {},
    };
    const diagnostics = { updateFixValidation() {}, clearFixValidation() {}, getIssueById: () => storedIssue, updateDiagnostics() {}, clear() {} };
    const codeLens = { setActiveInlineFix() {}, clearActiveInlineFix() {}, setIssues() {}, getActiveInlineFix: () => undefined, syncTabContext() {} };
    const response = fixResponse();
    registerFixDocumentSnapshot(response, fixture.document);
    const api = {
      suggestAndValidate: async () => response,
      recordFeedback: async () => {},
      getSessionSummary: async () => ({}), getTeamInsights: async () => ({}), getProjectId: () => 'test',
      analyze: async () => ({ issues: [], status: { provider_used: 'fake', deep_scan_status: 'completed' }, deepScanRequested: false }),
    };
    const context = { subscriptions: [] };
    registerCommands(context, api, diagnostics, codeLens, panel, 'test-session');
    await callback({ ...fixture, panel, issue: storedIssue, response, context });
  } finally {
    Module._load = originalLoad;
    delete require.cache[actionsPath];
  }
}

async function waitForPreview(h) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (h.editor.decorations.length >= 2) return;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.fail(`preview did not become active: ${h.messages.join(' | ')}`);
}

test('suggest, quick fix, apply, and preview actions stay in the original editor with no new document or diff', async () => {
  for (const action of ['suggestAndValidateFix', 'quickFixIssue', 'applyFix', 'previewFix', 'quickApplyFix']) {
    await withActionHarness(async (h) => {
      const run = action === 'suggestAndValidateFix' ? h.handlers.get('codeguardian.suggestAndValidateFix')(h.issue, h.document.uri)
        : action === 'quickFixIssue' ? h.handlers.get('codeguardian.quickFixIssue')(h.document.uri, h.issue.issue_id)
          : action === 'applyFix' ? (h.panel.displayFixAndValidation(h.issue, h.response), h.handlers.get('codeguardian.applyFix')(h.response, h.issue))
            : action === 'previewFix' ? (h.panel.displayFixAndValidation(h.issue, h.response), h.handlers.get('codeguardian.previewFix')(h.response))
              : h.handlers.get('codeguardian.quickApplyFix')();
      await waitForPreview(h);
      assert.equal(h.document.text, 'before\n    total = count\nafter\n', `${action} must not edit before Tab`);
      assert.equal(h.createdDocuments.length, 0, `${action} must not open a synthetic document`);
      assert.equal(h.executed.some(([command]) => command === 'vscode.diff'), false, `${action} must not open a diff`);
      assert.equal(h.handlers.has('codeguardian.acceptInlineFix'), true);
      await h.handlers.get('codeguardian.acceptInlineFix')();
      await run;
      assert.equal(h.document.text, 'before\n    total = count + 1\nafter\n', `${action} should edit only the matched line after Tab; messages=${h.messages.join(' | ')}; preview=${h.panel.previewMessage}`);
      assert.equal(h.editor.undoHistory.length, 1);
      assert.equal(h.panel.applied, true);
    });
  }
});

test('Esc rejects and a thrown decoration error leaves panel fix text and commands available', async () => {
  await withActionHarness(async (h) => {
    const run = h.handlers.get('codeguardian.suggestAndValidateFix')(h.issue, h.document.uri);
    await waitForPreview(h);
    await h.handlers.get('codeguardian.dismissInlineFix')();
    await run;
    assert.equal(h.document.text, 'before\n    total = count\nafter\n');
    assert.equal(h.handlers.has('codeguardian.analyzeCurrentFile'), true);
    assert.equal(h.handlers.has('codeguardian.explainBug'), true);
    await h.handlers.get('codeguardian.explainBug')(h.issue);
    assert.ok(h.executed.some(([command]) => command === 'codeguardian.panelView.focus'));
  });

  await withActionHarness(async (h) => {
    const run = h.handlers.get('codeguardian.suggestAndValidateFix')(h.issue, h.document.uri);
    await run;
    assert.equal(h.document.text, 'before\n    total = count\nafter\n');
    assert.equal(h.createdDocuments.length, 0);
    assert.equal(h.handlers.has('codeguardian.analyzeCurrentFile'), true);
    assert.ok(h.messages.some((message) => /Could not show the fix preview/.test(message)));
  }, { throwOnDecoration: true });
});
