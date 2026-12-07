# CodePilotGuardian AI 🛡️

<p align="center">
  <img src="extension/icon.png" width="128" alt="CodePilotGuardian AI Logo"/>
</p>

<p align="center">
  <strong>AI-powered bug detection, root cause analysis & automated fix validation for VS Code</strong><br>
  Real-time · Multi-language · Closed-loop · Zero GPU required
</p>

<p align="center">
  <a href="https://marketplace.visualstudio.com/items?itemName=Parv-Upadhyay.codepilot-guardian-ai">
    <img src="https://img.shields.io/visual-studio-marketplace/v/Parv-Upadhyay.codepilot-guardian-ai?color=007ACC&label=VS%20Code%20Marketplace" alt="Marketplace Version"/>
  </a>
  <a href="https://github.com/codeguardian-ai/codeguardian-vscode/actions">
    <img src="https://github.com/codeguardian-ai/codeguardian-vscode/actions/workflows/ci.yml/badge.svg" alt="CI"/>
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License"/>
  </a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+"/>
  <img src="https://img.shields.io/badge/languages-Python%20·%20JS%20·%20TS%20·%20Java%20·%20C%2B%2B%20·%20Go-orange" alt="Languages"/>
</p>

---

## What is CodePilotGuardian AI?

CodePilotGuardian AI is a VS Code extension that watches your code as you write, detects bugs before they reach production, explains *why* they happen, generates a minimal fix, validates it in a sandboxed environment, and helps you preview and validate a fix in your own source file — all without leaving your editor.

CodePilotGuardian AI shows the validation status for every proposed patch. Fix suggestions appear in the original source file. Press Tab to accept or Esc to reject; Fix All previews one change at a time and stops when you press Esc.

---

## ✨ Features

| | Feature | Description |
|---|---|---|
| 🔍 | **Real-time detection** | Analyzes code as you type with 600ms debounce |
| 🧠 | **Root cause analysis** | Explains *why* each bug exists, not just where |
| 🔧 | **Fix synthesis** | AI generates a minimal, targeted code patch |
| ✅ | **Sandbox validation** | Generated-test results are shown for review before accepting |
| 👁️ | **In-place preview** | See the proposed change at the issue lines in your source file |
| ⚡ | **Tab to accept** | Press Tab to apply the preview, or Esc to leave the file unchanged |
| 🧪 | **Test generation** | Generates language-aware regression tests where supported |
| | **Learning and Technical modes** | Guided explanations or a faster technical workflow |
| | **Session summaries** | Review findings and fixes from the current session |
| 📊 | **Team insights** | Bug pattern trends and fix acceptance rates |
| 👍 | **Feedback loop** | Adapts suggestions based on your thumbs up/down |
| 🔒 | **Secure sandbox** | Destructive commands blocked before any execution |

### Supported Languages
- **Python** — AST analysis and syntax diagnostics
- **JavaScript / JSX** — syntax, security, and code quality rules
- **TypeScript / TSX** — syntax, security, and code quality rules
- **Java, C, C++, and Go** — syntax and cross-language static rules
Coverage note: CodePilotGuardian AI reports parser syntax errors and selected static, security, and logic patterns. It does not replace each language’s compiler, type checker, or framework diagnostics. Install the relevant VS Code language tooling for those checks. If an optional runtime is unavailable, validation status is shown and a manual apply requires confirmation.

---

## 🚀 Getting Started

### Step 1 — Install the Extension

Search **"CodePilotGuardian AI"** in the VS Code Extensions panel, or install via command line:

```bash
code --install-extension Parv-Upadhyay.codepilot-guardian-ai
```

### Step 2 — Start the Backend

The extension requires the CodePilotGuardian AI Python backend running locally.

**Option A — Clone and run directly:**
```bash
git clone https://github.com/codeguardian-ai/codeguardian-vscode.git
cd codeguardian-vscode

python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\python.exe -m pip install -e .
# macOS/Linux:
# .venv/bin/python -m pip install -e .

# Windows PowerShell:
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
# macOS/Linux:
# .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### Step 3 — (Optional) Add a Gemini API Key

For full AI-powered explanations and fix synthesis, add a [free Gemini API key](https://aistudio.google.com/app/apikey):

```bash
cp .env.example .env
# Edit .env:
CODEGUARDIAN_AI_PROVIDER=gemini
GEMINI_API_KEY=your-key-here
```

> **No API key?** CodePilotGuardian AI works offline with its built-in AST analysis engine. You'll get real bug detection, just without AI-generated explanations.

---

## ⚙️ Configuration

Open VS Code Settings (`Ctrl+,`) and search `codeguardian`:

| Setting | Default | Description |
|---|---|---|
| `codeguardian.backendUrl` | `http://127.0.0.1:8000` | Backend server address |
| `codeguardian.autoAnalyzeOnSave` | `true` | Analyze on every file save |
| `codeguardian.enableCodeLens` | `true` | Show inline action buttons |
| `codeguardian.maxRepairIterations` | `3` | Max autonomous fix attempts |

---

## 🎮 Commands

Press `Ctrl+Shift+P` and type `CodePilotGuardian AI`:

| Command | Description |
|---|---|
| `CodePilotGuardian AI: Analyze Current File` | Manually trigger full analysis |
| `CodePilotGuardian AI: Suggest & Validate Fix` | Generate and sandbox-test a fix |
| `CodePilotGuardian AI: Preview Fix` | Preview a proposed fix in the original file |
| `CodePilotGuardian AI: Apply Fix` | Show a fix preview; press Tab to accept |
| `CodePilotGuardian AI: Generate Regression Tests` | Open auto-generated tests |
| `CodePilotGuardian AI: Open Debugging Panel` | Focus the Inspector sidebar |

---

## 🏗️ Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full system design, including the multi-agent pipeline, sandbox security model, and AI provider layer.

```
VS Code Extension ──HTTP──▶ FastAPI Backend ──▶ Multi-Agent Orchestrator
                                                 ├── AST Parser (deterministic)
                                                 ├── Root Cause Agent (AI)
                                                 ├── Fix Agent (AI)
                                                 ├── Test Agent (AI)
                                                 └── Sandbox Runner (subprocess + pytest)
```

---

## 🔒 Privacy & Security

- All analysis runs **on your own machine** — nothing is sent externally without your API key
- Fix validation runs in a **sandboxed temp directory**, not your project
- **No telemetry, no tracking** — all data stays in a local SQLite database

---

## 🤝 Contributing

We welcome contributions! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

---

## 📄 License

MIT — see [LICENSE](extension/LICENSE) for details.
