import type { AnalysisStatus } from './apiClient';

export interface VersionedScanStatus {
    documentKey: string;
    documentVersion: number;
    deepScanRequested: boolean;
    status: AnalysisStatus;
}

export function shouldApplyScanStatus(
    current: VersionedScanStatus | undefined,
    incoming: VersionedScanStatus,
    activeDocumentKey: string,
    activeDocumentVersion: number,
): boolean {
    if (incoming.documentKey !== activeDocumentKey || incoming.documentVersion !== activeDocumentVersion) {
        return false;
    }
    if (!current || current.documentKey !== activeDocumentKey || current.documentVersion !== activeDocumentVersion) {
        return true;
    }
    return !(current.deepScanRequested && !incoming.deepScanRequested);
}
