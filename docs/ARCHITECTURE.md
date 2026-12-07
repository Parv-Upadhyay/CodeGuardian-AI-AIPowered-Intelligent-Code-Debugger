# CodeGuardian AI — System Architecture

## Overview

CodeGuardian AI is a **hybrid code intelligence system** built as a VS Code extension + FastAPI backend. It uses a multi-agent pipeline to detect bugs, reason about root causes, synthesize minimal patches, and validate fixes in an isolated sandbox — all without requiring a GPU.

---

## High-Level Architecture

```
┌──────────────────────────────────────────────────────────┐
│                   VS Code Extension                       │
│                                                          │
│  ┌─────────────┐  ┌──────────────┐  ┌────────────────┐  │
│  │ Diagnostics │  │  CodeLens    │  │  Sidebar Panel │  │
│  │  Provider   │  │  Provider    │  │  (Webview)     │  │
│  └──────┬──────┘  └──────┬───────┘  └───────┬────────┘  │
│         └────────────────┴──────────────────┘            │
│                          │                               │
│                   API Client (HTTP)                       │
└──────────────────────────┬───────────────────────────────┘
                           │ REST (localhost:8000)
┌──────────────────────────┴───────────────────────────────┐
│                   FastAPI Backend                         │
│                                                          │
│  POST /api/v1/analyze                                    │
│  POST /api/v1/fixes/generate-and-validate                │
│  POST /api/v1/feedback                                   │
│  GET  /api/v1/insights/team                              │
│  GET  /api/v1/sessions/{id}                              │
└───────────────────┬──────────────────────────────────────┘
                    │
┌───────────────────┴──────────────────────────────────────┐
│              Multi-Agent Orchestrator                     │
│                                                          │
│  ┌─────────────────┐    ┌─────────────────┐             │
│  │  Static Analyzer │    │ Root Cause Agent │             │
│  │  (AST Parser +  │───▶│  (AI-powered)   │             │
│  │   Heuristics)   │    └────────┬────────┘             │
│  └─────────────────┘             │                       │
│                         ┌────────▼────────┐              │
│                         │   Fix Agent     │              │
│                         │  (AI-powered)   │              │
│                         └────────┬────────┘              │
│                         ┌────────▼────────┐              │
│                         │  Test Agent     │              │
│                         │  (AI-powered)   │              │
│                         └────────┬────────┘              │
│                         ┌────────▼────────┐              │
│                         │ Sandbox Runner  │              │
│                         │  (subprocess +  │              │
│                         │   pytest)       │              │
│                         └─────────────────┘              │
└──────────────────────────────────────────────────────────┘
                    │
┌───────────────────┴──────────────────────────────────────┐
│              AI Provider Layer (Swappable)                │
│                                                          │
│   GeminiAIProvider  │  OpenAIProvider  │  MockProvider   │
│  (Gemini 2.5 Flash) │   (GPT-4o)       │  (Offline)      │
└──────────────────────────────────────────────────────────┘
```

---

## Component Details

### VS Code Extension (`extension/`)
| File | Responsibility |
|---|---|
| `extension.ts` | Activation, debounced real-time analysis, event listeners |
| `services/apiClient.ts` | HTTP client — all backend communication |
| `diagnostics/diagnosticsProvider.ts` | VS Code squiggle/diagnostic markers |
| `providers/codeLensProvider.ts` | Inline action buttons above bug lines |
| `providers/panelViewProvider.ts` | Sidebar webview panel UI |
| `commands/actions.ts` | All registered command handlers |

### Backend (`backend/`)
| Module | Responsibility |
|---|---|
| `main.py` | FastAPI app, CORS, startup/lifespan |
| `api/v1/` | REST endpoint handlers |
| `agents/orchestrator.py` | Coordinates the multi-agent repair loop |
| `agents/root_cause_agent.py` | Generates human-readable root cause explanation |
| `agents/fix_agent.py` | Produces minimal, targeted code patch |
| `agents/test_agent.py` | Synthesizes pytest regression tests |
| `analysis/ast_parser.py` | Deterministic AST-based bug detection |
| `analysis/static_analyzer.py` | Language-specific heuristic checks |
| `validation/sandbox.py` | Creates isolated temp workspace |
| `validation/test_runner.py` | Executes pytest with timeout & security guard |
| `validation/patcher.py` | Applies text patch to shadow file |
| `validation/security.py` | Blocks destructive commands before execution |
| `providers/` | Swappable AI backends (Gemini / OpenAI / Mock) |
| `database/` | SQLAlchemy async SQLite models and CRUD |

---

## Analysis Pipeline

```
Code Input
    │
    ▼
AST Parser (deterministic — no AI call)
    │
    ├── Syntax errors (Python ast.parse)
    ├── Logic errors (visitor pattern)
    ├── Security patterns (eval, exec)
    └── Multi-language heuristics (JS/TS regex patterns)
    │
    ▼
Issues List (with severity, confidence, location)
    │
    ▼ (user triggers fix)
Root Cause Agent  ─── AI generates: cause + beginner explanation
    │
    ▼
Fix Agent  ────────── AI generates: original_code + replacement_code + diff_patch
    │
    ▼
Test Agent  ───────── AI generates: pytest test that proves the bug existed
    │
    ▼
Sandbox Runner
    ├── Write patched file to temp dir
    ├── Write generated test to temp dir
    ├── Run: subprocess pytest (with timeout, security checks)
    └── Return: VERIFIED / PARTIALLY_VERIFIED / FAILED / INCONCLUSIVE
    │
    ▼
Fix shown to developer only if VERIFIED
Developer applies with one click ✅
```

---

## Security Model

1. **No auto-apply**: Fixes are never written to user files without explicit approval
2. **Sandbox isolation**: All test execution happens in a temporary directory, not the user's workspace
3. **Command allowlist**: Only `pytest`, `python -m pytest`, and safe test runners pass the security guard
4. **Path traversal guard**: Sandbox file paths are validated against the temp directory
5. **Timeout enforcement**: 30-second hard timeout on all subprocess execution

---

## AI Provider Configuration

```
CODEGUARDIAN_AI_PROVIDER=mock     # Offline, deterministic (default)
CODEGUARDIAN_AI_PROVIDER=gemini   # Requires GEMINI_API_KEY
CODEGUARDIAN_AI_PROVIDER=openai   # Requires OPENAI_API_KEY
```

Set via VS Code Settings (`Ctrl+,` → search "CodeGuardian") or environment variables.
