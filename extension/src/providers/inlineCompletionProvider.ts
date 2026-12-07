import * as vscode from 'vscode';
import { CodeGuardianApiClient } from '../services/apiClient';
import { isFixPreviewPending } from '../services/fixPreviewState';

export class CodeGuardianInlineCompletionProvider implements vscode.InlineCompletionItemProvider {
    private lastRequestTime = 0;
    private debounceMs = 280;

    constructor(private apiClient: CodeGuardianApiClient) {}

    public async provideInlineCompletionItems(
        document: vscode.TextDocument,
        position: vscode.Position,
        context: vscode.InlineCompletionContext,
        token: vscode.CancellationToken
    ): Promise<vscode.InlineCompletionList | vscode.InlineCompletionItem[] | undefined> {
        if (isFixPreviewPending()) { return undefined; }
        const config = vscode.workspace.getConfiguration('codeguardian');
        const enabled = config.get<boolean>('enableInlineCompletions', true);
        if (!enabled) {
            return undefined;
        }

        // Avoid hammering while fast typing
        const now = Date.now();
        if (now - this.lastRequestTime < this.debounceMs) {
            return undefined;
        }
        this.lastRequestTime = now;

        const lang = document.languageId;
        const supported = ['python', 'javascript', 'typescript', 'javascriptreact', 'typescriptreact', 'java', 'cpp', 'c', 'go'];
        if (!supported.includes(lang)) {
            return undefined;
        }

        const fullText = document.getText();
        const offset = document.offsetAt(position);
        const prefix = fullText.substring(0, offset);
        const suffix = fullText.substring(offset);

        // Don't trigger if line has no meaningful context
        const lineText = document.lineAt(position.line).text;
        const linePrefix = lineText.substring(0, position.character).trim();
        if (linePrefix.length === 0 && position.line === 0) {
            return undefined;
        }

        try {
            const completion = await this.apiClient.getInlineCompletion(
                document.fileName,
                prefix,
                suffix,
                position.line,
                position.character,
                lang
            );

            if (token.isCancellationRequested || !completion) {
                return undefined;
            }

            const item = new vscode.InlineCompletionItem(
                completion,
                new vscode.Range(position, position)
            );

            return [item];
        } catch {
            return undefined;
        }
    }
}

