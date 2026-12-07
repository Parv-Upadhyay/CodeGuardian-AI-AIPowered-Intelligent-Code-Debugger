export type FixAllOutcome = 'applied' | 'skipped' | 'cancelled' | 'interrupted';
export interface FixAllAttemptResult { outcome: FixAllOutcome; reason?: string; applied?: boolean }
export interface FixAllSummary { applied: number; skipped: string[]; cancelled: boolean; interrupted: boolean }

/** Processes the latest issue list one item at a time, never retrying one issue ID in the same run. */
export async function runSequentialFixAll<T extends { issue_id: string; title: string }>(
    getCurrentIssues: () => T[],
    maxAttempts: number,
    attemptIssue: (issue: T) => Promise<FixAllAttemptResult>,
): Promise<FixAllSummary> {
    const attempted = new Set<string>();
    const summary: FixAllSummary = { applied: 0, skipped: [], cancelled: false, interrupted: false };
    for (let attempt = 0; attempt < maxAttempts; attempt++) {
        const issue = getCurrentIssues().find((candidate) => !attempted.has(candidate.issue_id));
        if (!issue) { break; }
        attempted.add(issue.issue_id);
        let result: FixAllAttemptResult;
        try {
            result = await attemptIssue(issue);
        } catch {
            result = { outcome: 'skipped', reason: 'operation failed; retry or inspect the CodePilotGuardian AI Output channel' };
        }
        if (result.outcome === 'applied' || result.applied) { summary.applied++; }
        if (result.outcome === 'skipped') { summary.skipped.push(`${issue.title}: ${result.reason || 'not applied'}`); }
        if (result.outcome === 'cancelled') {
            summary.cancelled = true;
            summary.skipped.push(`${issue.title}: ${result.reason || 'user cancelled'}`);
            break;
        }
        if (result.outcome === 'interrupted') {
            summary.interrupted = true;
            if (result.reason) { summary.skipped.push(`${issue.title}: ${result.reason}`); }
            break;
        }
    }
    return summary;
}
