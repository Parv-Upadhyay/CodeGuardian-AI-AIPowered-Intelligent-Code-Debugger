import * as vscode from 'vscode';
import { CodeGuardianApiClient, DetectedIssue, FixAndValidateResponse } from '../services/apiClient';
import { CodeGuardianDiagnostics } from '../diagnostics/diagnosticsProvider';
import { CodeGuardianCodeLensProvider } from '../providers/codeLensProvider';
import { CodeGuardianPanelProvider } from '../providers/panelViewProvider';
import { isAnalyzableFile } from '../services/fileEligibility';
import { mergeAnalysisIssues } from '../services/mergeAnalysisIssues';
import { runSequentialFixAll } from '../services/sequentialFixAll';
import { resolveSafeFixPatch } from '../services/fixPatch';
import { applyInPlaceFix, FixPreviewController, FixPreviewOutcome, FixPreviewRequest } from '../services/fixPreviewController';
import { buildFixPreviewLines } from '../services/fixPreviewDecorations';
import { setFixPreviewPending } from '../services/fixPreviewState';

interface SavedWorkingPosition {
    uri: vscode.Uri;
    position: vscode.Position;
    lineText: string;
    timestamp: number;
}
let savedWorkingPosition: SavedWorkingPosition | undefined;
const fixDocumentSnapshots = new WeakMap<FixAndValidateResponse, { version: number; text: string }>();

export function registerFixDocumentSnapshot(resp: FixAndValidateResponse, doc: vscode.TextDocument): void {
    fixDocumentSnapshots.set(resp, { version: doc.version, text: doc.getText() });
}

// Highlight decorations: orange/red for bug line, green for return-to-work line
const bugHighlightDecoration = vscode.window.createTextEditorDecorationType({
    backgroundColor: 'rgba(255, 87, 34, 0.28)',
    isWholeLine: true,
    border: '1px solid rgba(255, 87, 34, 0.75)',
    overviewRulerColor: 'rgba(255, 87, 34, 0.9)',
    overviewRulerLane: vscode.OverviewRulerLane.Full
});

const returnHighlightDecoration = vscode.window.createTextEditorDecorationType({
    backgroundColor: 'rgba(46, 125, 50, 0.25)',
    isWholeLine: true,
    border: '1px solid rgba(46, 125, 50, 0.8)',
    overviewRulerColor: 'rgba(46, 125, 50, 0.9)',
    overviewRulerLane: vscode.OverviewRulerLane.Full
});

