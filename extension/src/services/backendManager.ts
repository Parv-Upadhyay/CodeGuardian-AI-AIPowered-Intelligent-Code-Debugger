import * as vscode from 'vscode';
import * as cp from 'child_process';
import * as path from 'path';
import * as http from 'http';
import * as https from 'https';
import * as fs from 'fs';

/**
 * BackendManager — automatically launches, monitors, and stops
 * the CodePilotGuardian AI Python backend so users never need to touch a terminal.
 *
 * Lifecycle:
 *   start()  — called on extension activate
 *   stop()   — called on extension deactivate
 */
export class BackendManager implements vscode.Disposable {
    private process: cp.ChildProcess | undefined;
    private outputChannel: vscode.OutputChannel;
    private statusBar: vscode.StatusBarItem;
    private _onBackendReady = new vscode.EventEmitter<boolean>();

    /** Fires with `true` when backend is healthy, `false` when it goes offline. */
    public readonly onBackendReady = this._onBackendReady.event;

    private readonly DEFAULT_PORT = 8000;
    private readonly EXPECTED_BACKEND_VERSION = '1.1.3';
    private readonly MAX_WAIT_MS = 20_000;
    private readonly POLL_INTERVAL_MS = 800;
    private started = false;
    private disposed = false;

    constructor(statusBar: vscode.StatusBarItem) {
        this.statusBar = statusBar;
        this.outputChannel = vscode.window.createOutputChannel('CodePilotGuardian AI Backend');
    }

    // ─── Public API ────────────────────────────────────────────────────────────

    /**
     * Start the backend.
     * - If the backend is already running on port 8000 (e.g. user started manually), reuse it.
     * - Otherwise, spawn a new uvicorn process.
     */
    public async start(): Promise<boolean> {
        const target = this.getBackendTarget();
        if (!target) {
            this.markOffline('codeguardian.backendUrl must be a valid HTTP or HTTPS URL.');
            return false;
        }

        // 1. Check if backend is already reachable (user may have started it themselves)
        const existing = await this.readHealth();
        if (existing.healthy) {
            this.log(`Backend health version=${existing.version ?? 'unknown'} expected=${this.EXPECTED_BACKEND_VERSION}`);
            if (existing.version !== this.EXPECTED_BACKEND_VERSION) {
                this.markOffline(`Backend version ${existing.version ?? 'unknown'} is outdated; stop it and reload VS Code.`);
                return false;
            }
            this.log('ℹ️  Backend already running externally — reusing it.');
            this.markHealthy();
            return true;
        }

        if (!this.isLoopback(target.hostname)) {
            this.markOffline('Configured remote backend is unavailable; start it separately and retry.');
            return false;
        }

        // 2. Find the project root
        const projectRoot = this.findProjectRoot();
        if (!projectRoot) {
            this.markOffline('Could not locate project root (backend/ folder missing).');
            return false;
        }

        // 3. Spawn the backend
        return await this.spawn(projectRoot, target);
    }

    /** Terminate the backend process (called on extension deactivate). */
    public stop(): void {
        if (this.process && !this.process.killed) {
            this.log('🛑 Stopping CodePilotGuardian AI backend...');
            try {
                if (process.platform === 'win32') {
                    cp.execSync(`taskkill /pid ${this.process.pid} /T /F`, { stdio: 'ignore' });
                } else {
                    process.kill(-this.process.pid!, 'SIGTERM');
                }
            } catch (_) {
                this.process.kill();
            }
            this.process = undefined;
            this.started = false;
        }
    }

    public dispose(): void {
        this.stop();
        this.disposed = true;
        this._onBackendReady.dispose();
        this.outputChannel.dispose();
    }

    /** Show the backend output in VS Code's Output panel. */
    public showOutput(): void {
        this.outputChannel.show(true);
    }

    // ─── Internal helpers ──────────────────────────────────────────────────────

    private async spawn(projectRoot: string, target: { hostname: string; port: number }): Promise<boolean> {
        const pythonCmd = this.findPython(projectRoot);
        const args = ['-m', 'uvicorn', 'backend.main:app', '--host', target.hostname, '--port', String(target.port), '--no-access-log'];

        this.log(`🚀 Starting backend: ${pythonCmd} ${args.join(' ')}`);
        this.log(`   Working directory: ${projectRoot}`);
        this.setStatusStarting();

        const env = this.buildEnv(projectRoot);

        try {
            this.process = cp.spawn(pythonCmd, args, {
                cwd: projectRoot,
                env,
                detached: process.platform !== 'win32',
                stdio: ['ignore', 'pipe', 'pipe'],
            });
        } catch (err: any) {
            this.markOffline(`Failed to spawn backend: ${err.message}`);
            return false;
        }

        this.process.stdout?.on('data', (d) => this.log(d.toString().trimEnd()));
        this.process.stderr?.on('data', (d) => this.log(d.toString().trimEnd()));

        this.process.on('exit', (code, signal) => {
            if (this.started) {
                this.log(`⚠️  Backend exited unexpectedly (code=${code}, signal=${signal})`);
                this.markOffline('Backend process exited unexpectedly. Click Show Logs for details.');
                this.started = false;
            }
        });

        // Wait for the HTTP server to become ready
        const ready = await this.waitUntilReady();
        if (ready) {
            this.started = true;
            this.markHealthy();
            return true;
        } else {
            this.markOffline('Backend started but did not respond. Check Output → CodePilotGuardian AI Backend.');
            return false;
        }
    }

    /** Poll /health until it responds 200 or timeout expires. */
    private async waitUntilReady(): Promise<boolean> {
        const deadline = Date.now() + this.MAX_WAIT_MS;
        while (Date.now() < deadline) {
            if (await this.isHealthy()) { return true; }
            await sleep(this.POLL_INTERVAL_MS);
        }
        return false;
    }

