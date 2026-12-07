import * as vscode from 'vscode';
import { randomBytes } from 'crypto';
import { existsSync, readFileSync } from 'fs';
import { join } from 'path';
import { AnalysisStatus, DetectedIssue, FixAndValidateResponse } from '../services/apiClient';
import { shouldApplyScanStatus, VersionedScanStatus } from '../services/scanStatus';
import { PANEL_ACCESSIBILITY_CSS, renderIssueCard } from '../ui/accessibility';
import { PanelResults } from '../services/panelResults';
import { SaveScanState } from '../services/saveScanCoordinator';

export class CodeGuardianPanelProvider implements vscode.WebviewViewProvider {
    public static readonly viewType = 'codeguardian.panelView';
    private _view?: vscode.WebviewView;
    private currentIssues: DetectedIssue[] = [];
    private readonly documentResults = new PanelResults();
    private readonly savedScanStates = new Map<string, SaveScanState>();
    private activeDocumentKey?: string;
    private activeFixResponse?: FixAndValidateResponse;
    private selectedIssue?: DetectedIssue;
    private scanStatus?: VersionedScanStatus;
    private issueActionStates = new Map<string, { isProcessing?: boolean; validationStatus?: string; validationReason?: string; previewMessage?: string }>();
    private readonly output = vscode.window.createOutputChannel('CodePilotGuardian AI');

    // ── Session Stats ──────────────────────────────────────────────────────
    private sessionBugsDetected: number = 0;
    private sessionBugsFixed: number = 0;
    private sessionStartTime: number = Date.now();
    private totalFilesScanned: number = 0;

    // ── Navigation & Cursor Return Tracking ────────────────────────────────
    private hasSavedPosition: boolean = false;
    private savedPositionLine?: number;

    constructor(private readonly _extensionUri: vscode.Uri) {
    }

    public resolveWebviewView(
        webviewView: vscode.WebviewView,
        _context: vscode.WebviewViewResolveContext,
        _token: vscode.CancellationToken
    ) {
        this._view = webviewView;
        webviewView.webview.options = {
            enableScripts: true,
            localResourceRoots: [this._extensionUri],
        };

        webviewView.webview.html = this._getHtmlForWebview();

        webviewView.webview.onDidReceiveMessage((data) => this.handleWebviewMessage(data));
    }

    public async handleWebviewMessage(data: { type: string; issueId?: string; action?: string; message?: string; source?: string; line?: number; column?: number }) {
            if (data.type === 'webviewError') {
                const detail = `${data.message || 'Unknown webview error'}${data.source ? ` (${data.source}:${data.line || 0}:${data.column || 0})` : ''}`;
                this.output.appendLine(`[Panel script error] ${detail}`);
                this.output.show(true);
                return;
            }
            switch (data.type) {
                case 'applyFix':
                    this.executeCommandSafely('codeguardian.applyFix', this.activeFixResponse, this.selectedIssue);
                    break;
                case 'previewFix':
                    this.executeCommandSafely('codeguardian.previewFix', this.activeFixResponse);
                    break;
                case 'generateTests':
                    this.executeCommandSafely('codeguardian.generateTests', this.selectedIssue);
                    break;
                case 'requestFix':
                    this.executeCommandSafely('codeguardian.suggestAndValidateFix', this.selectedIssue);
                    break;
                case 'issueAction': {
                    const issue = this.currentIssues.find((item) => item.issue_id === data.issueId);
                    if (!issue) { break; }
                    if (data.action === 'explain') {
                        this.executeCommandSafely('codeguardian.explainBug', issue);
                    } else if (data.action === 'suggest') {
                        this.executeCommandSafely('codeguardian.suggestAndValidateFix', issue);
                    } else if (data.action === 'apply' && this.activeFixResponse?.fix?.issue_id === issue.issue_id) {
                        this.executeCommandSafely('codeguardian.applyFix', this.activeFixResponse, issue);
                    }
                    break;
                }
                case 'feedback':
                    this.executeCommandSafely('codeguardian.feedback' + data.action, this.selectedIssue);
                    break;
                case 'selectIssue': {
                    const issue = this.currentIssues.find((i) => i.issue_id === data.issueId);
                    if (issue) {
                        if (this.selectedIssue?.issue_id !== issue.issue_id) {
                            this.activeFixResponse = undefined;
                        }
                        this.selectedIssue = issue;
                        this._sendStateUpdate();
                        // Jump directly to that portion of the code
                        this.executeCommandSafely('codeguardian.navigateToIssue', issue);
                    }
                    break;
                }
                case 'jumpToIssue': {
                    if (this.selectedIssue) {
                        this.executeCommandSafely('codeguardian.navigateToIssue', this.selectedIssue);
                    }
                    break;
                }
                case 'returnToWork': {
                    this.executeCommandSafely('codeguardian.returnToPreviousPosition');
                    break;
                }
                case 'openSettings':
                    this.executeCommandSafely('workbench.action.openSettings', 'codeguardian');
                    break;
                case 'fixAll':
                    this.executeCommandSafely('codeguardian.fixAll');
                    break;
                case 'sessionSummary':
                    this.executeCommandSafely('codeguardian.showSessionSummary');
                    break;
                case 'teamInsights':
                    this.executeCommandSafely('codeguardian.showTeamInsights');
                    break;
            }
    }

    // ── Public API ────────────────────────────────────────────────────────────

