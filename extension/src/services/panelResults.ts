import { AnalysisStatus, DetectedIssue } from './apiClient';

export class PanelResults {
    private readonly documents = new Map<string, { issues: DetectedIssue[]; status?: AnalysisStatus; documentVersion?: number; deepScanRequested?: boolean }>();

    public set(documentKey: string, issues: DetectedIssue[], status?: AnalysisStatus): void {
        const previous = this.documents.get(documentKey);
        this.documents.set(documentKey, { issues, status: status ?? previous?.status });
    }

    public setStatus(documentKey: string, status: AnalysisStatus, documentVersion: number, deepScanRequested: boolean): void {
        const previous = this.documents.get(documentKey);
        this.documents.set(documentKey, { issues: previous?.issues ?? [], status, documentVersion, deepScanRequested });
    }

    public get(documentKey: string) { return this.documents.get(documentKey); }
}
