import { DetectedIssue } from './apiClient';

function normalizedTitle(issue: DetectedIssue): Set<string> {
    return new Set(issue.title.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().split(/\s+/).filter((word) => word.length > 2));
}

function sameUnderlyingFinding(left: DetectedIssue, right: DetectedIssue): boolean {
    const a = left.location;
    const b = right.location;
    if (left.category !== right.category || a.file_path !== b.file_path) { return false; }
    if (a.line_start > b.line_end || b.line_start > a.line_end) { return false; }
    const first = normalizedTitle(left);
    const second = normalizedTitle(right);
    if (first.size === 0 || second.size === 0) { return left.title.toLowerCase() === right.title.toLowerCase(); }
    const overlap = [...first].filter((word) => second.has(word)).length;
    return overlap / Math.min(first.size, second.size) >= 0.75;
}

/** Merge duplicate static/deep descriptions without collapsing different categories or code locations. */
export function mergeAnalysisIssues(issues: DetectedIssue[]): DetectedIssue[] {
    const merged: DetectedIssue[] = [];
    for (const issue of issues) {
        const duplicateIndex = merged.findIndex((existing) => existing.issue_id === issue.issue_id || sameUnderlyingFinding(existing, issue));
        if (duplicateIndex < 0) { merged.push(issue); continue; }
        const existing = merged[duplicateIndex];
        merged[duplicateIndex] = {
            ...existing,
            description: issue.description.length > existing.description.length ? issue.description : existing.description,
            root_cause: existing.root_cause || issue.root_cause,
            evidence: existing.evidence || issue.evidence,
            confidence: existing.confidence === 'HIGH' || issue.confidence !== 'HIGH' ? existing.confidence : issue.confidence,
        };
    }
    return merged;
}