    private executeCommandSafely(command: string, ...args: unknown[]): void {
        const report = (error: unknown) => {
            const detail = (error instanceof Error ? error.message : String(error || 'Command failed.')).replace(/[\r\n]+/g, ' ').slice(0, 180);
            this.output.appendLine(`[Panel command ${command}] ${detail}`);
            if (this.selectedIssue) { this.setIssueActionError(this.selectedIssue.issue_id, `Could not complete the action: ${detail}`); }
            else { vscode.window.showWarningMessage(`CodeGuardian AI could not complete the action: ${detail}`); }
        };
        try { void Promise.resolve(vscode.commands.executeCommand(command, ...args)).catch(report); }
        catch (error) { report(error); }
    }

    public updateIssues(issues: DetectedIssue[], documentKey?: string) {
        if (documentKey) {
            this.documentResults.set(documentKey, issues);
            if (this.activeDocumentKey !== documentKey) { return; }
        }
        const prevCount = this.currentIssues.length;
        this.currentIssues = issues;
        const currentIds = new Set(issues.map((issue) => issue.issue_id));
        for (const id of this.issueActionStates.keys()) {
            if (!currentIds.has(id)) { this.issueActionStates.delete(id); }
        }
        if (issues.length > 0 && !this.selectedIssue) {
            this.selectedIssue = issues[0];
        }
        if (issues.length === 0) {
            this.selectedIssue = undefined;
            this.activeFixResponse = undefined;
        }
        // Track unique bugs detected this session
        if (issues.length > prevCount) {
            this.sessionBugsDetected += (issues.length - prevCount);
        }
        this._sendStateUpdate();
    }

    public updateSavedScanState(state: SaveScanState): void {
        this.savedScanStates.set(state.documentKey, state);
        this.totalFilesScanned = state.scanCount;
        this.documentResults.set(state.documentKey, state.issues);
        if (this.activeDocumentKey !== state.documentKey) { return; }
        this.currentIssues = state.issues;
        if (!this.currentIssues.some((issue) => issue.issue_id === this.selectedIssue?.issue_id)) {
            this.selectedIssue = this.currentIssues[0];
            this.activeFixResponse = undefined;
        }
        if (this.currentIssues.length === 0) {
            this.selectedIssue = undefined;
            this.activeFixResponse = undefined;
        }
        this._sendStateUpdate();
    }

    public setActiveDocument(documentKey: string | undefined) {
        if (!documentKey || this.activeDocumentKey === documentKey) { return; }
        this.activeDocumentKey = documentKey;
        const result = this.documentResults.get(documentKey);
        const savedScan = this.savedScanStates.get(documentKey);
        if (savedScan) {
            this.currentIssues = savedScan.issues;
            this.totalFilesScanned = savedScan.scanCount;
        } else {
            this.currentIssues = result?.issues ?? [];
        }
        this.scanStatus = result?.status
            ? { status: result.status, documentKey, documentVersion: result.documentVersion ?? -1, deepScanRequested: result.deepScanRequested ?? false }
            : undefined;
        this.selectedIssue = this.currentIssues[0];
        this.activeFixResponse = undefined;
        this.issueActionStates.clear();
        this._sendStateUpdate();
    }

    public recordFixApplied(issue?: DetectedIssue) {
        this.sessionBugsFixed++;
        if (issue) {
            this.issueActionStates.set(issue.issue_id, {
                isProcessing: false,
                validationStatus: 'APPLIED',
                validationReason: 'Fix applied. Save the file to run the next scan.',
            });
            if (this.activeFixResponse?.fix?.issue_id === issue.issue_id) { this.activeFixResponse = undefined; }
        }
        this._sendStateUpdate();
    }

    public updateScanStatus(
        status: AnalysisStatus,
        documentKey: string,
        documentVersion: number,
        deepScanRequested: boolean,
        activeDocumentKey: string,
        activeDocumentVersion: number,
    ): boolean {
        const incoming: VersionedScanStatus = { status, documentKey, documentVersion, deepScanRequested };
        if (this.activeDocumentKey !== documentKey) { return false; }
        if (!shouldApplyScanStatus(this.scanStatus, incoming, activeDocumentKey, activeDocumentVersion)) { return false; }
        this.documentResults.setStatus(documentKey, status, documentVersion, deepScanRequested);
        this.scanStatus = incoming;
        this._sendStateUpdate();
        return true;
    }

    public displayFixAndValidation(issue: DetectedIssue, fixResp: FixAndValidateResponse) {
        if (fixResp.root_cause) {
            issue.root_cause = fixResp.root_cause;
        }
        if (fixResp.category) {
            issue.category = fixResp.category;
        }
        this.selectedIssue = issue;
        this.activeFixResponse = fixResp;
        this.setIssueValidation(issue.issue_id, fixResp);
        this._sendStateUpdate();
    }

    public setIssueActionProgress(issueId: string, isProcessing: boolean) {
        const current = this.issueActionStates.get(issueId) || {};
        this.issueActionStates.set(issueId, isProcessing
            ? { isProcessing: true, validationStatus: 'IN_PROGRESS', validationReason: 'Waiting for fix generation and sandbox validation.' }
            : { ...current, isProcessing: false });
        this._sendStateUpdate();
    }

    public setIssueActionError(issueId: string, reason: string) {
        this.issueActionStates.set(issueId, { isProcessing: false, validationStatus: 'ERROR', validationReason: reason });
        this._sendStateUpdate();
    }

    public setFixPreviewMessage(issueId: string, message: string) {
        const current = this.issueActionStates.get(issueId) || {};
        this.issueActionStates.set(issueId, { ...current, isProcessing: false, previewMessage: message });
        this._sendStateUpdate();
    }