export function registerCommands(
    context: vscode.ExtensionContext,
    apiClient: CodeGuardianApiClient,
    diagnostics: CodeGuardianDiagnostics,
    codeLens: CodeGuardianCodeLensProvider,
    panel: CodeGuardianPanelProvider,
    sessionId: string
) {
    const inFlightFixRequests = new Map<string, Promise<FixAndValidateResponse>>();
    const insightsOutput = vscode.window.createOutputChannel('CodePilotGuardian AI Insights');
    context.subscriptions.push(insightsOutput);

    const fetchFixDeduped = (
        issue: DetectedIssue,
        doc: vscode.TextDocument
    ): Promise<FixAndValidateResponse> => {
        const key = `${issue.issue_id}:technical:${doc.version}`;
        const existing = inFlightFixRequests.get(key);
        if (existing) { return existing; }

        const requestVersion = doc.version;
        const requestText = doc.getText();
        const req = apiClient
            .suggestAndValidate(issue.issue_id, doc.fileName, requestText, doc.languageId)
            .then((response) => {
                fixDocumentSnapshots.set(response, { version: requestVersion, text: requestText });
                diagnostics.updateFixValidation(
                    issue.issue_id,
                    response.validation.status,
                    response.validation.details || response.validation.test_output || 'No validation details were provided.',
                );
                return response;
            })
            .finally(() => inFlightFixRequests.delete(key));
        inFlightFixRequests.set(key, req);
        return req;
    };

    const originalCodeDecoration = vscode.window.createTextEditorDecorationType({
        backgroundColor: 'rgba(220, 80, 80, 0.10)',
        textDecoration: 'line-through; opacity: 0.62',
        overviewRulerColor: 'rgba(220, 80, 80, 0.8)',
        overviewRulerLane: vscode.OverviewRulerLane.Right,
    });
    const proposedCodeDecoration = vscode.window.createTextEditorDecorationType({
        after: { margin: '0 0 0 2em' },
    });
    const previewController = new FixPreviewController<vscode.TextEditor, vscode.Range>({
        setPendingContext: async (pending) => {
            await vscode.commands.executeCommand('setContext', 'codeguardian.fixPending', pending);
            setFixPreviewPending(pending);
        },
        show: (request) => {
            const editor = request.editor;
            const start = request.range.start.line;
            const end = request.range.end.line;
            const sourceRanges: vscode.Range[] = [];
            for (let line = start; line <= end; line++) {
                sourceRanges.push(new vscode.Range(line, 0, line, editor.document.lineAt(line).text.length));
            }
            editor.setDecorations(originalCodeDecoration, sourceRanges);
            const proposedLines = buildFixPreviewLines(start, end, request.replacement).map((item) => {
                const endCharacter = editor.document.lineAt(item.line).text.length;
                return {
                    range: new vscode.Range(item.line, endCharacter, item.line, endCharacter),
                    renderOptions: { after: {
                        contentText: item.text,
                        color: new vscode.ThemeColor('editorGhostText.foreground'),
                        backgroundColor: 'rgba(30, 110, 165, 0.16)',
                    } },
                };
            });
            editor.setDecorations(proposedCodeDecoration, proposedLines);
            editor.selection = new vscode.Selection(request.range.start, request.range.start);
            editor.revealRange(request.range, vscode.TextEditorRevealType.InCenterIfOutsideViewport);
            void Promise.resolve(vscode.commands.executeCommand('editor.action.inlineSuggest.hide')).catch(() => undefined);
        },
        clear: (request) => {
            request.editor.setDecorations(originalCodeDecoration, []);
            request.editor.setDecorations(proposedCodeDecoration, []);
        },
        isCurrent: (request) => {
            const { issue, response } = request.data as { issue: DetectedIssue; response: FixAndValidateResponse };
            const doc = request.editor.document;
            if (doc.uri.toString() !== request.documentKey || doc.version !== request.documentVersion
                || doc.getText(request.range) !== request.original) { return false; }
            const snapshot = fixDocumentSnapshots.get(response);
            const current = resolveSafeFixPatch(
                doc.getText(), doc.version, doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n', response, issue, snapshot,
            );
            return Boolean(current && current.startLine === request.range.start.line && current.endLine === request.range.end.line
                && current.endCharacter === request.range.end.character && current.replacement === request.replacement);
        },
        apply: (request) => applyInPlaceFix(request.editor, request.range, request.replacement),
        notify: (message) => { vscode.window.showInformationMessage(message); },
        completed: (request, outcome) => {
            const { issue, response } = request.data as { issue: DetectedIssue; response: FixAndValidateResponse };
            codeLens.clearActiveInlineFix();
            if (outcome === 'accepted') {
                panel.recordFixApplied(issue);
                diagnostics.clearFixValidation(issue.issue_id);
                void apiClient.recordFeedback(issue.issue_id, response.fix?.fix_id, 'ACCEPT').catch((error) => {
                    console.debug('CodeGuardian AI: Could not record accepted-fix feedback.', error);
                });
                panel.setFixPreviewMessage(issue.issue_id, 'Fix applied. Save the file to rescan.');
            } else if (outcome === 'rejected') {
                panel.setFixPreviewMessage(issue.issue_id, 'Preview dismissed. The file was not changed.');
            } else if (outcome === 'stale') {
                panel.setFixPreviewMessage(issue.issue_id, 'This fix is out of date. Request a fresh fix.');
            } else if (outcome === 'interrupted') {
                panel.setFixPreviewMessage(issue.issue_id, 'Preview cancelled. The file was not changed by this fix.');
            } else if (outcome === 'failed') {
                panel.setIssueActionError(issue.issue_id, 'Could not show or apply this preview. The proposed fix remains visible in the panel.');
            }
        },
    });

    const pathKey = (value: string) => value.replace(/[\\/]+/g, '\\').toLowerCase();
    const findVisibleIssueEditor = (issue: DetectedIssue, preferredUri?: vscode.Uri): vscode.TextEditor | undefined => {
        const targetPath = pathKey(issue.location.file_path || '');
        return vscode.window.visibleTextEditors.find((editor) =>
            (!targetPath || pathKey(editor.document.fileName) === targetPath)
            && (!preferredUri || editor.document.uri.toString() === preferredUri.toString()));
    };

    const resolvePreviewRequest = (
        editor: vscode.TextEditor,
        issue: DetectedIssue,
        response: FixAndValidateResponse,
    ): FixPreviewRequest<vscode.TextEditor, vscode.Range> | undefined => {
        const doc = editor.document;
        if (!response.fix || response.fix.issue_id !== issue.issue_id
            || pathKey(doc.fileName) !== pathKey(issue.location.file_path || doc.fileName)) { return undefined; }
        const resolved = resolveSafeFixPatch(
            doc.getText(), doc.version, doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n',
            response, issue, fixDocumentSnapshots.get(response),
        );
        if (!resolved) { return undefined; }
        const range = new vscode.Range(
            new vscode.Position(resolved.startLine, 0),
            new vscode.Position(resolved.endLine, resolved.endCharacter),
        );
        return {
            editor,
            documentKey: doc.uri.toString(),
            documentVersion: doc.version,
            issueId: issue.issue_id,
            range,
            original: resolved.original,
            replacement: resolved.replacement,
            data: { issue, response },
        };
    };

    const previewFixInSource = (
        editor: vscode.TextEditor,
        issue: DetectedIssue,
        response: FixAndValidateResponse,
    ): Promise<FixPreviewOutcome> => {
        const request = resolvePreviewRequest(editor, issue, response);
        if (!request) {
            panel.setFixPreviewMessage(issue.issue_id, 'Fix is out of date or its source is not a unique match. Request a fresh fix.');
            vscode.window.showWarningMessage('Could not preview this fix safely. The proposed fix remains visible in the panel.');
            return Promise.resolve('stale');
        }
        panel.setFixPreviewMessage(issue.issue_id, 'Preview active: Tab to accept · Esc to reject.');
        codeLens.setActiveInlineFix(issue, response);
        return previewController.begin(request);
    };

    context.subscriptions.push(
        vscode.workspace.onDidChangeTextDocument((event) => {
            if (event.contentChanges.length) { void previewController.cancelForDocument(event.document.uri.toString()); }
        }),
        vscode.window.onDidChangeTextEditorSelection((event) => {
            if (event.textEditor === vscode.window.activeTextEditor) {
                void previewController.cancelForCursor(event.textEditor.document.uri.toString(), event.selections[0]?.active.line ?? -1);
            }
        }),
        vscode.window.onDidChangeActiveTextEditor((editor) => {
            void previewController.cancelForEditor(editor?.document.uri.toString());
        }),
        { dispose: () => {
            void previewController.dispose();
            originalCodeDecoration.dispose();
            proposedCodeDecoration.dispose();
            setFixPreviewPending(false);
        } },
    );

    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.quickFixIssue', async (uri?: vscode.Uri, issueId?: string) => {
            const issue = uri && issueId
                ? diagnostics.getIssueById(uri, issueId)
                : panel.getSelectedIssue();
            if (!issue) {
                vscode.window.showInformationMessage(uri && issueId ? 'Issue is no longer current. Reanalyze the file.' : 'Select an issue first.');
                return;
            }
            const editor = findVisibleIssueEditor(issue, uri);
            if (!editor) {
                panel.setIssueActionError(issue.issue_id, 'Open the issue file to preview this fix in place. No new editor tab was opened.');
                vscode.window.showInformationMessage('Open the issue file, then request the fix again.');
                return;
            }
            if (vscode.window.activeTextEditor !== editor) {
                await vscode.window.showTextDocument(editor.document, { viewColumn: editor.viewColumn, preserveFocus: false });
            }
            panel.setIssueActionProgress(issue.issue_id, true);
            try {
                const response = await fetchFixDeduped(issue, editor.document);
                panel.displayFixAndValidation(issue, response);
                panel.setIssueActionProgress(issue.issue_id, false);
                await previewFixInSource(editor, issue, response);
            } catch (error: any) {
                panel.setIssueActionError(issue.issue_id, 'Could not preview the fix. The proposed code remains visible in the panel.');
                vscode.window.showWarningMessage('Could not preview the fix. Review the proposed code in the panel.');
            } finally {
                panel.setIssueActionProgress(issue.issue_id, false);
            }
        }),
    );
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.showSessionSummary', async () => {
            try {
                const summary = await apiClient.getSessionSummary(sessionId);
                const lines = [
                    `Session: ${summary.session_id}`,
                    `Started: ${summary.start_time ?? 'unknown'}`,
                    `Issues: ${summary.total_issues ?? 0}`,
                    'Time saved: not measured',
                    '',
                    ...(summary.issues ?? []).map((item: any) =>
                        `${item.severity} · ${item.title} · ${item.final_outcome} · ${item.proposed_fixes?.length ?? 0} fix suggestion(s)`),
                ];
                insightsOutput.clear();
                insightsOutput.appendLine(lines.join('\n'));
                insightsOutput.show(true);
            } catch (error: any) {
                vscode.window.showErrorMessage(`CodePilotGuardian AI could not load the session summary: ${error?.message ?? error}`);
            }
        }),
        vscode.commands.registerCommand('codeguardian.showTeamInsights', async () => {
            try {
                const projectId = apiClient.getProjectId();
                const insights = await apiClient.getTeamInsights(projectId);
                const categories = (insights.top_bug_categories ?? []).map((item: any) =>
                    `${item.category}: ${item.count}`).join('\n');
                insightsOutput.clear();
                insightsOutput.appendLine(`Project: ${insights.project_id ?? projectId}`);
                insightsOutput.appendLine(`Issues recorded: ${insights.total_bugs_detected ?? 0}`);
                insightsOutput.appendLine(`Fix acceptance rate: ${insights.fix_acceptance_rate_percent ?? 0}%`);
                insightsOutput.appendLine(`Fixes reviewed: ${insights.total_fixes_reviewed ?? 0}`);
                insightsOutput.appendLine('Time saved: not measured');
                insightsOutput.appendLine('');
                insightsOutput.appendLine('Issue categories:');
                insightsOutput.appendLine(categories || 'No category data yet.');
                insightsOutput.show(true);
            } catch (error: any) {
                vscode.window.showErrorMessage(`CodePilotGuardian AI could not load team insights: ${error?.message ?? error}`);
            }
        }),
    );
    // 1. Analyze File
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.analyzeCurrentFile', async () => {
            const editor = vscode.window.activeTextEditor;
            if (!editor) {
                vscode.window.showInformationMessage('Open a code file to analyze with CodePilotGuardian AI.');
                return;
            }

            const doc = editor.document;
            if (!isAnalyzableFile(doc.uri, doc.fileName, doc.languageId)) {
                vscode.window.showInformationMessage('CodePilotGuardian AI scans supported source files, not previews, diffs, or output documents.');
                return;
            }
            const code = doc.getText();
            const filePath = doc.fileName;
            const documentKey = doc.uri.toString();
            const documentVersion = doc.version;

            await vscode.window.withProgress(
                {
                    location: vscode.ProgressLocation.Notification,
                    title: 'CodePilotGuardian AI: Analyzing code for potential bugs...',
                    cancellable: false,
                },
                async () => {
                    try {
                        const analysis = await apiClient.analyze(filePath, code, doc.languageId, undefined, true);
                        if (doc.version !== documentVersion || vscode.window.activeTextEditor?.document.uri.toString() !== documentKey) {
                            vscode.window.showInformationMessage('CodePilotGuardian AI: The document changed during analysis. Run the command again for current results.');
                            return;
                        }
                        const issues = mergeAnalysisIssues(analysis.issues);
                        const acceptedStatus = panel.updateScanStatus(analysis.status, documentKey, documentVersion, analysis.deepScanRequested, documentKey, doc.version);
                        if (!acceptedStatus) { return; }
                        diagnostics.updateDiagnostics(doc.uri, issues);
                        codeLens.setIssues(issues);
                        panel.updateIssues(issues, documentKey);

                        const scan = analysis.status;
                        const model = [scan.provider_used, scan.model_used].filter(Boolean).join(' / ') || 'provider/model unknown';
                        vscode.window.setStatusBarMessage(`CodePilotGuardian AI: ${issues.length} issue(s) | Static checks completed | Deep scan ${scan.deep_scan_status} | ${model}`, 10000);
                        if (issues.length === 0) {
                            const message = scan.deep_scan_status === 'completed'
                                ? `0 issues. Static checks and deep scan completed (${model}).`
                                : scan.deep_scan_status === 'failed'
                                    ? `0 issues. Static checks completed; deep scan failed (${model}): ${scan.deep_scan_reason || 'Reason unavailable.'}`
                                    : `0 issues. Static checks completed; deep scan skipped (${model}): ${scan.deep_scan_reason || 'Only static checks ran.'}`;
                            vscode.window.showInformationMessage(`CodePilotGuardian AI: ${message}`);
                        } else {
                            vscode.window.showWarningMessage(
                                `CodePilotGuardian AI: ${issues.length} issue(s). Static checks completed; deep scan ${scan.deep_scan_status} (${model})${scan.deep_scan_reason ? `: ${scan.deep_scan_reason}` : ''}. Check inline squiggles or sidebar.`
                            );
                        }
                    } catch (err: any) {
                        const reason = `Analysis failed: ${err?.message || 'analysis request failed.'}`;
                        const active = vscode.window.activeTextEditor?.document;
                        panel.updateScanStatus(
                            { provider_used: 'unknown', deep_scan_status: 'failed', deep_scan_reason: reason, analysis_failed: true },
                            documentKey,
                            documentVersion,
                            true,
                            active?.uri.toString() ?? '',
                            active?.version ?? -1,
                        );
                        vscode.window.showErrorMessage(`CodePilotGuardian AI: ${reason}`);
                    }
                }
            );
        })
    );

    // 2. Explain Bug
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.explainBug', async (issue?: DetectedIssue) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (!targetIssue) {
                vscode.window.showInformationMessage('Select an issue first.');
                return;
            }
            panel.setSelectedIssue(targetIssue);
            await vscode.commands.executeCommand('codeguardian.panelView.focus');
        })
    );

    // 3. Suggest & Validate Fix
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.suggestAndValidateFix', async (issue?: DetectedIssue, targetUri?: vscode.Uri) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (!targetIssue) {
                vscode.window.showInformationMessage('Select an issue first.');
                return;
            }

            const editor = findVisibleIssueEditor(targetIssue, targetUri);
            if (!editor) {
                panel.setIssueActionError(targetIssue.issue_id, 'Open the issue file to preview its fix in place. No new editor tab was opened.');
                vscode.window.showInformationMessage('Open the issue file, then request the fix again.');
                return;
            }
            if (vscode.window.activeTextEditor !== editor) {
                await vscode.window.showTextDocument(editor.document, { viewColumn: editor.viewColumn, preserveFocus: false });
            }

            panel.setSelectedIssue(targetIssue);
            panel.setIssueActionProgress(targetIssue.issue_id, true);
            try {
                const response: FixAndValidateResponse = await fetchFixDeduped(targetIssue, editor.document);
                panel.displayFixAndValidation(targetIssue, response);
                panel.setIssueActionProgress(targetIssue.issue_id, false);
                await previewFixInSource(editor, targetIssue, response);
            } catch (error: any) {
                panel.setIssueActionError(targetIssue.issue_id, 'Could not preview the fix. The proposed code remains visible in the panel.');
                vscode.window.showWarningMessage('Could not preview the fix. Review the proposed code in the panel.');
            } finally {
                panel.setIssueActionProgress(targetIssue.issue_id, false);
            }
        })
    );

    // 4. Apply Fix opens a safe in-place preview; Tab accepts it.
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.applyFix', async (resp?: FixAndValidateResponse, issue?: DetectedIssue) => {
            const response = resp || panel.getActiveFixResponse();
            if (!response?.fix) {
                vscode.window.showInformationMessage('No suggested fix is ready to preview.');
                return;
            }
            const targetIssue = issue || panel.getIssues().find((candidate) => candidate.issue_id === response.fix?.issue_id);
            if (!targetIssue || targetIssue.issue_id !== response.fix.issue_id) {
                vscode.window.showInformationMessage('Select the issue that owns this fix.');
                return;
            }
            const editor = findVisibleIssueEditor(targetIssue);
            if (!editor) {
                panel.setFixPreviewMessage(targetIssue.issue_id, 'Open the issue file to preview this fix in place. No new editor tab was opened.');
                vscode.window.showInformationMessage('Open the issue file to preview this fix in place.');
                return;
            }
            try {
                if (vscode.window.activeTextEditor !== editor) {
                    await vscode.window.showTextDocument(editor.document, { viewColumn: editor.viewColumn, preserveFocus: false });
                }
                await previewFixInSource(editor, targetIssue, response);
            } catch {
                panel.setIssueActionError(targetIssue.issue_id, 'Could not preview the fix. The proposed code remains visible in the panel.');
                vscode.window.showWarningMessage('Could not preview the fix. Review the proposed code in the panel.');
            }
        })
    );

    // 5. Preview Fix in the original source file.
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.previewFix', async (resp?: FixAndValidateResponse) => {
            const response = resp || panel.getActiveFixResponse();
            if (!response?.fix) {
                vscode.window.showInformationMessage('No suggested fix is ready to preview.');
                return;
            }
            const issue = panel.getIssues().find((candidate) => candidate.issue_id === response.fix?.issue_id);
            const editor = issue ? findVisibleIssueEditor(issue) : undefined;
            if (!issue || !editor) {
                if (issue) { panel.setFixPreviewMessage(issue.issue_id, 'Open the issue file to preview this fix in place. No new editor tab was opened.'); }
                vscode.window.showInformationMessage('Open the issue file to preview this fix in place.');
                return;
            }
            try { await previewFixInSource(editor, issue, response); }
            catch {
                panel.setIssueActionError(issue.issue_id, 'Could not preview the fix. The proposed code remains visible in the panel.');
                vscode.window.showWarningMessage('Could not preview the fix. Review the proposed code in the panel.');
            }
        })
    );

    // 6. Generate Regression Tests
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.generateTests', async (issue?: DetectedIssue) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (!targetIssue) {
                vscode.window.showInformationMessage('Select an issue first.');
                return;
            }
            const response = panel.getActiveFixResponse();
            if (!response || response.fix.issue_id !== targetIssue.issue_id) {
                vscode.window.showInformationMessage('Suggest a fix for this issue first.');
                return;
            }

            let editor = vscode.window.activeTextEditor;
            if (!editor || editor.document.fileName !== targetIssue.location.file_path) {
                const document = await vscode.workspace.openTextDocument(targetIssue.location.file_path);
                editor = await vscode.window.showTextDocument(document, { preview: false });
            }
            await vscode.window.withProgress(
                { location: vscode.ProgressLocation.Window, title: 'Generating regression tests', cancellable: false },
                async () => {
                    try {
                        const content = (response.tests ?? []).map((test) => test.test_code).filter(Boolean).join('\n\n') || response.unit_tests || '';
                        if (!content.trim()) {
                            panel.setIssueActionError(targetIssue.issue_id, 'No executable regression test was generated.');
                            return;
                        }
                        const testDocument = await vscode.workspace.openTextDocument({ content, language: editor!.document.languageId });
                        await vscode.window.showTextDocument(testDocument, { preview: true, viewColumn: vscode.ViewColumn.Beside });
                    } catch (error: any) {
                        panel.setIssueActionError(targetIssue.issue_id, error?.message ?? 'Test generation failed.');
                    }
                }
            );
        })
    );

    // 7. Open Dashboard / Panel
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.openDashboard', async (issue?: DetectedIssue) => {
            await vscode.commands.executeCommand('codeguardian.panelView.focus');
        })
    );

    // 8. Feedback Handlers
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.feedbackAccept', async (issue?: DetectedIssue) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (targetIssue) {
                await apiClient.recordFeedback(targetIssue.issue_id, undefined, 'ACCEPT');
                vscode.window.showInformationMessage('Thank you! Feedback recorded: Helpful.');
            }
        })
    );

    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.feedbackReject', async (issue?: DetectedIssue) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (targetIssue) {
                await apiClient.recordFeedback(targetIssue.issue_id, undefined, 'REJECT');
                vscode.window.showInformationMessage('Feedback recorded: Marked as false positive / not helpful.');
            }
        })
    );

    // 9. Quick Apply Fix (Hotkey Alt+Shift+F)
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.quickApplyFix', async () => {
            const activeResp = panel.getActiveFixResponse();
            const selectedIssue = panel.getSelectedIssue();
            if (activeResp?.fix) {
                await vscode.commands.executeCommand('codeguardian.applyFix', activeResp, selectedIssue);
                return;
            }

            if (selectedIssue) {
                await vscode.commands.executeCommand('codeguardian.suggestAndValidateFix', selectedIssue);
            } else {
                vscode.window.showInformationMessage('No active issue or fix to preview.');
            }
        })
    );

    // Navigate directly to an issue and its explanation/fix.
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.navigateToIssue', async (issue?: DetectedIssue) => {
            const targetIssue = issue || panel.getSelectedIssue();
            if (!targetIssue) { return; }

            panel.setSelectedIssue(targetIssue);
            const currentEditor = vscode.window.activeTextEditor;
            const targetLine = Math.max(0, targetIssue.location.line_start - 1);

            // Remember developer's current location before jumping
            if (currentEditor) {
                const currentLine = currentEditor.selection.active.line;
                // If user is working on a different line/file, record it!
                if (!savedWorkingPosition || Math.abs(currentLine - targetLine) > 2 || currentEditor.document.fileName !== targetIssue.location.file_path) {
                    savedWorkingPosition = {
                        uri: currentEditor.document.uri,
                        position: currentEditor.selection.active,
                        lineText: currentEditor.document.lineAt(currentLine).text,
                        timestamp: Date.now()
                    };
                    panel.setHasSavedPosition(true, currentLine + 1);
                }
            }

            try {
                // Open and reveal the exact line of the bug
                const doc = await vscode.workspace.openTextDocument(targetIssue.location.file_path);
                const editor = await vscode.window.showTextDocument(doc, { preview: false });

                const safeLine = Math.min(targetLine, Math.max(0, doc.lineCount - 1));
                const targetCol = Math.max(0, targetIssue.location.col_start || 0);
                const pos = new vscode.Position(safeLine, targetCol);
                const lineRange = doc.lineAt(safeLine).range;

                editor.selection = new vscode.Selection(pos, pos);
                editor.revealRange(lineRange, vscode.TextEditorRevealType.InCenter);

                // Highlight the mistake line in orange/red
                editor.setDecorations(bugHighlightDecoration, [lineRange]);
                setTimeout(() => {
                    editor.setDecorations(bugHighlightDecoration, []);
                }, 3000);

            } catch (err: any) {
                console.debug('CodePilotGuardian AI: Error navigating to issue:', err);
            }
        })
    );

    // 13. Return to Previous Working Position (Bounce back to where developer was working)
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.returnToPreviousPosition', async () => {
            if (!savedWorkingPosition) {
                vscode.window.showInformationMessage('No previous working position saved.');
                return;
            }

            const returnPos = savedWorkingPosition;
            savedWorkingPosition = undefined;
            panel.setHasSavedPosition(false);

            try {
                const doc = await vscode.workspace.openTextDocument(returnPos.uri);
                const editor = await vscode.window.showTextDocument(doc, { preview: false });

                editor.selection = new vscode.Selection(returnPos.position, returnPos.position);
                editor.revealRange(
                    new vscode.Range(returnPos.position, returnPos.position),
                    vscode.TextEditorRevealType.InCenter
                );

                // Flash green return highlight
                const lineRange = doc.lineAt(returnPos.position.line).range;
                editor.setDecorations(returnHighlightDecoration, [lineRange]);
                setTimeout(() => {
                    editor.setDecorations(returnHighlightDecoration, []);
                }, 2000);

                vscode.window.showInformationMessage(
                    `📍 Returned to where you were working (Line ${returnPos.position.line + 1}).`
                );
            } catch (err: any) {
                vscode.window.showErrorMessage(`Failed to return to previous position: ${err.message}`);
            }
        })
    );

    // 14. Accept Inline Tab Fix
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.acceptInlineFix', async () => {
            await previewController.accept();
        })
    );

    // 15. Dismiss Inline Tab Fix (Esc)
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.dismissInlineFix', async () => {
            await previewController.reject();
        })
    );

    // 16. Navigate to Next / Previous Issue (Keyboard-first: Alt+Shift+] / Alt+Shift+[)
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.nextIssue', async () => {
            const issues = panel.getIssues();
            if (!issues.length) {
                vscode.window.showInformationMessage('CodePilotGuardian AI: No issues detected in active file.');
                return;
            }
            const sel = panel.getSelectedIssue();
            const idx = sel ? issues.findIndex((i) => i.issue_id === sel.issue_id) : -1;
            const next = issues[(idx + 1) % issues.length];
            if (next) {
                await vscode.commands.executeCommand('codeguardian.navigateToIssue', next);
            }
        })
    );

    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.prevIssue', async () => {
            const issues = panel.getIssues();
            if (!issues.length) {
                vscode.window.showInformationMessage('CodePilotGuardian AI: No issues detected in active file.');
                return;
            }
            const sel = panel.getSelectedIssue();
            const idx = sel ? issues.findIndex((i) => i.issue_id === sel.issue_id) : 0;
            const prev = issues[(idx - 1 + issues.length) % issues.length];
            if (prev) {
                await vscode.commands.executeCommand('codeguardian.navigateToIssue', prev);
            }
        })
    );

    // 17. Fix All previews and accepts one issue at a time (Alt+Shift+A).
    context.subscriptions.push(
        vscode.commands.registerCommand('codeguardian.fixAll', async () => {
            const editor = vscode.window.activeTextEditor;
            if (!editor || !isAnalyzableFile(editor.document.uri, editor.document.fileName, editor.document.languageId)) {
                vscode.window.showInformationMessage('Open a supported source file to preview Fix All changes.');
                return;
            }
            const doc = editor.document;
            const docUri = doc.uri;
            const maxAttempts = Math.max(5, panel.getIssues().length + 3);
            let summary = { applied: 0, skipped: [] as string[], cancelled: false, interrupted: false };

            try {
                await vscode.window.withProgress(
                    { location: vscode.ProgressLocation.Notification, title: 'CodeGuardian AI: Previewing fixes one at a time', cancellable: false },
                    async () => {
                        summary = await runSequentialFixAll(() => panel.getIssues(), maxAttempts, async (issue) => {
                            if (vscode.window.activeTextEditor?.document.uri.toString() !== docUri.toString()) {
                                return { outcome: 'interrupted', reason: 'active source file changed' };
                            }
                            const analyzedVersion = doc.version;
                            let response: FixAndValidateResponse;
                            try { response = await fetchFixDeduped(issue, doc); }
                            catch { return { outcome: 'skipped', reason: 'fix generation failed; retry or inspect the CodeGuardian AI Output channel' }; }
                            if (doc.version !== analyzedVersion || vscode.window.activeTextEditor?.document.uri.toString() !== docUri.toString()) {
                                return { outcome: 'interrupted', reason: 'source changed during fix generation' };
                            }
                            panel.displayFixAndValidation(issue, response);
                            if (response.validation?.status !== 'VERIFIED' || !response.fix?.replacement_code) {
                                return { outcome: 'skipped', reason: 'generated tests were not reported as passed' };
                            }
                            const request = resolvePreviewRequest(editor, issue, response);
                            if (!request) { return { outcome: 'skipped', reason: 'source is stale or the original snippet is not a unique match' }; }
                            panel.setFixPreviewMessage(issue.issue_id, 'Preview active: Tab to accept · Esc to stop Fix All.');
                            codeLens.setActiveInlineFix(issue, response);
                            const outcome = await previewController.begin(request);
                            if (outcome === 'accepted') { return { outcome: 'applied' }; }
                            if (outcome === 'rejected') { return { outcome: 'cancelled', reason: 'user pressed Esc' }; }
                            if (outcome === 'interrupted' || outcome === 'stale') {
                                return { outcome: 'interrupted', reason: 'preview was cancelled because the source or cursor changed' };
                            }
                            return { outcome: 'skipped', reason: 'preview could not be shown or applied' };
                        });
                    },
                );
            } catch (error) {
                vscode.window.showWarningMessage('Fix All stopped safely. ' + (error instanceof Error ? error.message : 'A preview could not be prepared.'));
                return;
            }

            const skippedSummary = summary.skipped.length ? ' Skipped: ' + summary.skipped.join('; ') : '';
            if (summary.cancelled) {
                vscode.window.showInformationMessage(`Fix All stopped after ${summary.applied} accepted fix(es).${skippedSummary}`);
            } else if (summary.interrupted) {
                vscode.window.showWarningMessage(`Fix All stopped after ${summary.applied} accepted fix(es) because the source changed or preview was interrupted.${skippedSummary}`);
            } else {
                vscode.window.showInformationMessage(`Fix All finished: ${summary.applied} fix(es) accepted.${skippedSummary}`);
            }
        })
    );

}
