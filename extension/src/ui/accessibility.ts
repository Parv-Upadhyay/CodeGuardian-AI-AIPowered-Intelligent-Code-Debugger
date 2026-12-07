export const CODE_LENS_ACTION_LABELS = ['Fix', 'Explain'] as const;

export interface HasIssueLine {
    issue_id: string;
    location: { line_start: number };
}

/** Keep CodeLens actions to one pair for each source line. */
export function getOneIssuePerLine<T extends HasIssueLine>(issues: T[]): T[] {
    const seen = new Set<number>();
    return issues.filter((issue) => {
        const line = issue.location.line_start;
        if (seen.has(line)) { return false; }
        seen.add(line);
        return true;
    });
}

export interface IssueCardModel {
    id: string;
    title: string;
    severity: string;
    category: string;
    line: number;
    selected: boolean;
    isProcessing: boolean;
    validationStatus?: string;
    validationReason?: string;
    previewMessage?: string;
    hasFix: boolean;
}

function escapeHtml(value: string): string {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[char]!));
}

export function validationLabel(status?: string): string {
    if (status === 'VERIFIED') { return 'Passed generated tests - review before applying'; }
    if (status === 'FAILED') { return 'Failed generated tests - review before applying'; }
    if (!status || status === 'IN_PROGRESS') { return status ? 'Generated tests are running.' : ''; }
    if (status === 'APPLIED') { return 'Fix applied. Save the file to run the next scan.'; }
    return 'Not confirmed - review before applying';
}

export function renderIssueCard(issue: IssueCardModel): string {
    const severityClass = issue.severity === 'ERROR' ? 'error' : issue.severity === 'WARNING' ? 'warning' : 'info';
    const progress = issue.isProcessing ? 'Suggesting and validating…' : '';
    const validationStatus = validationLabel(issue.validationStatus);
    const reason = issue.validationReason || '';
    return `<article class="cg-issue-card${issue.selected ? ' selected' : ''}" data-issue-id="${escapeHtml(issue.id)}">
      <button type="button" class="cg-issue-select" data-select-issue="${escapeHtml(issue.id)}" aria-pressed="${issue.selected}">
        <span class="cg-issue-icon" aria-hidden="true">${issue.severity === 'ERROR' ? '🔴' : issue.severity === 'WARNING' ? '🟡' : '🔵'}</span>
        <span class="cg-issue-info">
          <span class="cg-issue-title">${escapeHtml(issue.title)}</span>
          <span class="cg-issue-meta"><span class="cg-badge ${severityClass}">${escapeHtml(issue.severity)}</span><span class="cg-badge grey">${escapeHtml(issue.category)}</span><span>Line ${issue.line}</span></span>
        </span>
      </button>
      <div class="cg-issue-actions" role="group" aria-label="Actions for ${escapeHtml(issue.title)}">
        <button type="button" class="cg-btn outline" data-issue-action="explain" data-issue-id="${escapeHtml(issue.id)}">Explain</button>
        <button type="button" class="cg-btn primary" data-issue-action="suggest" data-issue-id="${escapeHtml(issue.id)}"${issue.isProcessing ? ' disabled aria-label="Suggest fix disabled: a fix is already being generated" title="A fix is already being generated for this issue."' : ''}>Suggest fix</button>
        <button type="button" class="cg-btn success" data-issue-action="apply" data-issue-id="${escapeHtml(issue.id)}"${issue.hasFix ? '' : ' disabled aria-label="Apply fix disabled: no candidate fix exists" title="Suggest a fix before applying it."'}>${issue.hasFix ? 'Preview fix · Tab to accept' : 'Apply fix'}</button>
      </div>
      <div class="cg-issue-action-status${progress || validationStatus || reason || issue.previewMessage ? '' : ' hidden'}" role="status" aria-live="polite">
        ${progress ? `<strong>${escapeHtml(progress)}</strong>` : ''}${validationStatus ? `<span>Validation: ${escapeHtml(validationStatus)}</span>` : ''}${reason ? `<span>${escapeHtml(reason)}</span>` : ''}${issue.previewMessage ? `<span>${escapeHtml(issue.previewMessage)}</span>` : ''}
      </div>
    </article>`;
}

/** Responsive issue-card layout styles included with the panel's existing theme styles. */
export const PANEL_ACCESSIBILITY_CSS = `
.cg-issue-card { min-width: 0; padding: 7px 9px; border-bottom: 1px solid var(--vscode-panel-border); }
.cg-issue-card.selected { background: var(--vscode-list-activeSelectionBackground); }
.cg-issue-select { display: flex; width: 100%; min-width: 0; gap: 8px; align-items: flex-start; text-align: left; border: 0; background: transparent; color: inherit; cursor: pointer; padding: 0; }
.cg-issue-select:focus-visible, .cg-issue-actions .cg-btn:focus-visible { outline: 2px solid var(--vscode-focusBorder); outline-offset: 2px; }
.cg-issue-title { display: block; white-space: normal; overflow-wrap: anywhere; word-break: break-word; }
.cg-issue-meta { min-width: 0; }
.cg-issue-actions { display: flex; flex-wrap: wrap; gap: 5px; min-width: 0; margin: 7px 0 0 22px; }
.cg-issue-actions .cg-btn { flex: 1 1 5rem; min-width: 0; max-width: 100%; justify-content: center; white-space: normal; overflow-wrap: anywhere; }
.cg-issue-actions .cg-btn:disabled { opacity: .55; cursor: not-allowed; }
.cg-issue-action-status { display: flex; flex-direction: column; gap: 2px; margin: 6px 0 0 22px; min-width: 0; color: var(--vscode-descriptionForeground); font-size: 10.5px; overflow-wrap: anywhere; }
@media (max-width: 320px) {
  .cg-issue-card { padding-inline: 5px; }
  .cg-issue-actions { margin-left: 0; }
  .cg-issue-actions .cg-btn { flex-basis: 100%; }
  .cg-issue-action-status { margin-left: 0; }
}
`;