    private setIssueValidation(issueId: string, response: FixAndValidateResponse) {
        this.issueActionStates.set(issueId, {
            isProcessing: false,
            validationStatus: response.validation.status,
            validationReason: response.validation.details || response.validation.test_output || 'No validation details were provided.',
        });
    }

    public getSelectedIssue(): DetectedIssue | undefined { return this.selectedIssue; }
    public getActiveDocumentKey(): string | undefined { return this.activeDocumentKey; }
    public getActiveFixResponse(): FixAndValidateResponse | undefined { return this.activeFixResponse; }
    public getIssues(): DetectedIssue[] { return this.currentIssues; }

    public setSelectedIssue(issue: DetectedIssue | undefined) {
        if (this.selectedIssue?.issue_id !== issue?.issue_id) {
            this.selectedIssue = issue;
            this.activeFixResponse = undefined;
            this._sendStateUpdate();
        }
    }

    public setHasSavedPosition(saved: boolean, line?: number) {
        this.hasSavedPosition = saved;
        this.savedPositionLine = line;
        this._sendStateUpdate();
    }

    public updateView() {
        if (this._view) {
            this._view.webview.html = this._getHtmlForWebview();
        }
    }

    // ── Internal helpers ──────────────────────────────────────────────────────

    /** Send a lightweight state-update message to the webview instead of re-rendering the full HTML. */
    private _sendStateUpdate() {
        if (!this._view) { return; }
        this._view.webview.postMessage({
            type: 'stateUpdate',
            state: this._buildState(),
        });
    }

    private _buildState() {
        const issue = this.selectedIssue;
        const fix = this.activeFixResponse?.fix;
        const val = this.activeFixResponse?.validation;

        const sessionMins  = Math.round((Date.now() - this.sessionStartTime) / 60000);

        return {
            hasSavedPosition: this.hasSavedPosition,
            savedPositionLine: this.savedPositionLine,
            // Session stats
            stats: {
                bugsDetected: this.sessionBugsDetected,
                bugsFixed: this.sessionBugsFixed,
                sessionMins,
                filesScanned: this.totalFilesScanned,
                healthScore: null,
            },
            issues: this.currentIssues.map((i) => {
                const actionState = this.issueActionStates.get(i.issue_id) || {};
                return {
                    id: i.issue_id,
                    title: i.title,
                    severity: i.severity,
                    category: i.category,
                    line: i.location.line_start,
                    selected: this.selectedIssue?.issue_id === i.issue_id,
                    isProcessing: Boolean(actionState.isProcessing),
                    validationStatus: actionState.validationStatus,
                    validationReason: actionState.validationReason,
                    previewMessage: actionState.previewMessage,
                    hasFix: Boolean(this.activeFixResponse?.fix && this.activeFixResponse.fix.issue_id === i.issue_id),
                };
            }),
            issue_cards_markup: this.currentIssues.map((i) => {
                const actionState = this.issueActionStates.get(i.issue_id) || {};
                try {
                    return renderIssueCard({
                        id: i.issue_id, title: i.title, severity: i.severity, category: i.category,
                        line: i.location.line_start, selected: this.selectedIssue?.issue_id === i.issue_id,
                        isProcessing: Boolean(actionState.isProcessing), validationStatus: actionState.validationStatus,
                        validationReason: actionState.validationReason,
                        previewMessage: actionState.previewMessage,
                        hasFix: Boolean(this.activeFixResponse?.fix && this.activeFixResponse.fix.issue_id === i.issue_id),
                    });
                } catch (error) {
                    this.output.appendLine(`[Panel render error] ${error instanceof Error ? error.message : String(error)}`);
                    return `<article class="cg-issue-card" role="alert">Could not draw issue ${this._e(i.title || i.issue_id)}. Other findings remain available.</article>`;
                }
            }).join(''),
            issue: issue ? {
                id: issue.issue_id,
                title: issue.title,
                description: issue.description,
                root_cause: this.activeFixResponse?.root_cause || issue.root_cause,
                category: this.activeFixResponse?.category || issue.category,
                confidence: issue.confidence,
                source: issue.source,
                fix_guidance: issue.fix_guidance,
            } : null,
            issue_action: issue ? {
                isProcessing: Boolean(this.issueActionStates.get(issue.issue_id)?.isProcessing),
                validationStatus: this.issueActionStates.get(issue.issue_id)?.validationStatus,
                validationReason: this.issueActionStates.get(issue.issue_id)?.validationReason,
                previewMessage: this.issueActionStates.get(issue.issue_id)?.previewMessage,
            } : null,
            fix: fix ? {
                has_patch: Boolean((fix.original_code && fix.replacement_code) || fix.fixed_code),
                validationStatus: val?.status,
                validationReason: val?.details || val?.test_output || 'No validation details were provided.',
                explanation: fix.explanation,
                diff_patch: fix.diff_patch,
                side_effects: fix.side_effects,
            } : null,
            validation: val ? {
                status: val.status,
                tests_passed: val.tests_passed,
                tests_generated: val.tests_generated,
                details: val.details,
                test_output: val.test_output,
            } : null,
            provider_used: this.activeFixResponse?.provider_used,
            model_used: this.activeFixResponse?.model_used,
            scan_status: this.scanStatus?.status ?? {
                provider_used: 'static-analysis',
                deep_scan_status: 'skipped',
                deep_scan_reason: 'Deep scan has not been requested.',
            },
            save_scan: (() => {
                const saved = this.activeDocumentKey ? this.savedScanStates.get(this.activeDocumentKey) : undefined;
                return saved ? {
                    phase: saved.phase,
                    fileName: saved.fileName,
                    issueCount: saved.issues.length,
                    outOfDate: saved.outOfDate,
                    error: saved.error,
                    lastScanAt: saved.lastScanAt,
                    partial: saved.phase === 'partial',
                } : undefined;
            })(),
        };
    }

