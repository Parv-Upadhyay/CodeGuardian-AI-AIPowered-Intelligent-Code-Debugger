# CodeGuardian AI

A VS Code extension (TypeScript, `extension/`) with a Python FastAPI backend (`backend/`, `shared/`). It finds bugs, explains them simply, and proposes validated fixes. Improve the existing code. Do not rewrite or restructure it, and do not train a model.

## Priorities
1. Never damage user code.
2. Report failures clearly instead of hiding them.
3. Measure accuracy before and after changing detection, prompts or models.

## Safety rules
- Change user code only after an explicit user action.
- Apply a patch only if the original snippet matches exactly one location and the file is unchanged since analysis. Treat CRLF and LF as equal when matching, and keep the file's line endings and indentation.
- Never fall back to replacing a guessed line range or the whole file.
- Never substitute a different issue when an issue ID is not found.
- Validate all model output against a schema. Treat it as untrusted.
- Never put API keys in URLs, logs, errors or commits. Do not read or print `.env` values.
- Send code to a remote provider only if the user chose that provider.
- Keep `VERIFIED` strict: a test must fail on the original code and pass on the fix.

## Working method
- Do only the requested task.
- For a bug, first add a test that fails, then fix it.
- Tests must not need a real model or network access.
- Ask before adding a dependency or changing the database schema.

## Definition of done
- `npm run compile` passes in `extension/`, and the full `pytest` suite passes. Report anything skipped and why.
- Final reply lists files changed, manual test steps, and anything unverified.
