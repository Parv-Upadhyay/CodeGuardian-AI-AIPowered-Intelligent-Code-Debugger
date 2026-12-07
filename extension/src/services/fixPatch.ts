export interface FixPatchIssue {
    issue_id: string;
    location: { line_start: number; line_end: number; file_path: string };
}

export interface FixPatchResponse {
    fix?: { issue_id: string; original_code: string; replacement_code: string };
}

export interface FixPatchSnapshot { version: number; text: string }

export interface SafeFixPatch {
    startLine: number;
    endLine: number;
    startCharacter: 0;
    endCharacter: number;
    original: string;
    replacement: string;
}

/** Match one exact logical snippet in the unchanged analysis snapshot and keep its source indentation/EOL. */
export function resolveSafeFixPatch(
    currentText: string,
    currentVersion: number,
    eol: string,
    response: FixPatchResponse,
    issue: FixPatchIssue | undefined,
    snapshot: FixPatchSnapshot | undefined,
): SafeFixPatch | undefined {
    const fix = response.fix;
    if (!issue || !fix || fix.issue_id !== issue.issue_id || !fix.original_code || !fix.replacement_code) { return undefined; }
    if (!snapshot || snapshot.version !== currentVersion || snapshot.text !== currentText) { return undefined; }

    const sourceLines = currentText.split(/\r\n|\n|\r/);
    const originalLines = fix.original_code.replace(/\r\n|\r|\n/g, '\n').replace(/\n$/, '').split('\n');
    if (!originalLines.length || originalLines.every((line) => !line.trim())) { return undefined; }

    const matches: number[] = [];
    for (let start = 0; start <= sourceLines.length - originalLines.length; start++) {
        const matchesSnippet = originalLines.every((line, offset) => sourceLines[start + offset].trim() === line.trim());
        if (matchesSnippet) { matches.push(start); }
    }
    if (matches.length !== 1) { return undefined; }

    const startLine = matches[0];
    const endLine = startLine + originalLines.length - 1;
    const issueStart = Math.max(0, issue.location.line_start - 1);
    const issueEnd = Math.max(issueStart, (issue.location.line_end || issue.location.line_start) - 1);
    if (endLine < issueStart || startLine > issueEnd) { return undefined; }

    const targetIndent = sourceLines[startLine].match(/^[\t ]*/)?.[0] ?? '';
    const replacementLines = fix.replacement_code.replace(/\r\n|\r|\n/g, '\n').replace(/\n$/, '').split('\n');
    const nonEmpty = replacementLines.filter((line) => line.trim());
    const minIndent = nonEmpty.length
        ? Math.min(...nonEmpty.map((line) => line.match(/^[\t ]*/)?.[0].length ?? 0))
        : 0;
    const replacement = replacementLines
        .map((line) => line.trim() ? targetIndent + line.slice(minIndent) : '')
        .join(eol);
    const lineEnding = currentText.match(/\r\n|\n|\r/)?.[0] ?? eol;
    const lineOffsets: number[] = [];
    let offset = 0;
    for (let line = 0; line < sourceLines.length; line++) {
        lineOffsets.push(offset);
        offset += sourceLines[line].length + (line < sourceLines.length - 1 ? lineEnding.length : 0);
    }
    const endCharacter = sourceLines[endLine].length;
    const endOffset = lineOffsets[endLine] + endCharacter;
    return {
        startLine,
        endLine,
        startCharacter: 0,
        endCharacter,
        original: currentText.slice(lineOffsets[startLine], endOffset),
        replacement,
    };
}
