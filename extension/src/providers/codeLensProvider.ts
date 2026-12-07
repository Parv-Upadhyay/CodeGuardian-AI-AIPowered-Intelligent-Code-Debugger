import * as vscode from 'vscode';
import { DetectedIssue, FixAndValidateResponse } from '../services/apiClient';
import { CODE_LENS_ACTION_LABELS, getOneIssuePerLine } from '../ui/accessibility';

export interface ActiveInlineLensFix {
    issue: DetectedIssue;
    resp: FixAndValidateResponse;
}

export class CodeGuardianCodeLensProvider implements vscode.CodeLensProvider {
    private issues: DetectedIssue[] = [];
    private freshnessLabel = '';
    private activeFix?: ActiveInlineLensFix;
    private _onDidChangeCodeLenses = new vscode.EventEmitter<void>();
    public readonly onDidChangeCodeLenses = this._onDidChangeCodeLenses.event;

    public setIssues(issues: DetectedIssue[], freshnessLabel = '') {
        this.issues = issues;
        this.freshnessLabel = freshnessLabel;
        if (this.activeFix && !issues.some((issue) => issue.issue_id === this.activeFix!.issue.issue_id)) {
            this.activeFix = undefined;
            this.syncTabContext();
        }
        this._onDidChangeCodeLenses.fire();
    }

    public setActiveInlineFix(issue: DetectedIssue, resp: FixAndValidateResponse) {
        if (!resp?.fix || typeof resp.fix.replacement_code !== 'string') { return; }
        this.activeFix = {
            issue,
            resp,
        };
        this.syncTabContext();
        this._onDidChangeCodeLenses.fire();
    }

    public getActiveInlineFix(): ActiveInlineLensFix | undefined { return this.activeFix; }

    public clearActiveInlineFix() {
        if (this.activeFix) {
            this.activeFix = undefined;
            this.syncTabContext();
            this._onDidChangeCodeLenses.fire();
        } else {
            vscode.commands.executeCommand('setContext', 'codeguardian.activeInlineFix', false);
        }
    }

    public syncTabContext(editor: vscode.TextEditor | undefined = vscode.window.activeTextEditor) {
        if (!this.activeFix || !editor) {
            vscode.commands.executeCommand('setContext', 'codeguardian.activeInlineFix', false);
            return;
        }
        const targetPath = (this.activeFix.issue.location.file_path || '').toLowerCase();
        const editorPath = (editor.document.fileName || '').toLowerCase();
        if (targetPath && editorPath && targetPath !== editorPath) {
            vscode.commands.executeCommand('setContext', 'codeguardian.activeInlineFix', false);
            return;
        }
        const cursorLine = editor.selection.active.line;
        const startLine = Math.max(0, this.activeFix.issue.location.line_start - 1);
        const endLine = Math.max(startLine, (this.activeFix.issue.location.line_end || this.activeFix.issue.location.line_start) - 1);
        vscode.commands.executeCommand('setContext', 'codeguardian.activeInlineFix', cursorLine >= startLine && cursorLine <= endLine);
    }

    public provideCodeLenses(_document: vscode.TextDocument, _token: vscode.CancellationToken): vscode.CodeLens[] {
        const lenses: vscode.CodeLens[] = [];
        if (!vscode.workspace.getConfiguration('codeguardian').get<boolean>('enableCodeLens', true)) { return lenses; }

        for (const issue of getOneIssuePerLine(this.issues)) {
            const line = Math.max(0, issue.location.line_start - 1);
            const range = new vscode.Range(line, 0, line, 0);
            const hasActiveFix = this.activeFix?.issue.issue_id === issue.issue_id;
            lenses.push(new vscode.CodeLens(range, {
                title: hasActiveFix ? '$(check) Tab to accept · Esc to reject' : `${this.freshnessLabel ? `$(warning) ${this.freshnessLabel} · ` : ''}$(check-all) ${CODE_LENS_ACTION_LABELS[0]}`,
                command: hasActiveFix ? 'codeguardian.acceptInlineFix' : 'codeguardian.suggestAndValidateFix',
                arguments: hasActiveFix ? undefined : [issue],
            }));
            lenses.push(new vscode.CodeLens(range, {
                title: `${this.freshnessLabel ? `$(warning) ${this.freshnessLabel} · ` : ''}$(question) ${CODE_LENS_ACTION_LABELS[1]}`,
                command: 'codeguardian.explainBug',
                arguments: [issue],
            }));
        }
        return lenses;
    }
}
