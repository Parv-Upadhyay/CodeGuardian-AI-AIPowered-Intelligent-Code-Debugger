import * as vscode from 'vscode';
import * as http from 'http';

/**
 * Checks if the CodePilotGuardian AI backend is reachable.
 * Returns true if healthy, false otherwise.
 */
export async function checkBackendHealth(backendUrl: string): Promise<boolean> {
    return new Promise((resolve) => {
        const url = new URL(`${backendUrl}/health`);
        const req = http.request(
            {
                hostname: url.hostname,
                port: url.port || 8000,
                path: url.pathname,
                method: 'GET',
                timeout: 3000,
            },
            (res) => {
                resolve(res.statusCode === 200);
            }
        );
        req.on('error', () => resolve(false));
        req.on('timeout', () => {
            req.destroy();
            resolve(false);
        });
        req.end();
    });
}

/**
 * Shows the first-run onboarding webview with setup instructions.
 */
export function showOnboardingPanel(context: vscode.ExtensionContext) {
    const panel = vscode.window.createWebviewPanel(
        'codeguardianOnboarding',
        'CodePilotGuardian AI — Setup',
        vscode.ViewColumn.One,
        { enableScripts: true }
    );

    panel.webview.html = getOnboardingHtml();

    panel.webview.onDidReceiveMessage((msg) => {
        if (msg.type === 'openSettings') {
            vscode.commands.executeCommand('workbench.action.openSettings', 'codeguardian');
        }
        if (msg.type === 'openDocs') {
            vscode.env.openExternal(
                vscode.Uri.parse('https://github.com/codeguardian-ai/codeguardian-vscode#getting-started')
            );
        }
        if (msg.type === 'dismiss') {
            panel.dispose();
            context.globalState.update('codeguardian.onboardingShown', true);
        }
    });
}

function getOnboardingHtml(): string {
    return `<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CodePilotGuardian AI Setup</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #0d1117;
            color: #e6edf3;
            padding: 40px;
            max-width: 740px;
            margin: 0 auto;
            line-height: 1.6;
        }
        .hero {
            text-align: center;
            padding: 32px 0 40px;
        }
        .hero-icon {
            font-size: 64px;
            margin-bottom: 16px;
        }
        h1 {
            font-size: 28px;
            font-weight: 700;
            background: linear-gradient(135deg, #58a6ff, #79c0ff);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 8px;
        }
        .subtitle {
            color: #8b949e;
            font-size: 16px;
        }
        .steps {
            display: flex;
            flex-direction: column;
            gap: 16px;
            margin: 32px 0;
        }
        .step {
            background: #161b22;
            border: 1px solid #30363d;
            border-radius: 10px;
            padding: 20px 24px;
            display: flex;
            gap: 16px;
            align-items: flex-start;
        }
        .step-num {
            background: linear-gradient(135deg, #1f6feb, #388bfd);
            color: #fff;
            font-weight: 700;
            border-radius: 50%;
            width: 32px;
            height: 32px;
            display: flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
            font-size: 14px;
        }
        .step-content h3 {
            font-size: 15px;
            font-weight: 600;
            margin-bottom: 6px;
            color: #f0f6fc;
        }
        .step-content p {
            font-size: 13px;
            color: #8b949e;
            margin-bottom: 8px;
        }
        code {
            background: #0d1117;
            border: 1px solid #30363d;
            border-radius: 4px;
            padding: 2px 6px;
            font-family: 'Cascadia Code', 'Fira Code', 'Consolas', monospace;
            font-size: 12px;
            color: #79c0ff;
        }
        pre {
            background: #0d1117;
            border: 1px solid #30363d;
            border-radius: 6px;
            padding: 12px 16px;
            overflow-x: auto;
            font-family: 'Cascadia Code', 'Fira Code', 'Consolas', monospace;
            font-size: 12px;
            color: #e6edf3;
            margin-top: 8px;
        }
        .badge {
            display: inline-block;
            background: #1f6feb22;
            color: #58a6ff;
            border: 1px solid #1f6feb44;
            border-radius: 12px;
            padding: 2px 10px;
            font-size: 11px;
            font-weight: 600;
            margin-bottom: 6px;
        }
        .actions {
            display: flex;
            gap: 12px;
            justify-content: center;
            margin-top: 32px;
            flex-wrap: wrap;
        }
        button {
            padding: 10px 24px;
            border-radius: 6px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            border: none;
            transition: opacity 0.15s;
        }
        button:hover { opacity: 0.85; }
        .btn-primary {
            background: linear-gradient(135deg, #1f6feb, #388bfd);
            color: #fff;
        }
        .btn-secondary {
            background: #21262d;
            color: #c9d1d9;
            border: 1px solid #30363d;
        }
        .btn-dismiss {
            background: transparent;
            color: #8b949e;
            border: 1px solid #30363d;
        }
        .tip {
            background: #1f6feb11;
            border: 1px solid #1f6feb33;
            border-radius: 8px;
            padding: 14px 18px;
            margin-top: 8px;
            font-size: 13px;
            color: #79c0ff;
        }
    </style>
</head>
<body>
    <div class="hero">
        <div class="hero-icon">🛡️</div>
        <h1>Welcome to CodePilotGuardian AI</h1>
        <p class="subtitle">AI-powered bug detection & automated fix validation for VS Code</p>
    </div>

    <div class="steps">
        <div class="step">
            <div class="step-num">1</div>
            <div class="step-content">
                <div class="badge">Required</div>
                <h3>Start the CodePilotGuardian AI Backend</h3>
                <p>From the CodePilotGuardian AI repository root, activate your virtual environment and run:</p>
                <pre>python -m pip install -e .
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000</pre>
                <p>The backend uses offline analysis by default; keep this terminal open while using the extension.</p>
            </div>
        </div>

        <div class="step">
            <div class="step-num">2</div>
            <div class="step-content">
                <div class="badge">Optional — Free</div>
                <h3>Add a Gemini API Key for Live AI</h3>
                <p>By default, CodePilotGuardian AI uses an offline analysis engine. To enable full AI-powered root cause explanations and fix synthesis:</p>
                <pre>CODEGUARDIAN_AI_PROVIDER=gemini
GEMINI_API_KEY=your-key-here</pre>
                <p>Get a free Gemini API key at <code>aistudio.google.com</code></p>
                <div class="tip">💡 No API key? The offline mock provider still detects real bugs using AST analysis — it just won't generate AI explanations.</div>
            </div>
        </div>

        <div class="step">
            <div class="step-num">3</div>
            <div class="step-content">
                <div class="badge">You're set!</div>
                <h3>Open a Python, JavaScript, or TypeScript File</h3>
                <p>CodePilotGuardian AI automatically detects bugs as you type. Look for:</p>
                <p>🔴 Red/yellow squiggles &nbsp;·&nbsp; 🛡️ Sidebar panel &nbsp;·&nbsp; Inline CodeLens action buttons</p>
            </div>
        </div>
    </div>

    <div class="actions">
        <button class="btn-primary" onclick="postMsg('openDocs')">📖 View Full Documentation</button>
        <button class="btn-secondary" onclick="postMsg('openSettings')">⚙️ Open Settings</button>
        <button class="btn-dismiss" onclick="postMsg('dismiss')">Dismiss</button>
    </div>

    <script>
        const vscode = acquireVsCodeApi();
        function postMsg(type) { vscode.postMessage({ type }); }
    </script>
</body>
</html>`;
}
