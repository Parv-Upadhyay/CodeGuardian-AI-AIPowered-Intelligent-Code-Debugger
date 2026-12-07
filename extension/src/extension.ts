import * as vscode from 'vscode';
import { CodeGuardianApiClient } from './services/apiClient';
import { CodeGuardianDiagnostics } from './diagnostics/diagnosticsProvider';
import { CodeGuardianCodeLensProvider } from './providers/codeLensProvider';
import { CodeGuardianPanelProvider } from './providers/panelViewProvider';
import { CodeGuardianInlineCompletionProvider } from './providers/inlineCompletionProvider';
import { registerCommands } from './commands/actions';
import { showOnboardingPanel } from './setup/onboarding';
import { BackendManager } from './services/backendManager';
import { isAnalyzableFile } from './services/fileEligibility';
import { mergeAnalysisIssues } from './services/mergeAnalysisIssues';
import { SaveScanCoordinator } from './services/saveScanCoordinator';

export function activate(context: vscode.ExtensionContext) {
    console.log('CodePilotGuardian AI is now active.');

    // ── First-run onboarding ────────────────────────────────────────────────
    const onboardingShown = context.globalState.get<boolean>('codeguardian.onboardingShown', false);
    if (!onboardingShown) {
        showOnboardingPanel(context);
        context.globalState.update('codeguardian.onboardingShown', true);
    }

    const apiClient = new CodeGuardianApiClient();
    const sessionId = `cg-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    apiClient.setSessionId(sessionId);
    const diagnostics = new CodeGuardianDiagnostics();
    const codeLens = new CodeGuardianCodeLensProvider();
    const panelProvider = new CodeGuardianPanelProvider(context.extensionUri);
    panelProvider.setActiveDocument(vscode.window.activeTextEditor?.document.uri.toString());
    const scanStatusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 99);
    scanStatusBar.command = 'codeguardian.openDashboard';
    scanStatusBar.show();
    context.subscriptions.push(scanStatusBar);
    const saveScans = new SaveScanCoordinator((state) => {
        panelProvider.updateSavedScanState(state);
        const document = vscode.workspace.textDocuments.find((item) => item.uri.toString() === state.documentKey);
        const freshness = state.outOfDate ? 'Results out of date until saved.'
            : state.phase === 'partial' || state.phase === 'failed' ? 'Static results are partial; AI scan did not complete.'
                : undefined;
        if (document) { diagnostics.updateDiagnostics(document.uri, state.issues, freshness); }
        if (vscode.window.activeTextEditor?.document.uri.toString() === state.documentKey) {
            codeLens.setIssues(state.issues, freshness ? freshness.replace(/\.$/, '') : '');
        }
        const fileName = state.fileName.split(/[\\/]/).pop() || state.fileName;
        const label = state.phase === 'scanning' ? `$(sync~spin) Scanning ${fileName}`
            : state.phase === 'dirty' ? `$(warning) ${fileName}: out of date`
                : state.phase === 'failed' ? `$(error) ${fileName}: scan failed`
                    : `$(shield) ${state.issues.length} issue(s) · scan ${state.scanCount}`;
        scanStatusBar.text = label;
        scanStatusBar.tooltip = `CodeGuardian AI — ${fileName}: ${state.phase}${state.error ? ` — ${state.error}` : ''}`;
    });
    saveScans.setActiveDocument(vscode.window.activeTextEditor?.document.uri.toString());

    // Register Webview Sidebar View
    context.subscriptions.push(
        vscode.window.registerWebviewViewProvider(CodeGuardianPanelProvider.viewType, panelProvider)
    );

    // Register CodeLens & Inline Ghost Completions for all supported languages
    const selector: vscode.DocumentSelector = [
        { scheme: 'file', language: 'python' },
        { scheme: 'file', language: 'javascript' },
        { scheme: 'file', language: 'typescript' },
        { scheme: 'file', language: 'javascriptreact' },
        { scheme: 'file', language: 'typescriptreact' },
        { scheme: 'file', language: 'java' },
        { scheme: 'file', language: 'cpp' },
        { scheme: 'file', language: 'c' },
        { scheme: 'file', language: 'go' },
        { scheme: 'file', language: 'rust' },
        { scheme: 'file', language: 'csharp' },
    ];
    context.subscriptions.push(
        vscode.languages.registerCodeLensProvider(selector, codeLens)
    );

    const inlineProvider = new CodeGuardianInlineCompletionProvider(apiClient);
    context.subscriptions.push(
        vscode.languages.registerInlineCompletionItemProvider(selector, inlineProvider)
    );

    // Register Diagnostics collection
    context.subscriptions.push(diagnostics);
    context.subscriptions.push(vscode.languages.registerCodeActionsProvider(selector, {
        provideCodeActions: (document, range, actionContext) => {
            const actions: vscode.CodeAction[] = [];
            for (const diagnostic of actionContext.diagnostics) {
                if (!diagnostic.code) { continue; }
                const issueId = String(diagnostic.code);
                if (!diagnostics.getIssueById(document.uri, issueId)) { continue; }
                const issue = diagnostics.getIssueById(document.uri, issueId);
                if (!issue) { continue; }
                const fix = panelProvider.getActiveFixResponse();
                const issueFix = fix?.fix?.issue_id === issue.issue_id ? fix : undefined;
                const addAction = (title: string, command: string, args: unknown[] = []) => {
                    const action = new vscode.CodeAction(`CodePilotGuardian AI: ${title}`, vscode.CodeActionKind.QuickFix);
                    action.diagnostics = [diagnostic];
                    action.command = { title: action.title, command, arguments: args };
                    actions.push(action);
                };
                addAction('Explain issue', 'codeguardian.explainBug', [issue]);
                addAction('Suggest & Validate Fix', 'codeguardian.suggestAndValidateFix', [issue, document.uri]);
                addAction('Suggest, Validate & Preview Fix (Tab to accept)', 'codeguardian.quickFixIssue', [document.uri, issueId]);
                addAction('Jump to issue', 'codeguardian.navigateToIssue', [issue]);
                if (issueFix) {
                    addAction('Preview current fix in file (Tab to accept)', 'codeguardian.applyFix', [issueFix, issue]);
                    addAction('Show fix in file', 'codeguardian.previewFix', [issueFix]);
                    addAction('Generate regression tests', 'codeguardian.generateTests', [issue]);
                }
                const inlineFix = codeLens.getActiveInlineFix();
                if (inlineFix?.issue.issue_id === issue.issue_id) {
                    addAction('Accept inline fix', 'codeguardian.acceptInlineFix');
                    addAction('Dismiss inline fix', 'codeguardian.dismissInlineFix');
                }
                addAction('Mark issue helpful', 'codeguardian.feedbackAccept', [issue]);
                addAction('Mark issue as false positive', 'codeguardian.feedbackReject', [issue]);
            }
            return actions;
        },
    }, { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }));

    // Register Command Actions
    registerCommands(context, apiClient, diagnostics, codeLens, panelProvider, sessionId);

    // ── Backend Status Bar ──────────────────────────────────────────────────
    const statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
    statusBar.text = '$(shield) CodePilotGuardian AI $(loading~spin)';
    statusBar.tooltip = 'CodePilotGuardian AI: Starting backend…';
    statusBar.command = 'codeguardian.openDashboard';
    statusBar.show();
    context.subscriptions.push(statusBar);

    // ── Real-time static analysis; repairs require an explicit request ───────
    // ── Auto-start backend ──────────────────────────────────────────────────
    const backendManager = new BackendManager(statusBar);
    context.subscriptions.push(backendManager);

    // ── Real-Time Debounced Static Bug Detection ────────────────────────────
    const debounceTimers = new Map<string, NodeJS.Timeout>();
    const analysisControllers = new Map<string, AbortController>();
    const saveControllers = new Map<string, AbortController>();
    let backendReady = false;

    const runSilentAnalysis = async (document: vscode.TextDocument, deepScan: boolean = false) => {
        if (!backendReady || !isAnalyzableFile(document.uri, document.fileName, document.languageId)) { return; }
        const lang = document.languageId;

        const text = document.getText();
        if (text.trim().length === 0) {
            diagnostics.updateDiagnostics(document.uri, []);
            if (vscode.window.activeTextEditor?.document.uri.toString() === document.uri.toString()) {
                codeLens.clearActiveInlineFix();
                codeLens.setIssues([]);
                panelProvider.updateIssues([], document.uri.toString());
            }
            return;
        }

        // Cancel any in-flight stale request before firing a new one
        const key = document.uri.toString();
        analysisControllers.get(key)?.abort();
        const controller = new AbortController();
        analysisControllers.set(key, controller);
        const signal = controller.signal;
        const version = document.version;

        try {
            const analysis = await apiClient.analyze(document.fileName, text, lang, signal, deepScan);
            if (signal.aborted || document.version !== version) { return; }
            const issues = mergeAnalysisIssues(analysis.issues);
            const scan = analysis.status;
            const model = [scan.provider_used, scan.model_used].filter(Boolean).join(' / ') || 'provider/model unknown';
            vscode.window.setStatusBarMessage(`CodePilotGuardian AI: ${issues.length} issue(s) | Static checks completed | Deep scan ${scan.deep_scan_status} | ${model}`, 10000);
            const isActiveDocument = panelProvider.getActiveDocumentKey() === key;
            const activeKey = panelProvider.getActiveDocumentKey() ?? '';
            const activeVersion = vscode.workspace.textDocuments.find((item) => item.uri.toString() === activeKey)?.version ?? -1;
            const acceptedStatus = panelProvider.updateScanStatus(analysis.status, key, version, analysis.deepScanRequested, activeKey, activeVersion);
            if (!acceptedStatus) { return; }
            diagnostics.updateDiagnostics(document.uri, issues);
            if (isActiveDocument) {
                codeLens.setIssues(issues);
            }
            panelProvider.updateIssues(issues, key);

            if (isActiveDocument && issues.length === 0) {
                codeLens.clearActiveInlineFix();
            }
        } catch (err: any) {
            if (err?.message?.includes('aborted') || err?.message?.includes('abort')) { return; }
            const active = vscode.window.activeTextEditor?.document;
            if (active?.uri.toString() === key && active.version === version) {
                panelProvider.updateScanStatus({ provider_used: 'unknown', deep_scan_status: 'failed', deep_scan_reason: `Analysis failed: ${err?.message || 'analysis request failed.'}`, analysis_failed: true }, key, version, deepScan, key, active.version);
            }
        }
    };

    // Listen for backend ready events to enable/disable live analysis
    context.subscriptions.push(
        backendManager.onBackendReady((healthy) => {
            backendReady = healthy;
            if (healthy) {
                // Analyse whatever file is currently open as soon as backend is up
                const editor = vscode.window.activeTextEditor;
                if (editor && saveScans.getState(editor.document.uri.toString()).phase === 'idle') { runSilentAnalysis(editor.document); }
                for (const document of vscode.workspace.textDocuments) {
                    if (document.uri.toString() !== editor?.document.uri.toString()
                        && saveScans.getState(document.uri.toString()).phase === 'idle') {
                        void runSilentAnalysis(document);
                    }
                }
            }
        })
    );

    context.subscriptions.push(
        vscode.workspace.onDidChangeTextDocument((event) => {
            if (event.contentChanges.length === 0) { return; }
            if (vscode.window.activeTextEditor?.document.uri.toString() === event.document.uri.toString()) {
                codeLens.clearActiveInlineFix();
            }
            const key = event.document.uri.toString();
            const timer = debounceTimers.get(key);
            if (timer) { clearTimeout(timer); debounceTimers.delete(key); }
            saveScans.markDirty(key);
            if (event.document.isDirty) {
                const stale = saveScans.getState(key);
                const freshness = 'Results out of date until saved.';
                diagnostics.updateDiagnostics(event.document.uri, stale.issues, freshness);
                if (vscode.window.activeTextEditor?.document.uri.toString() === key) {
                    codeLens.setIssues(stale.issues, 'Out of date');
                }
            }
            saveControllers.get(key)?.abort();
            analysisControllers.get(key)?.abort();
        })
    );

    context.subscriptions.push(
        vscode.workspace.onDidOpenTextDocument((document) => {
            if (saveScans.getState(document.uri.toString()).phase === 'idle') { void runSilentAnalysis(document); }
        }),
        vscode.workspace.onDidCloseTextDocument((document) => {
            const key = document.uri.toString();
            const timer = debounceTimers.get(key);
            if (timer) { clearTimeout(timer); debounceTimers.delete(key); }
            analysisControllers.get(key)?.abort();
            analysisControllers.delete(key);
            diagnostics.clear(document.uri);
        }),
        { dispose: () => {
            for (const timer of debounceTimers.values()) { clearTimeout(timer); }
            debounceTimers.clear();
            for (const controller of analysisControllers.values()) { controller.abort(); }
            analysisControllers.clear();
            for (const controller of saveControllers.values()) { controller.abort(); }
            saveControllers.clear();
        } },
    );

    context.subscriptions.push(
        vscode.window.onDidChangeActiveTextEditor((editor) => {
            codeLens.syncTabContext(editor);
            if (editor?.document) {
                panelProvider.setActiveDocument(editor.document.uri.toString());
                saveScans.setActiveDocument(editor.document.uri.toString());
                if (saveScans.getState(editor.document.uri.toString()).phase === 'idle') {
                    scanStatusBar.text = '$(shield) No saved scan';
                    scanStatusBar.tooltip = `CodeGuardian AI — ${editor.document.fileName} has no completed save scan.`;
                    runSilentAnalysis(editor.document, false);
                }
            }
        })
    );

    context.subscriptions.push(
        vscode.window.onDidChangeTextEditorSelection((event) => {
            if (event.textEditor === vscode.window.activeTextEditor) {
                codeLens.syncTabContext(event.textEditor);
            }
        })
    );

    context.subscriptions.push(
        vscode.workspace.onDidSaveTextDocument((document) => {
            if (!isAnalyzableFile(document.uri, document.fileName, document.languageId)) { return; }
            const key = document.uri.toString();
            const timer = debounceTimers.get(key);
            if (timer) { clearTimeout(timer); debounceTimers.delete(key); }
            analysisControllers.get(key)?.abort();
            saveControllers.get(key)?.abort();
            const controller = new AbortController();
            saveControllers.set(key, controller);
            const savedDocument = {
                key,
                fileName: document.fileName,
                version: document.version,
                content: document.getText(),
            };
            void saveScans.save(
                savedDocument,
                async (saved) => {
                    if (!backendReady) { throw new Error('Backend is unavailable or has an outdated version.'); }
                    const result = await apiClient.analyze(saved.fileName, saved.content, document.languageId, controller.signal, false);
                    return result.issues;
                },
                async (saved) => {
                    if (!await apiClient.hasRealAIProvider()) { return undefined; }
                    const result = await apiClient.analyze(saved.fileName, saved.content, document.languageId, controller.signal, true);
                    if (result.status.deep_scan_status === 'failed') {
                        throw new Error(result.status.deep_scan_reason || 'AI deep scan failed.');
                    }
                    return result.issues;
                },
            ).finally(() => {
                if (saveControllers.get(key) === controller) { saveControllers.delete(key); }
            });
        })
    );

    // Start the backend (non-blocking — status bar will update when ready)
    backendManager.start();

    // Analyze documents opened before the backend became ready.
    for (const document of vscode.workspace.textDocuments) {
        if (saveScans.getState(document.uri.toString()).phase === 'idle') { void runSilentAnalysis(document); }
    }
}

export function deactivate() {
    console.log('CodePilotGuardian AI deactivated.');
    // BackendManager.dispose() and all subscriptions cleaned up automatically
}
