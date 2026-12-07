# CodePilotGuardian AI

CodePilotGuardian AI analyzes supported source files, explains findings, and proposes fixes for review in VS Code. Fix validation runs generated tests; passing tests are evidence, not a guarantee, and generated tests can miss bugs. Always review the diff and run your own checks.

## Setup

Install the extension, then configure a compatible CodePilotGuardian AI backend with the `codeguardian.backendUrl` VS Code setting. The extension checks the backend version and reports a mismatch. For local development, clone this repository, install the backend dependencies from the repository root, and start it:

```sh
python -m venv .venv
# Windows: .venv\Scripts\python.exe -m pip install -e .
# macOS/Linux: .venv/bin/python -m pip install -e .
# Start from the repository root:
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

On Windows, use `.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`. Set `codeguardian.backendUrl` to `http://127.0.0.1:8000` for this local backend. The compatible backend API version for this release is `1.1.3`. The Marketplace package contains the VS Code extension, not a Python runtime or backend installation; install/run the backend separately or configure a compatible backend service.

## Providers and data sent

Static analysis runs through the configured backend. With the mock provider, no provider request is made. If you choose Gemini, the backend sends the code context needed for the requested analysis or fix, issue details, and (during fix validation) the proposed change and generated tests to Google's Gemini API. Google processes that request under your Gemini/API account terms. Do not send code you are not authorized to share. Configure `CODEGUARDIAN_AI_PROVIDER=gemini` and `GEMINI_API_KEY` in the backend environment; never put keys in extension settings or source control. Other backend providers depend on that backend build and configuration.

## Language support

The extension registers analysis for Python, JavaScript, TypeScript, JSX, TSX, Java, C, C++, Go, Rust, and C#. The quality and rule coverage differ by language. This is not a replacement for language servers, type checkers, compilers, framework analysis, or a full security audit. Other languages are unsupported for extension analysis and generated-test validation may have additional runtime/compiler requirements.

## Findings and fixes

Static and deep-scan results show their status, issue count, provider, and model when available. Findings can be false alarms; review the reported location and context. A fix labelled “Passed generated tests - review before applying” passed the generated test suite in the available runner only. Unconfirmed and failed results remain explicitly labelled with a reason. Fix suggestions preview at the matching lines in the original file: press Tab to accept or Esc to reject. Cancellation leaves the source unchanged. Save after accepting to run the normal scan. Verify the result with your project’s own tests.

The repository contains sample code under `examples/`. Use the VS Code command palette to analyze a file, request an in-place fix preview, accept it with Tab, reject it with Esc, or generate regression tests. Fix All previews one change at a time; Tab accepts the current preview and Esc stops the sequence.

## Evaluation

No aggregate accuracy claim is made here. Evaluation results are recorded in the repository’s saved evaluation reports, with each report’s test-set size and limitations.

## Privacy

Analysis and persistence behavior depends on the backend/provider you configure. The local backend stores session and feedback data in SQLite. Choosing a cloud provider sends the request context described above to that provider. Review your backend configuration and provider terms before use.

## License

MIT; see [LICENSE](LICENSE).
