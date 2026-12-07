import * as vscode from 'vscode';
import { DetectedIssue } from '../services/apiClient';
import { validationLabel } from '../ui/accessibility';

export class CodeGuardianDiagnostics {
    private diagnosticCollection: vscode.DiagnosticCollection;
    private currentIssues = new Map<string, Map<string, DetectedIssue>>();
    private validationByIssue = new Map<string, { status: string; reason: string }>();
    private freshnessByUri = new Map<string, string>();

    constructor() {
        this.diagnosticCollection = vscode.languages.createDiagnosticCollection('codeguardian');
    }

    public updateDiagnostics(uri: vscode.Uri, issues: DetectedIssue[], freshnessMessage?: string) {
        const uriKey = uri.toString();
        if (freshnessMessage) { this.freshnessByUri.set(uriKey, freshnessMessage); }
        else { this.freshnessByUri.delete(uriKey); }
        const documentIssues = new Map<string, DetectedIssue>();
        const diagnostics: vscode.Diagnostic[] = [];

        for (const issue of issues) {
            documentIssues.set(issue.issue_id, issue);

            const startLine = Math.max(0, issue.location.line_start - 1);
            const endLine = Math.max(startLine, issue.location.line_end - 1);
            const startCol = Math.max(0, issue.location.col_start ?? 0);
            const endCol = Math.max(startCol, issue.location.col_end ?? startCol + 1);

            const range = new vscode.Range(startLine, startCol, endLine, endCol);

            let severity = vscode.DiagnosticSeverity.Warning;
            if (issue.severity === 'ERROR') {
                severity = vscode.DiagnosticSeverity.Error;
            } else if (issue.severity === 'INFORMATION') {
                severity = vscode.DiagnosticSeverity.Information;
            } else if (issue.severity === 'HINT') {
                severity = vscode.DiagnosticSeverity.Hint;
            }

            const validation = this.validationByIssue.get(issue.issue_id);
            const validationText = validation
                ? ` Fix status: ${validationLabel(validation.status)}. ${validation.reason}`
                : '';
            const diagnostic = new vscode.Diagnostic(
                range,
                `[CodePilotGuardian AI] ${issue.title}: ${issue.description} (Confidence: ${issue.confidence}).${validationText}${freshnessMessage ? ` ${freshnessMessage}` : ''}`,
                severity
            );

            diagnostic.source = `CodePilotGuardian AI (${issue.source})`;
            diagnostic.code = issue.issue_id;

            diagnostics.push(diagnostic);
        }

        this.currentIssues.set(uriKey, documentIssues);
        this.diagnosticCollection.set(uri, diagnostics);
    }

    public updateFixValidation(issueId: string, status: string, reason: string): void {
        this.validationByIssue.set(issueId, { status, reason });
        for (const [uriKey, issues] of this.currentIssues) {
            if (!issues.has(issueId)) { continue; }
            const uri = vscode.Uri.parse(uriKey);
            this.updateDiagnostics(uri, Array.from(issues.values()), this.freshnessByUri.get(uriKey));
            return;
        }
    }

    public clearFixValidation(issueId: string): void {
        this.validationByIssue.delete(issueId);
        for (const [uriKey, issues] of this.currentIssues) {
            if (!issues.has(issueId)) { continue; }
            this.updateDiagnostics(vscode.Uri.parse(uriKey), Array.from(issues.values()), this.freshnessByUri.get(uriKey));
            return;
        }
    }

    public getIssueById(uri: vscode.Uri, issueId: string): DetectedIssue | undefined {
        return this.currentIssues.get(uri.toString())?.get(issueId);
    }

    public clear(uri: vscode.Uri) {
        this.diagnosticCollection.delete(uri);
        this.currentIssues.delete(uri.toString());
        this.freshnessByUri.delete(uri.toString());
    }

    public dispose() {
        this.diagnosticCollection.dispose();
    }
}
