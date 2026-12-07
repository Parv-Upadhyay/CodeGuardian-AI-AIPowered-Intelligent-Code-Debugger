export interface FixPreviewLine {
    line: number;
    text: string;
}

/** Lay proposed lines beside the struck-through source lines; overflow lines continue below the range. */
export function buildFixPreviewLines(startLine: number, endLine: number, replacement: string): FixPreviewLine[] {
    const oldLineCount = Math.max(1, endLine - startLine + 1);
    const newLines = replacement.split(/\r\n|\r|\n/);
    return newLines.map((text, index) => ({
        line: Math.min(startLine + index, endLine),
        text: `${index >= oldLineCount ? '\n' : ''}  + ${text}`,
    }));
}
