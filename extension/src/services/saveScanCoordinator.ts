import { DetectedIssue } from './apiClient';
import { mergeAnalysisIssues } from './mergeAnalysisIssues';

export interface SavedDocument {
    key: string;
    fileName: string;
    version: number;
    content: string;
}

export interface SaveScanState {
    documentKey: string;
    fileName: string;
    version: number;
    phase: 'idle' | 'scanning' | 'partial' | 'complete' | 'failed' | 'dirty';
    issues: DetectedIssue[];
    outOfDate: boolean;
    error?: string;
    lastScanAt?: string;
    scanCount: number;
}

type StaticIssueProvider = (document: SavedDocument) => Promise<DetectedIssue[]>;
type DeepIssueProvider = (document: SavedDocument) => Promise<DetectedIssue[] | undefined>;

export class SaveScanCoordinator {
    private readonly states = new Map<string, SaveScanState>();
    private readonly generations = new Map<string, number>();
    private activeDocumentKey?: string;
    private completedScans = 0;

    constructor(private readonly onUpdate: (state: SaveScanState) => void) {}

    public get scanCount(): number { return this.completedScans; }

    public getState(documentKey: string): SaveScanState {
        return this.states.get(documentKey) ?? {
            documentKey,
            fileName: documentKey,
            version: -1,
            phase: 'idle',
            issues: [],
            outOfDate: false,
            scanCount: this.completedScans,
        };
    }

    public setActiveDocument(documentKey: string | undefined): void {
        this.activeDocumentKey = documentKey;
        if (documentKey && this.states.has(documentKey)) { this.store(this.getState(documentKey)); }
    }

    public markDirty(documentKey: string): void {
        this.generations.set(documentKey, (this.generations.get(documentKey) ?? 0) + 1);
        const current = this.getState(documentKey);
        if (current.phase === 'idle') { return; }
        const next = { ...current, phase: 'dirty' as const, outOfDate: true };
        this.states.set(documentKey, next);
        this.publish(next);
    }

    public async save(document: SavedDocument, runStatic: StaticIssueProvider, runDeep?: DeepIssueProvider): Promise<void> {
        const generation = (this.generations.get(document.key) ?? 0) + 1;
        this.generations.set(document.key, generation);
        const previous = this.getState(document.key);
        this.store({
            ...previous,
            documentKey: document.key,
            fileName: document.fileName,
            version: document.version,
            phase: 'scanning',
            outOfDate: true,
            error: undefined,
            scanCount: this.completedScans,
        });

        try {
            const staticIssues = await runStatic(document);
            if (!this.isCurrent(document.key, generation)) { return; }

            if (!runDeep) {
                this.finish(document, generation, staticIssues, undefined);
                return;
            }

            this.store({
                ...this.getState(document.key),
                phase: 'partial',
                issues: staticIssues,
                outOfDate: false,
                error: undefined,
            });
            try {
                const deepIssues = await runDeep(document);
                if (!this.isCurrent(document.key, generation)) { return; }
                if (deepIssues === undefined) {
                    this.finish(document, generation, staticIssues, undefined);
                    return;
                }
                this.finish(document, generation, mergeAnalysisIssues([...staticIssues, ...deepIssues]), undefined);
            } catch (error) {
                if (!this.isCurrent(document.key, generation)) { return; }
                this.finish(document, generation, staticIssues, this.errorMessage(error), true);
            }
        } catch (error) {
            if (!this.isCurrent(document.key, generation)) { return; }
            const previousState = this.getState(document.key);
            this.finish(document, generation, previousState.issues, this.errorMessage(error));
        }
    }

    private finish(document: SavedDocument, generation: number, issues: DetectedIssue[], error?: string, partial = false): void {
        if (!this.isCurrent(document.key, generation)) { return; }
        this.completedScans += 1;
        this.store({
            ...this.getState(document.key),
            documentKey: document.key,
            fileName: document.fileName,
            version: document.version,
            phase: error ? 'failed' : 'complete',
            issues,
            outOfDate: Boolean(error && !partial),
            error,
            lastScanAt: new Date().toISOString(),
            scanCount: this.completedScans,
        });
    }

    private isCurrent(documentKey: string, generation: number): boolean {
        return this.generations.get(documentKey) === generation;
    }

    private errorMessage(error: unknown): string {
        const message = error instanceof Error ? error.message : String(error);
        return /429|rate.?limit/i.test(message) ? `AI provider rate limited the scan: ${message}` : `Scan failed: ${message}`;
    }

    private store(state: SaveScanState): void {
        const current = { ...state, scanCount: this.completedScans };
        this.states.set(current.documentKey, current);
        for (const [key, saved] of this.states) {
            if (key !== current.documentKey && saved.scanCount !== this.completedScans) {
                this.states.set(key, { ...saved, scanCount: this.completedScans });
            }
        }
        this.publish(current);
    }

    private publish(state: SaveScanState): void {
        if (state.documentKey === this.activeDocumentKey) { this.onUpdate({ ...state, issues: [...state.issues] }); }
    }
}
