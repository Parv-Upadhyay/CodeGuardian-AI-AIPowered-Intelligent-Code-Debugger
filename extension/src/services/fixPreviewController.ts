export type FixPreviewOutcome = 'accepted' | 'rejected' | 'interrupted' | 'stale' | 'failed' | 'busy';

export interface FixPreviewRequest<Editor, Range> {
    editor: Editor;
    documentKey: string;
    documentVersion: number;
    issueId: string;
    range: Range;
    original: string;
    replacement: string;
    data?: unknown;
}

export interface FixPreviewHost<Editor, Range> {
    setPendingContext(pending: boolean): Promise<void> | void;
    show(request: FixPreviewRequest<Editor, Range>): void;
    clear(request: FixPreviewRequest<Editor, Range>): void;
    isCurrent(request: FixPreviewRequest<Editor, Range>): boolean;
    apply(request: FixPreviewRequest<Editor, Range>): Promise<boolean>;
    notify(message: string): void;
    completed(request: FixPreviewRequest<Editor, Range>, outcome: FixPreviewOutcome): void;
}

export interface SingleEditEditor<Range> {
    edit(
        callback: (edit: { replace(range: Range, replacement: string): void }) => void,
        options: { undoStopBefore: boolean; undoStopAfter: boolean },
    ): PromiseLike<boolean>;
}

/** Apply one range replacement as a single undoable VS Code editor transaction. */
export async function applyInPlaceFix<Editor extends SingleEditEditor<Range>, Range>(
    editor: Editor,
    range: Range,
    replacement: string,
): Promise<boolean> {
    return await editor.edit((edit) => edit.replace(range, replacement), { undoStopBefore: true, undoStopAfter: true });
}

interface Pending<Editor, Range> {
    request: FixPreviewRequest<Editor, Range>;
    resolve: (result: FixPreviewOutcome) => void;
    ready: boolean;
}

/** Owns at most one transient preview and settles every path, including host/decorator failures. */
export class FixPreviewController<Editor, Range> {
    private pending?: Pending<Editor, Range>;

    constructor(private readonly host: FixPreviewHost<Editor, Range>) {}

    public hasPending(): boolean { return Boolean(this.pending); }

    public begin(request: FixPreviewRequest<Editor, Range>): Promise<FixPreviewOutcome> {
        if (this.pending) {
            this.host.notify('Another fix preview is already active. Accept or reject it first.');
            return Promise.resolve('busy');
        }
        return new Promise<FixPreviewOutcome>((resolve) => {
            const pending: Pending<Editor, Range> = { request, resolve, ready: false };
            this.pending = pending;
            void this.activate(pending);
        });
    }

    private async activate(pending: Pending<Editor, Range>): Promise<void> {
        try {
            await this.host.setPendingContext(true);
            if (this.pending !== pending) { return; }
            this.host.show(pending.request);
            pending.ready = true;
            this.host.notify('Tab = accept, Esc = reject');
        } catch {
            await this.finish(pending, 'failed', 'Could not show the fix preview. The proposed fix remains available in the panel.');
        }
    }

    public async accept(): Promise<FixPreviewOutcome> {
        const pending = this.pending;
        if (!pending?.ready) { return 'busy'; }
        if (!this.host.isCurrent(pending.request)) {
            await this.finish(pending, 'stale', 'Fix preview is out of date. Request a fresh fix.');
            return 'stale';
        }

        this.pending = undefined;
        await this.clear(pending.request);
        let outcome: FixPreviewOutcome = 'failed';
        try {
            outcome = await this.host.apply(pending.request) ? 'accepted' : 'failed';
        } catch {
            outcome = 'failed';
        }
        if (outcome === 'failed') { this.host.notify('Could not apply the fix. The proposed fix remains available in the panel.'); }
        this.finishCallback(pending, outcome);
        return outcome;
    }

    public async reject(): Promise<FixPreviewOutcome> {
        const pending = this.pending;
        if (!pending) { return 'rejected'; }
        await this.finish(pending, 'rejected', 'Fix preview dismissed. The file was not changed.');
        return 'rejected';
    }

    public async cancelForDocument(documentKey: string, reason = 'The file changed. Fix preview cancelled.'): Promise<void> {
        const pending = this.pending;
        if (pending?.request.documentKey === documentKey) {
            await this.finish(pending, 'interrupted', reason);
        }
    }

    public async cancelForEditor(documentKey: string | undefined): Promise<void> {
        const pending = this.pending;
        if (pending && pending.request.documentKey !== documentKey) {
            await this.finish(pending, 'interrupted', 'Editor changed. Fix preview cancelled.');
        }
    }

    public async cancelForCursor(documentKey: string, line: number, reason = 'Cursor moved away. Fix preview cancelled.'): Promise<void> {
        const pending = this.pending;
        if (pending && pending.request.documentKey === documentKey
            && (line < getStartLine(pending.request.range) || line > getEndLine(pending.request.range))) {
            await this.finish(pending, 'interrupted', reason);
        }
    }

    public async dispose(): Promise<void> {
        const pending = this.pending;
        if (pending) { await this.finish(pending, 'interrupted'); }
    }

    private async finish(pending: Pending<Editor, Range>, outcome: FixPreviewOutcome, message?: string): Promise<void> {
        if (this.pending !== pending) { return; }
        this.pending = undefined;
        await this.clear(pending.request);
        if (message) { this.host.notify(message); }
        this.finishCallback(pending, outcome);
    }

    private async clear(request: FixPreviewRequest<Editor, Range>): Promise<void> {
        try { this.host.clear(request); } catch { /* Cleanup must not block the editor or panel. */ }
        try { await this.host.setPendingContext(false); } catch { /* A stale context must not keep the preview active. */ }
    }

    private finishCallback(pending: Pending<Editor, Range>, outcome: FixPreviewOutcome): void {
        try { this.host.completed(pending.request, outcome); } catch { /* UI refresh failures must not strand the command. */ }
        pending.resolve(outcome);
    }
}

function getStartLine(range: unknown): number {
    return (range as { start?: { line?: number } })?.start?.line ?? 0;
}

function getEndLine(range: unknown): number {
    return (range as { end?: { line?: number } })?.end?.line ?? getStartLine(range);
}
