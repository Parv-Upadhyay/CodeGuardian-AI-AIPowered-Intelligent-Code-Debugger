let fixPreviewPending = false;

export function setFixPreviewPending(pending: boolean): void { fixPreviewPending = pending; }
export function isFixPreviewPending(): boolean { return fixPreviewPending; }
