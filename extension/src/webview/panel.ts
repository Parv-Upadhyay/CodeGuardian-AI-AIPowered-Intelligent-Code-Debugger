export {};

declare global {
    interface Window {
        acquireVsCodeApi: () => { postMessage(message: PanelMessage): void };
    }
}

interface PanelMessage {
    type: string;
    message?: string;
    source?: string;
    line?: number;
    column?: number;
    issueId?: string;
    action?: string;
}

interface PanelIssue {
    id: string;
    title: string;
    description?: string;
    root_cause?: string;
    severity?: string;
    category?: string;
    line?: number;
    confidence?: string;
    source?: string;
    selected?: boolean;
    fix_guidance?: { summary?: string; strategy?: string; example_fix?: string; do_not_change?: string };
}

interface PanelState {
    issues: PanelIssue[];
    issue?: PanelIssue | null;
    issue_cards_markup?: string;
    fix?: { has_patch?: boolean; explanation?: string; diff_patch?: string; side_effects?: string } | null;
    validation?: { status?: string; tests_passed?: number; tests_generated?: number; details?: string; test_output?: string } | null;
    issue_action?: { isProcessing?: boolean; validationStatus?: string; validationReason?: string; previewMessage?: string } | null;
    stats?: { bugsDetected?: number; bugsFixed?: number; filesScanned?: number };
    provider_used?: string;
    model_used?: string;
    scan_status?: { analysis_failed?: boolean; deep_scan_status?: string; deep_scan_reason?: string; provider_used?: string; model_used?: string };
    save_scan?: { phase: string; fileName: string; issueCount: number; outOfDate: boolean; error?: string; lastScanAt?: string; partial?: boolean };
    hasSavedPosition?: boolean;
    savedPositionLine?: number;
}

const vscode = window.acquireVsCodeApi();
const errorPanel = document.getElementById('webview-error');

function reportError(message: string, source?: string, line?: number, column?: number): void {
    const detail = `${message}${source ? ` (${source}:${line ?? 0}:${column ?? 0})` : ''}`;
    if (errorPanel) {
        errorPanel.textContent = `Panel script error: ${detail}`;
        errorPanel.classList.remove('hidden');
    }
    vscode.postMessage({ type: 'webviewError', message, source, line, column });
}

window.addEventListener('error', (event) => reportError(event.message || 'Webview script error', event.filename, event.lineno, event.colno));
window.addEventListener('unhandledrejection', (event) => {
    const reason = event.reason as { message?: string } | string | undefined;
    reportError(typeof reason === 'string' ? reason : reason?.message || 'Unhandled webview promise rejection');
});

