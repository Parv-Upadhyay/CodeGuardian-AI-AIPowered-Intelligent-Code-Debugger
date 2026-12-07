import * as http from 'http';
import * as https from 'https';
import * as vscode from 'vscode';
import * as crypto from 'crypto';

export interface IssueLocation {
    file_path: string;
    line_start: number;
    line_end: number;
    col_start?: number;
    col_end?: number;
}

export interface DetectedIssue {
    issue_id: string;
    project_id: string;
    location: {
        file_path: string;
        line_start: number;
        line_end: number;
        col_start: number;
        col_end: number;
    };
    category: string;
    severity: string;
    confidence: string;
    title: string;
    description: string;
    root_cause?: string;
    source: string;
    status: string;
    evidence?: string;
    fix_guidance?: {
        summary: string;
        strategy: string;
        example_fix?: string | null;
        do_not_change: string;
    };
}

export interface FixSuggestion {
    fix_id: string;
    issue_id: string;
    original_code: string;
    replacement_code: string;
    fixed_code?: string;
    diff_patch: string;
    explanation: string;
    side_effects?: string;
    iteration: number;
}

export interface ValidationResult {
    validation_id: string;
    fix_id: string;
    status: string;
    tests_generated: number;
    tests_passed: number;
    test_output?: string;
    static_checks_passed: boolean;
    details?: string;
}

export interface GeneratedTest {
    test_id: string;
    issue_id: string;
    test_file_path: string;
    test_code: string;
    test_framework: string;
    test_type: string;
}

export interface FixAndValidateResponse {
    fix: FixSuggestion;
    validation: ValidationResult;
    tests: GeneratedTest[];
    root_cause?: string;
    category?: string;
    fixed_code?: string;
    unit_tests?: string;
    provider_used?: string;
    model_used?: string;
}

export interface AnalysisStatus {
    provider_used?: string;
    model_used?: string;
    deep_scan_status: 'completed' | 'failed' | 'skipped';
    deep_scan_reason?: string;
    backend_version?: string;
    analysis_failed?: boolean;
}

export interface AnalysisResult {
    issues: DetectedIssue[];
    status: AnalysisStatus;
    deepScanRequested: boolean;
}

export class CodeGuardianApiClient {
    private sessionId?: string;
    public setSessionId(sessionId: string): void {
        this.sessionId = sessionId;
    }

    public getProjectId(): string {
        const roots = (vscode.workspace.workspaceFolders ?? [])
            .map((folder) => folder.uri.toString())
            .sort();
        if (!roots.length) { return 'default-project'; }
        return `cg-${crypto.createHash('sha1').update(roots.join('\n')).digest('hex').slice(0, 16)}`;
    }

    private getBaseUrl(): string {
        const config = vscode.workspace.getConfiguration('codeguardian');
        return config.get<string>('backendUrl', 'https://copilotguardian-ai.onrender.com').replace(/\/+$/, '');
    }