    private async isHealthy(): Promise<boolean> {
        const health = await this.readHealth();
        return health.healthy && health.version === this.EXPECTED_BACKEND_VERSION;
    }

    private readHealth(): Promise<{ healthy: boolean; version?: string }> {
        const target = this.getBackendTarget();
        if (!target) { return Promise.resolve({ healthy: false }); }
        return new Promise((resolve) => {
            let body = '';
            const transport = target.protocol === 'https:' ? https : http;
            const req = transport.request(
                { hostname: target.hostname, port: target.port, path: '/health', method: 'GET', timeout: 2000 },
                (res) => {
                    res.setEncoding('utf8');
                    res.on('data', chunk => { body += chunk; });
                    res.on('end', () => {
                        let version: string | undefined;
                        try { version = JSON.parse(body).version; } catch { /* malformed health response */ }
                        resolve({ healthy: res.statusCode === 200, version });
                    });
                }
            );
            req.on('error', () => resolve({ healthy: false }));
            req.on('timeout', () => { req.destroy(); resolve({ healthy: false }); });
            req.end();
        });
    }

    private getBackendTarget(): { hostname: string; port: number; protocol: string } | undefined {
        try {
            const configured = vscode.workspace.getConfiguration('codeguardian')
                .get<string>('backendUrl', 'https://copilotguardian-ai.onrender.com');
            const url = new URL(configured);
            if (!['http:', 'https:'].includes(url.protocol) || !url.hostname) { return undefined; }
            const port = url.port ? Number(url.port) : (url.protocol === 'https:' ? 443 : 80);
            if (!Number.isInteger(port) || port < 1 || port > 65535) { return undefined; }
            return { hostname: url.hostname, port, protocol: url.protocol };
        } catch {
            return undefined;
        }
    }

    private isLoopback(hostname: string): boolean {
        return hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '::1' || hostname === '[::1]';
    }

    // ─── Environment & paths ────────────────────────────────────────────────────

    /**
     * Locate the workspace folder that contains a `backend/` directory.
     */
    private findProjectRoot(): string | undefined {
        const folders = vscode.workspace.workspaceFolders ?? [];
        for (const folder of folders) {
            const candidate = folder.uri.fsPath;
            if (fs.existsSync(path.join(candidate, 'backend'))) {
                return candidate;
            }
        }
        return undefined;
    }

    /**
     * Find a Python interpreter in order of preference:
     *   1. .venv (project virtual environment)
     *   2. venv
     *   3. System python3 / python
     */
    private findPython(projectRoot: string): string {
        const isWin = process.platform === 'win32';
        const candidates = [
            path.join(projectRoot, '.venv', isWin ? 'Scripts' : 'bin', isWin ? 'python.exe' : 'python'),
            path.join(projectRoot, 'venv',  isWin ? 'Scripts' : 'bin', isWin ? 'python.exe' : 'python'),
        ];
        for (const c of candidates) {
            if (fs.existsSync(c)) { return c; }
        }
        return isWin ? 'python' : 'python3';
    }

    /**
     * Build child process environment: inherit parent env, then overlay
     * variables from the project's `.env` file if present.
     */
    private buildEnv(projectRoot: string): NodeJS.ProcessEnv {
        const env: NodeJS.ProcessEnv = { ...process.env };
        const dotenvPath = path.join(projectRoot, '.env');
        if (fs.existsSync(dotenvPath)) {
            const lines = fs.readFileSync(dotenvPath, 'utf-8').split(/\r?\n/);
            for (const line of lines) {
                const trimmed = line.trim();
                if (!trimmed || trimmed.startsWith('#')) { continue; }
                const eqIdx = trimmed.indexOf('=');
                if (eqIdx < 1) { continue; }
                const key = trimmed.slice(0, eqIdx).trim();
                const val = trimmed.slice(eqIdx + 1).trim().replace(/^["']|["']$/g, '');
                env[key] = val;
            }
        }
        return env;
    }

    // ─── Status bar / logging ──────────────────────────────────────────────────

    private setStatusStarting(): void {
        this.statusBar.text = '$(shield) CodePilotGuardian AI $(loading~spin)';
        this.statusBar.tooltip = 'CodePilotGuardian AI: Starting backend…';
        this.statusBar.color = undefined;
    }

    private markHealthy(): void {
        this.statusBar.text = '$(shield) CodePilotGuardian AI $(check)';
        this.statusBar.tooltip = 'CodePilotGuardian AI: Backend is running ✓\nClick to open Debugging Panel';
        this.statusBar.color = undefined;
        this._onBackendReady.fire(true);
    }

    private markOffline(reason: string): void {
        this.statusBar.text = '$(shield) CodePilotGuardian AI $(warning)';
        this.statusBar.tooltip = `CodePilotGuardian AI: Offline — ${reason}`;
        this.statusBar.color = new vscode.ThemeColor('statusBarItem.warningForeground');
        this._onBackendReady.fire(false);

        vscode.window.showWarningMessage(
            `CodePilotGuardian AI: ${reason}`,
            'Show Logs',
            'Retry'
        ).then((choice) => {
            if (choice === 'Show Logs') { this.outputChannel.show(true); }
            else if (choice === 'Retry') { this.start(); }
        });
    }

    private log(msg: string): void {
        if (this.disposed) { return; }
        const ts = new Date().toLocaleTimeString();
        this.outputChannel.appendLine(`[${ts}] ${msg}`);
    }
}

function sleep(ms: number): Promise<void> {
    return new Promise((r) => setTimeout(r, ms));
}
