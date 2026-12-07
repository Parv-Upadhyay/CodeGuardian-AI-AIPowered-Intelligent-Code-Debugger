# Contributing to CodeGuardian AI

Thank you for your interest in contributing! We welcome contributions of all kinds — bug reports, feature requests, documentation improvements, and code changes.

---

## Getting Started

### Prerequisites
- Python 3.11+
- Node.js 18+
- VS Code 1.80+

### Setup

```bash
# 1. Clone the repo
git clone https://github.com/codeguardian-ai/codeguardian-vscode.git
cd codeguardian-vscode

# 2. Set up Python backend
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt

# 3. Copy environment config
cp .env.example .env
# Edit .env and add your GEMINI_API_KEY (optional — mock provider works offline)

# 4. Run tests
pytest tests/ -v

# 5. Set up extension
cd extension
npm install
npm run build
```

### Running Locally
```bash
# Start backend
python -m uvicorn backend.main:app --reload --port 8000

# Launch extension (in VS Code, press F5)
```

---

## Pull Request Guidelines

1. **Fork** the repo and create your branch from `main`
2. **Add tests** — all new features and bug fixes must include tests
3. **Run the full test suite** before submitting: `pytest tests/ -v`
4. **Follow the code style** — Python: PEP 8, TypeScript: ESLint
5. **Keep PRs focused** — one feature or fix per PR
6. **Write clear commit messages** — use conventional commits format:
   - `feat: add new detection rule for X`
   - `fix: correct false positive in Y`
   - `docs: update architecture diagram`

---

## Reporting Bugs

Please use [GitHub Issues](https://github.com/codeguardian-ai/codeguardian-vscode/issues) and include:
- OS and Python/Node version
- Extension version
- Steps to reproduce
- Expected vs actual behavior
- Relevant logs (from VS Code Output → CodeGuardian)

---

## Code of Conduct

This project follows the [Contributor Covenant](https://www.contributor-covenant.org/version/2/1/code_of_conduct/) Code of Conduct. Please be respectful and inclusive in all interactions.