    private _e(text: string): string {
        return (text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    // ── Full HTML shell — rendered once; state managed via postMessage ─────────

    private _getHtmlForWebview(): string {
        const initialState = JSON.stringify(this._buildState());
        const nonce = randomBytes(16).toString('base64');
        const cspSource = this._view?.webview.cspSource ?? '';
        const panelScriptPath = [join(__dirname, 'webview/panel.js'), join(__dirname, '../webview/panel.js')].find(existsSync);
        if (!panelScriptPath) { throw new Error('Compiled CodeGuardian panel script is missing. Run npm run compile.'); }
        const panelScript = readFileSync(panelScriptPath, 'utf8');
        return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${cspSource} https: data:; style-src 'unsafe-inline'; script-src 'nonce-${nonce}';">
<title>CodePilotGuardian AI</title>
<style>
/* ── Reset ────────────────────────────────────────────────── */
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

/* ── VS Code adaptive tokens ─────────────────────────────── */
:root {
  --cg-radius:    8px;
  --cg-radius-sm: 5px;
  --cg-shadow:    0 1px 4px rgba(0,0,0,.08);
  --cg-shadow-md: 0 2px 10px rgba(0,0,0,.14);
  /* Semantic palette — safe in both light & dark themes */
  --cg-green:    #2e7d32; --cg-green-l:  rgba(46,125,50,0.12);
  --cg-red:      #c62828; --cg-red-l:    rgba(198,40,40,0.10);
  --cg-blue:     #0277bd; --cg-blue-l:   rgba(2,119,189,0.10);
  --cg-orange:   #e65100; --cg-orange-l: rgba(230,81,0,0.10);
  --cg-purple:   #6a1b9a; --cg-purple-l: rgba(106,27,154,0.10);
  --cg-grey:     #546e7a;
}

body {
  font-family: var(--vscode-font-family, -apple-system,'Segoe UI',sans-serif);
  font-size: 12px;
  color: var(--vscode-foreground);
  background: var(--vscode-sideBar-background);
  line-height: 1.5;
}

/* ── Scrollbar ───────────────────────────────────────────── */
::-webkit-scrollbar { width: 5px; }
::-webkit-scrollbar-thumb { background: var(--vscode-scrollbarSlider-background); border-radius: 3px; }

/* ══════════════ HEADER ════════════════════════════════════ */
.cg-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 9px 12px 8px;
  border-bottom: 1px solid var(--vscode-panel-border);
  background: var(--vscode-sideBarSectionHeader-background, var(--vscode-sideBar-background));
  position: sticky; top: 0; z-index: 10;
}
.cg-logo { display: flex; align-items: center; gap: 7px; font-size: 13px; font-weight: 700; }
.cg-logo-icon {
  width: 22px; height: 22px; border-radius: 6px;
  background: linear-gradient(135deg, #0277bd 0%, #6a1b9a 100%);
  display: flex; align-items: center; justify-content: center;
  font-size: 13px; flex-shrink: 0;
}
.cg-header-actions { display: flex; gap: 4px; align-items: center; }
.cg-icon-btn {
  background: transparent; border: none; cursor: pointer;
  color: var(--vscode-descriptionForeground);
  font-size: 14px; padding: 2px 5px; border-radius: 4px;
  transition: background 0.12s;
}
.cg-icon-btn:hover { background: var(--vscode-toolbar-hoverBackground); }

/* ══════════════ MODE SWITCH — THE BIG PROMINENT TOGGLE ═══ */
.cg-mode-bar {
  padding: 10px 12px 0;
}
.cg-mode-label {
  font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: 0.7px; color: var(--vscode-descriptionForeground);
  margin-bottom: 6px;
}
.cg-mode-tabs {
  display: flex;
  border: 1.5px solid var(--vscode-panel-border);
  border-radius: var(--cg-radius);
  overflow: hidden;
  background: var(--vscode-editor-background);
}
.cg-mode-tab {
  flex: 1;
  padding: 9px 6px;
  border: none;
  background: transparent;
  color: var(--vscode-descriptionForeground);
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  transition: background 0.15s, color 0.15s;
  border-right: 1.5px solid var(--vscode-panel-border);
  position: relative;
}
.cg-mode-tab:last-child { border-right: none; }
.cg-mode-tab-icon { font-size: 18px; }
.cg-mode-tab-sub  { font-size: 9.5px; font-weight: 500; opacity: 0.75; }

.cg-mode-tab.active.learn {
  background: var(--cg-purple-l);
  color: var(--cg-purple);
  border-right-color: var(--vscode-panel-border);
}
.cg-mode-tab.active.learn::after {
  content: '';
  position: absolute; bottom: 0; left: 0; right: 0; height: 3px;
  background: var(--cg-purple); border-radius: 2px 2px 0 0;
}
.cg-mode-tab.active.tech {
  background: var(--cg-blue-l);
  color: var(--cg-blue);
}
.cg-mode-tab.active.tech::after {
  content: '';
  position: absolute; bottom: 0; left: 0; right: 0; height: 3px;
  background: var(--cg-blue); border-radius: 2px 2px 0 0;
}

/* ══════════════ ACTIVE MODE DESCRIPTION BANNER ════════════ */
.cg-concept-banner {
  margin: 8px 12px 0;
  padding: 8px 10px;
  border-radius: var(--cg-radius-sm);
  font-size: 11px;
  line-height: 1.5;
  font-weight: 500;
}
.cg-mode-desc.learn {
  background: var(--cg-purple-l);
  border: 1px solid var(--cg-purple);
  color: var(--cg-purple);
}
.cg-concept-banner {
  background: var(--cg-blue-l);
  border: 1px solid var(--cg-blue);
  color: var(--cg-blue);
}
.cg-concept-banner strong { font-weight: 800; }

/* ══════════════ DIFFICULTY PICKER (Learning only) ══════════*/
.cg-diff-section { padding: 8px 12px 0; }
.cg-diff-row { display: flex; gap: 5px; }
.cg-diff-pill {
  flex: 1; padding: 7px 4px;
  font-size: 11px; font-weight: 600; text-align: center;
  border-radius: var(--cg-radius-sm);
  border: 1.5px solid var(--vscode-panel-border);
  background: var(--vscode-editor-background);
  color: var(--vscode-descriptionForeground);
  cursor: pointer; transition: all 0.15s;
}
.cg-diff-pill:hover { border-color: var(--vscode-focusBorder); }
.cg-diff-pill .dp-sub { font-size: 9px; display: block; font-weight: 500; margin-top: 2px; opacity: 0.8; }
.cg-diff-pill.active.easy   { border-color: var(--cg-green);  background: var(--cg-green-l);  color: var(--cg-green); }
.cg-diff-pill.active.medium { border-color: var(--cg-orange); background: var(--cg-orange-l); color: var(--cg-orange); }
.cg-diff-pill.active.hard   { border-color: var(--cg-purple); background: var(--cg-purple-l); color: var(--cg-purple); }

/* ══════════════ HOTKEY BANNER (Technical only) ════════════ */
.cg-hotkey-bar {
  margin: 8px 12px 0;
  display: flex; align-items: center; justify-content: space-between;
  padding: 7px 10px;
  background: var(--cg-blue-l); border: 1px solid var(--cg-blue);
  border-radius: var(--cg-radius-sm);
  font-size: 11px; color: var(--cg-blue); font-weight: 500;
}
.cg-key {
  background: var(--cg-blue); color: #fff;
  padding: 2px 7px; border-radius: 4px;
  font-family: 'Cascadia Code','Consolas',monospace;
  font-size: 10px; font-weight: 700; letter-spacing: 0.3px;
}

/* ══════════════ BODY ═══════════════════════════════════════ */
.cg-body { padding: 10px 12px; display: flex; flex-direction: column; gap: 10px; }

/* ══════════════ WELCOME SCREEN ════════════════════════════ */
.cg-welcome {
  margin: 0 12px; padding: 20px 14px;
  border: 1.5px dashed var(--vscode-panel-border);
  border-radius: var(--cg-radius);
  text-align: center;
  display: flex; flex-direction: column; align-items: center; gap: 6px;
}
.cg-welcome-icon { font-size: 32px; margin-bottom: 4px; }
.cg-welcome-title { font-size: 14px; font-weight: 800; color: var(--vscode-foreground); }
.cg-welcome-sub { font-size: 11.5px; color: var(--vscode-descriptionForeground); line-height: 1.55; margin-bottom: 4px; }
.cg-welcome-actions { display: flex; flex-direction: column; gap: 8px; width: 100%; margin-top: 6px; }
.cg-welcome-btn {
  width: 100%; padding: 12px 10px;
  border: 2px solid; border-radius: var(--cg-radius);
  background: var(--vscode-editor-background);
  cursor: pointer; text-align: left;
  transition: all 0.15s;
  display: flex; align-items: flex-start; gap: 10px;
}
.cg-welcome-btn:hover { transform: translateY(-1px); box-shadow: var(--cg-shadow-md); }
.cg-welcome-btn.learn-btn { border-color: var(--cg-purple); }
.cg-welcome-btn.learn-btn:hover { background: var(--cg-purple-l); }
.cg-welcome-btn.tech-btn  { border-color: var(--cg-blue); }
.cg-welcome-btn.tech-btn:hover  { background: var(--cg-blue-l); }
.cg-wb-icon { font-size: 24px; flex-shrink: 0; margin-top: 2px; }
.cg-wb-text { flex: 1; }
.cg-wb-name { font-size: 13px; font-weight: 800; margin-bottom: 3px; }
.cg-wb-name.learn-btn { color: var(--cg-purple); }
.cg-wb-name.tech-btn  { color: var(--cg-blue); }
.cg-wb-desc { font-size: 11px; color: var(--vscode-descriptionForeground); line-height: 1.45; }

/* ══════════════ CARD ═══════════════════════════════════════ */
.cg-card {
  background: var(--vscode-editor-background);
  border: 1px solid var(--vscode-panel-border);
  border-radius: var(--cg-radius);
  overflow: hidden;
  box-shadow: var(--cg-shadow);
}
.cg-card-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 8px 10px;
  border-bottom: 1px solid var(--vscode-panel-border);
  background: var(--vscode-sideBarSectionHeader-background, transparent);
}
.cg-card-title { font-size: 11.5px; font-weight: 700; display: flex; align-items: center; gap: 5px; }
.cg-card-body  { padding: 10px; }

/* ══════════════ ISSUE ROW ══════════════════════════════════ */
.cg-issue-row {
  display: flex; align-items: flex-start; gap: 8px;
  padding: 7px 10px; cursor: pointer;
  border-bottom: 1px solid var(--vscode-panel-border);
  transition: background 0.12s;
}
.cg-issue-row:last-child { border-bottom: none; }
.cg-issue-row:hover { background: var(--vscode-list-hoverBackground); }
.cg-issue-row.selected { background: var(--vscode-list-activeSelectionBackground); }
.cg-issue-row.selected .cg-issue-title { color: var(--vscode-list-activeSelectionForeground); }
.cg-issue-icon  { font-size: 14px; flex-shrink: 0; margin-top: 1px; }
.cg-issue-info  { flex: 1; min-width: 0; }
.cg-issue-title { font-weight: 600; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cg-issue-meta  { font-size: 10.5px; color: var(--vscode-descriptionForeground); margin-top: 2px; display: flex; gap: 6px; flex-wrap: wrap; }

/* ══════════════ BADGE ══════════════════════════════════════ */
.cg-badge {
  display: inline-flex; align-items: center;
  padding: 1px 6px; border-radius: 20px;
  font-size: 9.5px; font-weight: 700;
  text-transform: uppercase; letter-spacing: 0.3px; white-space: nowrap;
}
.cg-badge.scan-status { white-space: normal; overflow-wrap: anywhere; max-width: 100%; }
.cg-badge.error   { background: var(--cg-red-l);    color: var(--cg-red); }
.cg-badge.warning { background: var(--cg-orange-l); color: var(--cg-orange); }
.cg-badge.info    { background: var(--cg-blue-l);   color: var(--cg-blue); }
.cg-badge.success { background: var(--cg-green-l);  color: var(--cg-green); }
.cg-badge.purple  { background: var(--cg-purple-l); color: var(--cg-purple); }
.cg-badge.grey    { background: rgba(84,110,122,.12); color: var(--cg-grey); }

/* ══════════════ INFO BLOCKS (Learning) ════════════════════ */
.cg-infoblock { border-radius: var(--cg-radius-sm); padding: 8px 10px; font-size: 12px; line-height: 1.55; margin-top: 8px; border-left: 3px solid; }
.cg-infoblock.analogy  { border-color: var(--cg-orange); background: var(--cg-orange-l); }
.cg-infoblock.learn    { border-color: var(--cg-purple); background: var(--cg-purple-l); }
.cg-infoblock.try      { border-color: var(--cg-blue);   background: var(--cg-blue-l); }
.cg-infoblock.takeaway { border-color: var(--cg-green);  background: var(--cg-green-l); }
.cg-infoblock-label { font-size: 10px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.6px; margin-bottom: 4px; opacity: 0.8; }

/* ══════════════ HINTS ══════════════════════════════════════ */
.cg-hints { display: flex; flex-direction: column; gap: 5px; margin-top: 8px; }
.cg-hint { display: flex; gap: 8px; padding: 7px 9px; background: var(--vscode-sideBar-background); border-radius: var(--cg-radius-sm); border: 1px solid var(--vscode-panel-border); font-size: 11.5px; line-height: 1.5; }
.cg-hint-num { width: 18px; height: 18px; min-width: 18px; border-radius: 50%; background: var(--vscode-button-background); color: var(--vscode-button-foreground); display: flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700; margin-top: 1px; }

/* ══════════════ REVEAL SOLUTION ════════════════════════════ */
.cg-reveal { margin-top: 8px; border: 1px dashed var(--vscode-panel-border); border-radius: var(--cg-radius-sm); overflow: hidden; }
.cg-reveal summary { padding: 8px 10px; cursor: pointer; font-size: 11px; font-weight: 600; color: var(--cg-grey); list-style: none; display: flex; align-items: center; gap: 6px; user-select: none; }
.cg-reveal summary::-webkit-details-marker { display: none; }
.cg-reveal summary::before { content: '▶'; font-size: 9px; }
.cg-reveal[open] summary::before { content: '▼'; }
.cg-reveal-body { padding: 8px 10px; border-top: 1px solid var(--vscode-panel-border); }
.cg-reveal-warn { font-size: 11px; color: var(--cg-orange); margin-bottom: 6px; }

/* ══════════════ CODE DIFF ══════════════════════════════════ */
.cg-diff {
  font-family: 'Cascadia Code','Consolas','Courier New',monospace;
  font-size: 11px;
  background: var(--vscode-textCodeBlock-background, rgba(0,0,0,.04));
  border: 1px solid var(--vscode-panel-border);
  border-radius: var(--cg-radius-sm);
  padding: 8px 10px; white-space: pre-wrap; word-break: break-all;
  overflow-y: auto; max-height: 180px; line-height: 1.6;
  color: var(--vscode-editor-foreground); margin-top: 6px;
}
.cg-diff .line-add { color: #1a7a1a; background: rgba(46,125,50,0.10); display: block; border-radius: 2px; }
.cg-diff .line-rem { color: #b71c1c; background: rgba(198,40,40,0.08); display: block; border-radius: 2px; text-decoration: line-through; }
.cg-diff .line-hdr { color: var(--cg-grey); font-weight: 600; display: block; }

/* ══════════════ VALIDATION BAR ════════════════════════════ */
.cg-val-bar { display: flex; align-items: center; gap: 8px; padding: 7px 10px; border-radius: var(--cg-radius-sm); font-size: 11px; font-weight: 600; margin-top: 4px; }
.cg-val-bar.verified  { background: var(--cg-green-l);  color: var(--cg-green); }
.cg-val-bar.failed    { background: var(--cg-red-l);    color: var(--cg-red); }
.cg-val-bar.partial   { background: var(--cg-orange-l); color: var(--cg-orange); }
.cg-val-bar.unknown   { background: rgba(84,110,122,.10); color: var(--cg-grey); }
.cg-val-tests { margin-left: auto; font-size: 10.5px; opacity: 0.85; }

/* ══════════════ BUTTONS ════════════════════════════════════ */
.cg-btns { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.cg-btn { display: inline-flex; align-items: center; gap: 4px; padding: 5px 11px; font-size: 11px; font-weight: 600; border: none; border-radius: var(--cg-radius-sm); cursor: pointer; transition: opacity 0.15s, box-shadow 0.15s; white-space: nowrap; }
.cg-btn:hover  { opacity: 0.88; box-shadow: var(--cg-shadow-md); }
.cg-btn:active { opacity: 0.75; }
.cg-btn.primary { background: var(--vscode-button-background); color: var(--vscode-button-foreground); }
.cg-btn.success { background: var(--cg-green); color: #fff; }
.cg-btn.ghost   { background: var(--vscode-button-secondaryBackground); color: var(--vscode-button-secondaryForeground); }
.cg-btn.outline { background: transparent; color: var(--vscode-foreground); border: 1px solid var(--vscode-panel-border); }

/* ══════════════ EMPTY STATE ════════════════════════════════ */
.cg-empty { display: flex; flex-direction: column; align-items: center; text-align: center; padding: 18px 12px; color: var(--vscode-descriptionForeground); gap: 5px; }
.cg-empty-icon  { font-size: 26px; }
.cg-empty-title { font-size: 13px; font-weight: 700; color: var(--vscode-foreground); }
.cg-empty-sub   { font-size: 11px; line-height: 1.5; }

/* ══════════════ KV PAIRS ═══════════════════════════════════ */
.cg-kv { display: flex; gap: 6px; align-items: flex-start; font-size: 11.5px; margin-top: 5px; }
.cg-kv-label { font-weight: 700; white-space: nowrap; color: var(--vscode-descriptionForeground); min-width: 64px; }
.cg-kv-val { color: var(--vscode-foreground); }

/* ══════════════ LOADING SPINNER ════════════════════════════ */
.cg-spinner { width: 14px; height: 14px; border: 2px solid var(--vscode-panel-border); border-top-color: var(--vscode-button-background); border-radius: 50%; animation: spin 0.7s linear infinite; flex-shrink: 0; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ══════════════ CODE HEALTH RING ═══════════════════════════ */
.cg-health-bar {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px;
  background: var(--vscode-editor-background);
  border-bottom: 1px solid var(--vscode-panel-border);
}
.cg-health-ring-wrap { position: relative; width: 48px; height: 48px; flex-shrink: 0; }
.cg-health-ring-wrap svg { transform: rotate(-90deg); }
.cg-health-ring-bg  { fill: none; stroke: var(--vscode-panel-border); stroke-width: 4; }
.cg-health-ring-fg  { fill: none; stroke-width: 4; stroke-linecap: round; transition: stroke-dashoffset 0.8s ease, stroke 0.4s ease; }
.cg-health-ring-label {
  position: absolute; inset: 0;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  font-size: 11px; font-weight: 800; line-height: 1.1;
}
.cg-health-ring-sub { font-size: 7.5px; font-weight: 500; color: var(--vscode-descriptionForeground); }
.cg-health-info { flex: 1; display: flex; flex-direction: column; gap: 2px; }
.cg-health-title { font-size: 12px; font-weight: 700; overflow-wrap: anywhere; }
.cg-health-sub { font-size: 10.5px; color: var(--vscode-descriptionForeground); overflow-wrap: anywhere; }
.cg-health-bar-track {
  margin-top: 4px; height: 5px;
  background: var(--vscode-panel-border);
  border-radius: 10px; overflow: hidden;
}
.cg-health-bar-fill {
  height: 100%; border-radius: 10px;
  transition: width 0.8s ease, background 0.4s ease;
}

/* ══════════════ SESSION STATS ROW ══════════════════════════ */
.cg-stats-row {
  display: flex; gap: 0;
  border-bottom: 1px solid var(--vscode-panel-border);
  background: var(--vscode-sideBarSectionHeader-background, var(--vscode-sideBar-background));
}
.cg-stat-cell {
  flex: 1; padding: 7px 4px;
  display: flex; flex-direction: column; align-items: center; gap: 1px;
  border-right: 1px solid var(--vscode-panel-border);
  transition: background 0.15s;
}
.cg-stat-cell:last-child { border-right: none; }
.cg-stat-num  { font-size: 15px; font-weight: 800; line-height: 1; }
.cg-stat-lbl  { max-width: 100%; overflow-wrap: anywhere; font-size: 9px; font-weight: 500; color: var(--vscode-descriptionForeground); text-align: center; letter-spacing: 0.2px; }
.cg-stat-cell.bugs   .cg-stat-num { color: var(--cg-red); }
.cg-stat-cell.fixed  .cg-stat-num { color: var(--cg-green); }
.cg-stat-cell.time   .cg-stat-num { color: var(--cg-blue); }
.cg-stat-cell.scans  .cg-stat-num { color: var(--cg-purple); }

/* ══════════════ RETURN TO WORK BANNER ══════════════════════ */
.cg-return-bar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 8px 10px; margin: 8px 12px 0;
  background: var(--cg-green-l); border: 1.5px solid var(--cg-green);
  border-radius: var(--cg-radius); font-size: 11px; color: var(--cg-green);
  font-weight: 600;
  animation: returnGlow 2.5s infinite ease-in-out;
}
@keyframes returnGlow {
  0%, 100% { box-shadow: 0 0 0 0 rgba(46, 125, 50, 0.25); }
  50% { box-shadow: 0 0 0 4px rgba(46, 125, 50, 0.25); }
}
.cg-jump-btn {
  font-size: 9.5px; color: var(--vscode-textLink-foreground);
  background: transparent; border: 1px solid var(--vscode-panel-border);
  border-radius: 4px; padding: 1px 5px; cursor: pointer;
  display: inline-flex; align-items: center; gap: 2px;
}
.cg-jump-btn:hover { background: var(--vscode-toolbar-hoverBackground); }

${PANEL_ACCESSIBILITY_CSS}

#issues-list, #detail-panel { min-width: 0; }
.cg-card-head, .cg-kv, .cg-val-bar { min-width: 0; }
.cg-kv-val { overflow-wrap: anywhere; }

/* hide/show helpers */
.hidden { display: none !important; }
</style>
</head>
<body>
<div id="webview-error" class="cg-card hidden" role="alert" aria-live="assertive"></div>

<!-- ══════════════ HEADER ══════════════════════════════════ -->
<div class="cg-header">
  <div class="cg-logo">
    <div class="cg-logo-icon">🛡️</div>
    CodePilotGuardian AI
  </div>
  <div class="cg-header-actions">
    <button class="cg-icon-btn" title="Settings" data-panel-command="openSettings">⚙️</button>
  </div>
</div>

<!-- ══════════════ CODE HEALTH RING ════════════════════════ -->
<div class="cg-health-bar">
  <div class="cg-health-info" style="min-width:0;width:100%;">
    <div class="cg-health-title" id="health-title">Analysis not run</div>
    <div class="cg-health-sub" id="health-sub">Static and deep scan results will appear here.</div>
  </div>
</div>

<!-- ══════════════ SESSION STATS ════════════════════════════ -->
<div class="cg-stats-row">
  <div class="cg-stat-cell bugs">
    <span class="cg-stat-num" id="stat-bugs">0</span>
    <span class="cg-stat-lbl">Detected</span>
  </div>
  <div class="cg-stat-cell fixed">
    <span class="cg-stat-num" id="stat-fixed">0</span>
    <span class="cg-stat-lbl">Fixed</span>
  </div>
  <div class="cg-stat-cell scans">
    <span class="cg-stat-num" id="stat-scans">0</span>
    <span class="cg-stat-lbl">Scans</span>
  </div>
</div>
<div style="display:flex;gap:6px;margin:6px 0 10px;">
  <button class="cg-btn sm" data-panel-command="sessionSummary">Session Summary</button>
  <button class="cg-btn sm" data-panel-command="teamInsights">Team Insights</button>
</div>

<!-- ══════════════ RETURN TO WORKING POSITION BANNER ═════════ -->
<div id="return-bar" class="cg-return-bar hidden">
  <div style="display:flex;align-items:center;gap:6px;min-width:0;">
    <span style="font-size:13px;">📍</span>
    <div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
      Jumped to bug &bull; <strong id="return-line-text">Line --</strong>
    </div>
  </div>
  <button class="cg-btn sm success" data-panel-command="returnToWork" title="Jump back to where you were working (Alt+B)">
    ↩ Return (Alt+B)
  </button>
</div>

<!-- ══════════════ MODE TABS ═══════════════════════════════ -->
<div class="cg-concept-banner">
  <strong>Issue concept and fix direction</strong> ? Select a finding to see why it matters, a concrete repair strategy, and the validation result.
</div>

<div class="cg-body">

  <!-- ═══ DETECTED ISSUES ═══ -->
  <div class="cg-card">
    <div class="cg-card-head">
      <span class="cg-card-title">
        🐛 Detected Issues
        <span id="issue-badge"></span>
      </span>
      <span style="font-size:10px;color:var(--vscode-descriptionForeground);">● Live</span>
    </div>
    <div id="issues-list">
      <div class="cg-empty">
        <div class="cg-empty-icon">📂</div>
        <div class="cg-empty-title">Open a File</div>
        <div class="cg-empty-sub">Open a Python, JavaScript or TypeScript file — CodePilotGuardian AI scans automatically.</div>
      </div>
    </div>
  </div>

  <!-- ═══ DETAIL PANEL ═══ -->
  <div id="detail-panel"></div>

  <!-- ═══ FIX ALL FOOTER (End of Panel) ═══ -->
  <div id="fix-all-footer" class="cg-card hidden">
    <div class="cg-card-body" style="display:flex;flex-direction:column;gap:6px;">
      <div style="display:flex;align-items:center;justify-content:space-between;font-size:11px;color:var(--vscode-descriptionForeground);">
        <span id="fix-all-summary">One preview at a time · Tab accepts · Esc stops</span>
        <span class="cg-key">Alt+Shift+A</span>
      </div>
      <button id="fix-all-btn" class="cg-btn success" data-panel-command="fixAll" style="width:100%;justify-content:center;padding:8px 12px;font-size:12px;" title="Preview fixes one at a time. Press Tab to accept each fix or Esc to stop. (Alt+Shift+A)">
        ✨ Preview Fixes One at a Time
      </button>
    </div>
  </div>

</div><!-- /cg-body -->

<div id="cg-initial-state" hidden>${this._e(initialState)}</div>
<script nonce="${nonce}">${panelScript}</script>
</body>
</html>`;
    }
}
