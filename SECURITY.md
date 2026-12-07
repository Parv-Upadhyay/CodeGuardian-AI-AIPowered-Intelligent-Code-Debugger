# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| 1.x | ✅ Active support |

## Reporting a Vulnerability

**Please do NOT file a public GitHub issue for security vulnerabilities.**

Report security issues privately by emailing: **security@codeguardian.ai**

Include:
- Description of the vulnerability
- Steps to reproduce
- Potential impact
- (Optional) Suggested fix

We will acknowledge receipt within 48 hours and aim to release a patch within 14 days.

## Security Design

CodeGuardian AI is designed with security as a first principle:

- **All code execution runs in an isolated temporary sandbox**, never in your project directory
- **No code is sent to third parties** unless you configure a cloud AI provider (Gemini/OpenAI)
- **A strict command allowlist** blocks destructive shell commands (`rm`, `del`, `format`, etc.) before execution
- **Path traversal protection** ensures sandbox processes cannot write outside their temp directory
- **No telemetry** — CodeGuardian does not collect usage data