    private async post<T>(endpoint: string, body: any, timeoutMs: number = 120000, signal?: AbortSignal): Promise<T> {
        if (signal?.aborted) {
            return Promise.reject(new Error('Request was aborted'));
        }

        const urlStr = `${this.getBaseUrl()}${endpoint}`;
        const url = new URL(urlStr);
        const data = JSON.stringify(body);

        return new Promise((resolve, reject) => {
            const transport = url.protocol === 'https:' ? https : http;
            const req = transport.request(
                {
                    hostname: url.hostname,
                    port: url.port,
                    path: url.pathname,
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Content-Length': Buffer.byteLength(data),
                    },
                    timeout: timeoutMs,
                },
                (res) => {
                    let responseBody = '';
                    res.on('data', (chunk) => (responseBody += chunk));
                    res.on('end', () => {
                        if (res.statusCode && res.statusCode >= 200 && res.statusCode < 300) {
                            try {
                                resolve(JSON.parse(responseBody));
                            } catch (e) {
                                reject(e);
                            }
                        } else {
                            reject(new Error(`API request failed with HTTP ${res.statusCode}.`));
                        }
                    });
                }
            );

            if (signal) {
                const abortHandler = () => {
                    req.destroy();
                    reject(new Error('Request aborted by user action or typing'));
                };
                signal.addEventListener('abort', abortHandler, { once: true });
            }

            req.on('error', (err) => reject(err));
            req.on('timeout', () => {
                req.destroy();
                reject(new Error(`Request timed out after ${timeoutMs / 1000}s`));
            });
            req.write(data);
            req.end();
        });
    }

    private async get<T>(endpoint: string, timeoutMs: number = 30000): Promise<T> {
        const urlStr = `${this.getBaseUrl()}${endpoint}`;
        const url = new URL(urlStr);

        return new Promise((resolve, reject) => {
            const transport = url.protocol === 'https:' ? https : http;
            const req = transport.request(
                {
                    hostname: url.hostname,
                    port: url.port,
                    path: `${url.pathname}${url.search}`,
                    method: 'GET',
                    timeout: timeoutMs,
                },
                (res) => {
                    let responseBody = '';
                    res.on('data', (chunk) => (responseBody += chunk));
                    res.on('end', () => {
                        if (res.statusCode && res.statusCode >= 200 && res.statusCode < 300) {
                            try {
                                resolve(JSON.parse(responseBody));
                            } catch (e) {
                                reject(e);
                            }
                        } else {
                            reject(new Error(`API Error [${res.statusCode}]: ${res.statusMessage} - ${responseBody.substring(0, 200)}`));
                        }
                    });
                }
            );

            req.on('error', (err) => reject(err));
            req.on('timeout', () => {
                req.destroy();
                reject(new Error(`Request timed out after ${timeoutMs / 1000}s`));
            });
            req.end();
        });
    }

    public async analyze(
        filePath: string,
        code: string,
        languageId?: string,
        signal?: AbortSignal,
        deepScan: boolean = false
    ): Promise<AnalysisResult> {
        const payload = {
            project_id: this.getProjectId(),
            file_path: filePath,
            code: code,
            language_id: languageId,
            deep_scan: deepScan,
            session_id: this.sessionId,
        };
        let res: {
            issues: DetectedIssue[];
            provider_used?: string;
            model_used?: string;
            deep_scan_status?: AnalysisStatus['deep_scan_status'];
            deep_scan_reason?: string;
            backend_version?: string;
        };
        try {
            res = await this.post('/api/v1/analyze', payload, 120000, signal);
        } catch (error) {
            console.info(
                '[CodeGuardian AI] analysis deep_scan=%s provider=unknown model=unknown status=failed backend_version=unknown',
                deepScan,
            );
            throw error;
        }
        const backendMismatch = Boolean(res.backend_version && res.backend_version !== '1.1.3');
        const status: AnalysisStatus = {
            provider_used: res.provider_used,
            model_used: res.model_used,
            deep_scan_status: backendMismatch && deepScan ? 'failed' : (res.deep_scan_status ?? (deepScan ? 'failed' : 'skipped')),
            deep_scan_reason: backendMismatch && deepScan
                ? `Backend version ${res.backend_version} is outdated; restart the backend and retry.`
                : (res.deep_scan_reason ?? (deepScan && !res.deep_scan_status
                    ? 'Backend did not return a deep-scan status; restart the backend and retry.'
                    : undefined)),
            backend_version: res.backend_version,
        };
        console.info(
            '[CodeGuardian AI] analysis deep_scan=%s provider=%s model=%s status=%s backend_version=%s',
            deepScan,
            status.provider_used ?? 'unknown',
            status.model_used ?? 'unknown',
            status.deep_scan_status,
            status.backend_version ?? 'unknown',
        );
        return { issues: res.issues, status, deepScanRequested: deepScan };
    }

    public async hasRealAIProvider(): Promise<boolean> {
        const health = await this.get<{ active_provider?: string }>('/health', 10000);
        const provider = (health.active_provider ?? '').toLowerCase();
        return ['gemini', 'openai', 'anthropic', 'ollama', 'groq', 'local_finetuned'].includes(provider);
    }

    public async suggestAndValidate(
        issueId: string,
        filePath: string,
        code: string,
        languageId?: string
    ): Promise<FixAndValidateResponse> {
        const payload = {
            project_id: this.getProjectId(),
            issue_id: issueId,
            file_path: filePath,
            code: code,
            mode: 'technical',
            learning_difficulty: 'easy',
            language_id: languageId,
        };
        // Use 120s timeout: Gemini 2.5 Flash (thinking) + sandbox validation can take up to 90s
        return await this.post<FixAndValidateResponse>('/api/v1/fixes/generate-and-validate', payload, 120000);
    }

    public async getInlineCompletion(
        filePath: string,
        prefixCode: string,
        suffixCode: string,
        line: number,
        character: number,
        language: string
    ): Promise<string> {
        const payload = {
            project_id: this.getProjectId(),
            file_path: filePath,
            prefix_code: prefixCode,
            suffix_code: suffixCode,
            line: line,
            character: character,
            language: language,
        };
        try {
            // Fast 2500ms timeout for real-time typing completion
            const res = await this.post<{ completion: string }>('/api/v1/complete', payload, 2500);
            return res.completion || '';
        } catch {
            return '';
        }
    }

    public async applyFix(issueId: string, filePath: string, sourceCode: string, originalCode: string, replacementCode: string, fixedCode?: string): Promise<void> {
        const payload = {
            project_id: this.getProjectId(),
            issue_id: issueId,
            file_path: filePath,
            code: sourceCode,
            original_code: originalCode,
            replacement_code: replacementCode,
            fixed_code: fixedCode || '',
        };
        await this.post('/api/v1/fixes/apply', payload);
    }

    public async recordFeedback(issueId: string, fixId: string | undefined, action: string, comments?: string): Promise<void> {
        const payload = {
            feedback_id: 'fb-' + Math.random().toString(36).substring(2, 9),
            issue_id: issueId,
            fix_id: fixId,
            action: action,
            comments: comments || '',
        };
        await this.post('/api/v1/feedback', payload);
    }

    public async getSessionSummary(sessionId: string): Promise<any> {
        return await this.get(`/api/v1/sessions/${encodeURIComponent(sessionId)}`);
    }

    public async getTeamInsights(projectId?: string): Promise<any> {
        const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
        return await this.get(`/api/v1/insights/team${query}`);
    }
}
