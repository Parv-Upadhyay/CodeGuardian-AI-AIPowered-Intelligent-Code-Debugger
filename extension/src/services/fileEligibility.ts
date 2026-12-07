const EXTENSIONS_BY_LANGUAGE: Record<string, Set<string>> = {
    python: new Set(['.py', '.pyw']),
    javascript: new Set(['.js', '.mjs', '.cjs']),
    typescript: new Set(['.ts', '.mts', '.cts']),
    javascriptreact: new Set(['.jsx']),
    typescriptreact: new Set(['.tsx']),
    java: new Set(['.java']),
    c: new Set(['.c', '.h']),
    cpp: new Set(['.cc', '.cpp', '.cxx', '.hpp', '.hh', '.h']),
    go: new Set(['.go']),
    rust: new Set(['.rs']),
    csharp: new Set(['.cs']),
};

export function isAnalyzableFile(uri: { scheme: string }, fileName: string, languageId: string): boolean {
    if (uri.scheme !== 'file') { return false; }
    const extensions = EXTENSIONS_BY_LANGUAGE[languageId];
    if (!extensions) { return false; }
    const fileExtension = fileName.slice(fileName.lastIndexOf('.')).toLowerCase();
    return extensions.has(fileExtension);
}