function byId(id: string): HTMLElement | null { return document.getElementById(id); }
function setText(id: string, value: unknown): void {
    const el = byId(id);
    if (el) { el.textContent = String(value ?? ''); }
}
function escapeHtml(value: unknown): string {
    return String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function setVisible(id: string, visible: boolean): void {
    byId(id)?.classList.toggle('hidden', !visible);
}
function message(type: string, issueId?: string, action?: string): void {
    vscode.postMessage({ type, issueId, action });
}

function renderIssueDetail(issue: PanelIssue, fix: PanelState['fix'], validation: PanelState['validation'], state: PanelState): string {
    const validationStatus = validation?.status;
    const validationLabel = validationStatus === 'VERIFIED'
        ? 'Passed generated tests - review before applying'
        : validationStatus === 'FAILED'
            ? 'Failed generated tests - review before applying'
            : fix ? 'Not confirmed - review before applying' : '';
    let html = `<div class="cg-card"><div class="cg-card-head"><span class="cg-card-title">Root Cause</span><span class="cg-badge grey">${escapeHtml(issue.confidence)}</span></div><div class="cg-card-body">
      <div class="cg-kv"><span class="cg-kv-label">Cause</span><span class="cg-kv-val">${escapeHtml(issue.root_cause || issue.description)}</span></div>
      ${issue.fix_guidance ? `<div class="cg-kv"><span class="cg-kv-label">Concept</span><span class="cg-kv-val">${escapeHtml(issue.fix_guidance.summary)}</span></div><div class="cg-kv"><span class="cg-kv-label">Fix direction</span><span class="cg-kv-val">${escapeHtml(issue.fix_guidance.strategy)}</span></div><div class="cg-kv"><span class="cg-kv-label">Example</span><span class="cg-kv-val">${escapeHtml(issue.fix_guidance.example_fix || 'No safe example is available; review surrounding behavior before changing code.')}</span></div><div class="cg-kv"><span class="cg-kv-label">Preserve</span><span class="cg-kv-val">${escapeHtml(issue.fix_guidance.do_not_change)}</span></div>` : ''}
      <div class="cg-kv"><span class="cg-kv-label">Category</span><span class="cg-badge grey">${escapeHtml(issue.category)}</span></div>
      <div class="cg-kv"><span class="cg-kv-label">Source</span><span class="cg-kv-val">${escapeHtml(issue.source)}</span></div>
      ${state.provider_used ? `<div class="cg-kv"><span class="cg-kv-label">AI Provider</span><span class="cg-kv-val">${escapeHtml(state.provider_used)}</span></div>` : ''}
      ${state.model_used ? `<div class="cg-kv"><span class="cg-kv-label">Model used</span><span class="cg-kv-val">${escapeHtml(state.model_used)}</span></div>` : ''}
    </div></div>`;

    if (fix?.has_patch) {
        const passed = validationStatus === 'VERIFIED';
        const failed = validationStatus === 'FAILED';
        const reason = validation?.details || validation?.test_output || 'No validation details were provided.';
        html += `<div class="cg-card"><div class="cg-card-head"><span class="cg-card-title">${validationLabel}</span><span class="cg-badge ${passed ? 'success' : failed ? 'error' : 'warning'}">${passed ? 'TESTS PASSED' : failed ? 'TESTS FAILED' : 'REVIEW REQUIRED'}</span></div>
          <div class="cg-card-body"><div class="cg-kv-val">${escapeHtml(fix.explanation)}</div><div class="cg-val-bar" role="status" aria-live="polite">${escapeHtml(reason)}</div>
          <pre class="cg-diff">${escapeHtml(fix.diff_patch)}</pre>${fix.side_effects ? `<div class="cg-kv">${escapeHtml(fix.side_effects)}</div>` : ''}
          ${state.issue_action?.previewMessage ? `<div class="cg-val-bar" role="status" aria-live="polite">${escapeHtml(state.issue_action.previewMessage)}</div>` : ''}
          <div class="cg-btns"><button class="cg-btn ${passed ? 'success' : failed ? 'error' : 'warning'}" data-panel-command="applyFix">Preview in editor (Tab to accept)</button>
          <button class="cg-btn outline" data-panel-command="jumpToIssue">Jump to Line</button><button class="cg-btn outline" data-panel-command="generateTests">Tests</button></div></div></div>`;
    } else if (fix) {
        html += `<div class="cg-card"><div class="cg-card-head"><span class="cg-card-title">Repair Needs Review</span></div><div class="cg-card-body">${escapeHtml(fix.explanation || 'No safe source replacement was generated.')}</div></div>`;
    } else {
        const isProcessing = Boolean(state.issue_action?.isProcessing);
        const requestDisabled = isProcessing ? ' disabled aria-label="Synthesize and validate disabled: a fix is already being generated" title="A fix is already being generated for this issue."' : '';
        html += `<div class="cg-card"><div class="cg-card-body">${isProcessing ? '<div class="cg-val-bar" role="status" aria-live="polite">Synthesis and validation are in progress.</div>' : ''}${state.issue_action?.validationReason && !isProcessing ? `<div class="cg-val-bar" role="status" aria-live="polite">${escapeHtml(state.issue_action.validationReason)}</div>` : ''}<button class="cg-btn primary" data-panel-command="requestFix"${requestDisabled}>Synthesize &amp; Validate Fix</button></div></div>`;
    }
    if (state.issue_action?.validationStatus === 'ERROR' && fix?.has_patch) {
        html += `<div class="cg-card" role="alert"><div class="cg-card-body">${escapeHtml(state.issue_action.validationReason || 'Fix generation failed.')}</div></div>`;
    }
    return html;
}

function render(state: PanelState): void {
    try {
        const issues = Array.isArray(state.issues) ? state.issues : [];
        const status = state.scan_status;
        const saveScan = state.save_scan;
        const savedName = saveScan?.fileName.split(/[\\/]/).pop() || saveScan?.fileName;
        const lastScan = saveScan?.lastScanAt ? new Date(saveScan.lastScanAt).toLocaleString() : undefined;
        if (saveScan?.phase === 'scanning') {
            setText('health-title', 'Scanning...');
            setText('health-sub', `${savedName} | Previous results are out of date until this scan finishes.`);
        } else if (saveScan?.phase === 'dirty') {
            setText('health-title', 'Results out of date until saved');
            setText('health-sub', `${savedName} | ${issues.length} issue(s) from the last scan${lastScan ? ` at ${lastScan}` : ''}.`);
        } else if (saveScan?.phase === 'failed') {
            setText('health-title', 'Scan failed');
            setText('health-sub', `${savedName} | ${saveScan.error || 'The latest scan failed.'}${saveScan.outOfDate ? ' Previous results are out of date.' : ` Static partial results: ${issues.length} issue(s).`}`);
        } else if (saveScan?.phase === 'partial') {
            setText('health-title', `Static results (partial) — ${issues.length} issue(s)`);
            setText('health-sub', `${savedName} | AI deep scan is running.`);
        } else if (saveScan?.phase === 'complete') {
            setText('health-title', issues.length === 0 ? 'No issues found' : `${issues.length} ${issues.length === 1 ? 'issue' : 'issues'} found`);
            setText('health-sub', `${savedName} | ${issues.length} issue(s) | Last scan: ${lastScan || 'just completed'}`);
        } else {
            setText('health-title', status?.analysis_failed ? 'Analysis failed' : `${issues.length} ${issues.length === 1 ? 'issue' : 'issues'} detected`);
            setText('health-sub', status?.analysis_failed
                ? status.deep_scan_reason || 'Analysis request failed.'
                : `Static checks completed | Deep scan ${status?.deep_scan_status || 'not run'} | ${status?.provider_used || 'provider unknown'} / ${status?.model_used || 'model not used'}`);
        }
        setText('stat-bugs', state.stats?.bugsDetected ?? issues.length);
        setText('stat-fixed', state.stats?.bugsFixed ?? 0);
        setText('stat-scans', state.stats?.filesScanned ?? 0);
        setVisible('return-bar', Boolean(state.hasSavedPosition));
        if (state.hasSavedPosition && state.savedPositionLine) { setText('return-line-text', `Your work is at Line ${state.savedPositionLine}`); }

        const badge = byId('issue-badge');
        if (badge) { badge.textContent = status?.analysis_failed && !saveScan ? 'Analysis failed' : String(issues.length); }
        const list = byId('issues-list');
        if (list) {
            if (status?.analysis_failed && !saveScan) {
                list.innerHTML = `<div class="cg-empty" role="alert"><div class="cg-empty-title">Analysis failed</div><div class="cg-empty-sub">${escapeHtml(status.deep_scan_reason || 'Analysis request failed.')}</div></div>`;
            } else if (saveScan?.phase === 'failed' && issues.length === 0) {
                list.innerHTML = `<div class="cg-empty" role="alert"><div class="cg-empty-title">Scan failed</div><div class="cg-empty-sub">${escapeHtml(saveScan.error || 'The latest scan failed.')}${saveScan.outOfDate ? ' Previous results are out of date; no current issue count is available.' : ' No current results are available.'}</div></div>`;
            } else if (issues.length === 0) {
                list.innerHTML = `<div class="cg-empty"><div class="cg-empty-title">${saveScan?.phase === 'complete' ? 'No issues found' : 'No current findings'}</div><div class="cg-empty-sub">${saveScan?.phase === 'complete' ? '0 issues' : saveScan?.phase === 'scanning' ? 'Scanning saved content...' : 'Static checks and deep scan found no issues.'}</div></div>`;
            } else if (state.issue_cards_markup) {
                list.innerHTML = state.issue_cards_markup;
            } else {
                const rows: string[] = [];
                for (const issue of issues) {
                    try {
                        rows.push(`<article class="cg-issue-card"><button class="cg-issue-select" data-select-issue="${escapeHtml(issue.id)}">${escapeHtml(issue.title)} — Line ${escapeHtml(issue.line)}</button></article>`);
                    } catch (error) {
                        reportError(`Could not draw issue card: ${String(error)}`);
                    }
                }
                list.innerHTML = rows.join('');
            }
        }
        setVisible('fix-all-footer', issues.length > 0);
        setText('fix-all-summary', `${issues.length} issue(s) ready for sequential repair`);
        setText('fix-all-btn', issues.length > 1 ? `Preview Fixes One at a Time (${issues.length})` : 'Preview This Fix');

        const detail = byId('detail-panel');
        if (detail) {
            if (!state.issue) {
                detail.innerHTML = issues.length ? '<div class="cg-card"><div class="cg-empty"><div class="cg-empty-title">Select an Issue</div><div class="cg-empty-sub">Select a finding to see its cause, repair guidance, and validation result.</div></div></div>' : '';
            } else {
                try {
                    detail.innerHTML = renderIssueDetail(state.issue, state.fix, state.validation, state);
                } catch (error) {
                    reportError(`Could not draw selected issue: ${String(error)}`);
                    detail.innerHTML = '<div class="cg-card" role="alert">Could not draw this issue. Other findings remain available.</div>';
                }
            }
        }
    } catch (error) {
        reportError(`Could not update panel: ${String(error)}`);
    }
}

document.addEventListener('click', (event: MouseEvent) => {
    const target = event.target;
    if (!(target instanceof Element)) { return; }
    const commandButton = target.closest<HTMLElement>('[data-panel-command]');
    const command = commandButton?.dataset.panelCommand;
    if (command) { message(command); return; }
    const issueAction = target.closest<HTMLElement>('[data-issue-action]');
    if (issueAction?.dataset.issueAction) {
        message('issueAction', issueAction.dataset.issueId, issueAction.dataset.issueAction);
        return;
    }
    const select = target.closest<HTMLElement>('[data-select-issue]');
    if (select?.dataset.selectIssue) { message('selectIssue', select.dataset.selectIssue); }
});

window.addEventListener('message', (event: MessageEvent<{ type?: string; state?: PanelState }>) => {
    if (event.data?.type === 'stateUpdate' && event.data.state) { render(event.data.state); }
});

const initialState = byId('cg-initial-state')?.textContent;
if (initialState) {
    try { render(JSON.parse(initialState) as PanelState); }
    catch (error) { reportError(`Could not read initial panel state: ${String(error)}`); }
}
