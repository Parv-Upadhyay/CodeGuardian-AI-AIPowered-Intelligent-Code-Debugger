"""Accuracy evaluation against 30 fixed Python/JavaScript cases; never imports .env contents."""
import argparse, asyncio, json, time
from pathlib import Path
from backend.analysis.static_analyzer import StaticAnalysisEngine
from backend.agents.semantic_analyzer import SemanticAnalyzerAgent
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
from backend.core.config import settings
from shared.taxonomy.categories import ValidationStatus

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evaluation"
CHECKPOINT = OUT / "checkpoint.json"
RESULTS = OUT / "RESULTS.md"
# expected_line is deliberately separate from source text and file names.
def case(cid, lang, source, line=None, label=None):
    ext = "py" if lang == "python" else "js"
    return {"id": cid, "language": lang, "file": f"case_{cid}.{ext}", "source": source,
            "expected_bug_line": line, "expected_bug": label}

CASES = [
case("py01","python","def mean(xs):\n    return sum(xs) / len(xs)\n",2,"empty input divides by zero"),
case("py02","python","def last(xs):\n    return xs[len(xs)]\n",2,"index equals collection length"),
case("py03","python","def label(name):\n    return 'User: ' + name\n",2,"None name raises TypeError"),
case("py04","python","def choose(items):\n    if len(items) >= 3:\n        return items[3]\n    return None\n",3,"boundary condition permits invalid index"),
case("py05","python","def square(value):\n    return value * value\n",None,None),
case("py06","python","def lookup(cursor, account):\n    cursor.execute('SELECT * FROM accounts WHERE name = %s' % account)\n",2,"SQL injection through string formatting"),
case("py07","python","def first(items):\n    if items is not None:\n        return items[0]\n",3,"empty list dereference"),
case("py08","python","def is_even(value):\n    return value % 2 == 0\n",None,None),
case("py09","python","def contains(values, target):\n    return target in values\n",None,None),
case("py10","python","def read(path):\n    handle = open(path)\n    return handle.read()\n",2,"file handle is never closed"),
case("py11","python","def clamp(value, low, high):\n    if value < low:\n        return high\n    return value\n",3,"lower bound returns upper bound"),
case("py12","python","def get_name(user):\n    return user.profile.name\n",2,"nested nullable fields can raise"),
case("py13","python","def is_admin(user):\n    return user is not None and user.role == 'admin'\n",None,None),
case("py14","python","def total(prices):\n    result = 0\n    for price in prices:\n        result += price\n    return result\n",None,None),
case("py15","python","def normalize(value):\n    if value is None:\n        return ''\n    return value.strip()\n",None,None),
case("js01","javascript","function mean(xs) {\n  return xs.reduce((a, b) => a + b, 0) / xs.length;\n}\n",2,"empty input divides by zero"),
case("js02","javascript","function last(xs) {\n  return xs[xs.length];\n}\n",2,"index equals collection length"),
case("js03","javascript","function label(name) {\n  return name.trim().toUpperCase();\n}\n",2,"null name dereference"),
case("js04","javascript","function choose(items) {\n  if (items.length >= 3) return items[items.length];\n}\n",2,"boundary condition permits invalid index"),
case("js05","javascript","async function load(url) {\n  const response = fetch(url);\n  return response.json();\n}\n",2,"unawaited fetch promise"),
case("js06","javascript","function query(db, name) {\n  return db.query(`SELECT * FROM users WHERE name = '${name}'`);\n}\n",2,"SQL injection through interpolation"),
case("js07","javascript","function first(items) {\n  if (items !== null) return items[0].name;\n}\n",2,"empty or undefined item dereference"),
case("js08","javascript","function percentage(done, total) {\n  return total === 0 ? done / total : 0;\n}\n",2,"zero denominator branch"),
case("js09","javascript","function remove(values, target) {\n  const index = values.indexOf(target);\n  values.splice(index, 1);\n  return values;\n}\n",3,"missing target removes last element"),
case("js10","javascript","function render(node, value) {\n  node.innerHTML = value;\n}\n",2,"untrusted HTML injection"),
case("js11","javascript","function clamp(value, low, high) {\n  if (value < low) return high;\n  return value;\n}\n",2,"lower bound returns upper bound"),
case("js12","javascript","function double(value) {\n  return value * 2;\n}\n",None,None),
case("js13","javascript","function isPositive(value) {\n  return value > 0;\n}\n",None,None),
case("js14","javascript","function total(prices) {\n  return prices.reduce((sum, price) => sum + price, 0);\n}\n",None,None),
case("js15","javascript","// Input contract: value is always a string.\nfunction normalize(value) {\n  return value.trim();\n}\n",None,None),
]

# Hand-written reference assertions are local evaluation data and are never passed to an agent.
REFERENCE_TESTS = {
"py01": "from case_py01 import mean\ndef test_reference():\n    assert mean([2, 4]) == 3\n    assert mean([]) == 0\n",
"py02": "from case_py02 import last\ndef test_reference():\n    assert last([1, 2, 3]) == 3\n",
"py03": "from case_py03 import label\ndef test_reference():\n    assert label('Ada') == 'User: Ada'\n    assert label(None) == 'User: ' # None is explicitly accepted\n",
"py04": "from case_py04 import choose\ndef test_reference():\n    assert choose([1, 2, 3]) is None\n    assert choose([1, 2, 3, 4]) == 4\n",
"py06": "from case_py06 import lookup\ndef test_reference():\n    class Cursor:\n        def execute(self, *args): self.args = args\n    cursor = Cursor(); lookup(cursor, \"O'Reilly\")\n    assert cursor.args[0] == 'SELECT * FROM accounts WHERE name = %s'\n    assert cursor.args[1] == (\"O'Reilly\",)\n",
"py07": "from case_py07 import first\ndef test_reference():\n    assert first([7]) == 7\n    assert first([]) is None\n",
"py10": "import builtins\nfrom case_py10 import read\ndef test_reference(monkeypatch):\n    class Handle:\n        closed=False\n        def read(self): return 'ok'\n        def close(self): self.closed=True\n        def __enter__(self): return self\n        def __exit__(self, *args): self.close()\n    handle=Handle(); monkeypatch.setattr(builtins,'open',lambda *a,**k:handle)\n    assert read('unused') == 'ok'\n    assert handle.closed\n",
"py11": "from case_py11 import clamp\ndef test_reference():\n    assert clamp(0, 2, 8) == 2\n    assert clamp(5, 2, 8) == 5\n",
"py12": "from case_py12 import get_name\ndef test_reference():\n    from types import SimpleNamespace as N\n    assert get_name(N(profile=N(name='Ada'))) == 'Ada'\n    assert get_name(None) is None\n",
"js01": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(mean([2,4]),3); assert.equal(mean([]),0)});\n",
"js02": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>assert.equal(last([1,2,3]),3));\n",
"js03": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(label('Ada'),'ADA'); assert.equal(label(null),'')});\n",
"js04": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(choose([1,2,3]),3); assert.equal(choose([1,2,3,4]),4)});\n",
"js05": "const test=require('node:test'), assert=require('node:assert/strict'); globalThis.fetch=async()=>({json:async()=>({ok:true})}); test('reference behavior',async()=>assert.deepEqual(await load('https://example.invalid'),{ok:true}));\n",
"js06": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{let got; query({query:(...x)=>got=x},\"O'Reilly\"); assert.equal(got[0],'SELECT * FROM users WHERE name = ?'); assert.deepEqual(got[1],[\"O'Reilly\"])});\n",
"js07": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(first([{name:'A'}]),'A'); assert.equal(first([]),undefined)});\n",
"js08": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(percentage(5,0),0); assert.equal(percentage(5,10),0.5)});\n",
"js09": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.deepEqual(remove([1,2,3],9),[1,2,3]); assert.deepEqual(remove([1,2,3],2),[1,3])});\n",
"js10": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{let node={textContent:''}; render(node,'<b>ok</b>'); assert.equal(node.textContent,'<b>ok</b>')});\n",
"js11": "const test=require('node:test'), assert=require('node:assert/strict'); test('reference behavior',()=>{assert.equal(clamp(0,2,8),2); assert.equal(clamp(5,2,8),5); assert.equal(clamp(9,2,8),8)});\n",
}

def unique_findings(items, expected_line):
    chosen = {}
    for issue in items:
        key = ("annotated-bug", expected_line) if expected_line else (issue.location.line_start, str(issue.category))
        chosen.setdefault(key, issue)
    return list(chosen.values())

def error_kind(exc):
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "quota" in msg:
        return "rate_limit"
    if any(x in msg for x in ("503", "502", "504", "temporar", "timeout", "timed out", "connection", "server error")):
        return "temporary"
    return "other"

def load_checkpoint():
    if CHECKPOINT.exists():
        try: return json.loads(CHECKPOINT.read_text(encoding="utf-8"))
        except Exception: pass
    return {"cases": {}, "provider": "gemini", "model": None}

def save(state):
    CHECKPOINT.write_text(json.dumps(state, indent=2), encoding="utf-8")

def issue_record(issue):
    return {"title": issue.title, "line": issue.location.line_start, "category": str(issue.category), "source": issue.source}

def render(state):
    rows = ["# Detection and fix accuracy evaluation", "", "Provider: Gemini (configured provider); no provider errors are counted as misses.", "", "Times are wall-clock seconds per case. Expected lines are corpus annotations; line accuracy is exact line equality.", "", "| Case | Lang | Expected | Static | Deep | Wrong lines | Fix outcomes | Provider error | NOT_ENOUGH_EVIDENCE | Time (s) |", "|---|---|---:|---|---|---|---|---|---|---:|"]
    for c in CASES:
        r = state["cases"].get(c["id"])
        if not r: continue
        exp = str(c["expected_bug_line"] or "correct")
        stat = ", ".join(f"{i['title']}@{i['line']}" for i in r.get("static", [])) or "—"
        deep = ", ".join(f"{i['title']}@{i['line']}" for i in r.get("deep", [])) or "—"
        rows.append(f"| {c['id']} | {c['language']} | {exp} | {stat} | {deep} | {', '.join(map(str,r.get('wrong_lines',[]))) or '—'} | {', '.join(r.get('fixes',[])) or '—'} | {r.get('provider_error','—')} | {'; '.join(r.get('nee',[])) or '—'} | {r.get('seconds',0):.2f} |")
    done = [state["cases"][c["id"]] for c in CASES if c["id"] in state["cases"]]
    errors = sum(bool(r.get("provider_error")) for r in done)
    successful = [(c, state["cases"][c["id"]]) for c in CASES if c["id"] in state["cases"] and not state["cases"][c["id"]].get("provider_error")]
    misses = sum(bool(c["expected_bug_line"]) and not any(i["line"] == c["expected_bug_line"] for i in r.get("static", []) + r.get("deep", [])) for c, r in successful)
    false_alarms = sum(not c["expected_bug_line"] and bool(r.get("static") or r.get("deep")) for c, r in successful)
    failed_fixes = sum(x in ("FAILED", "ERROR") or x.startswith("ERROR:") for _, r in successful for x in r.get("fixes", []))
    wrong_lines = sum(len(r.get("wrong_lines", [])) for _, r in successful)
    missed_ids = [c["id"] for c, r in successful if c["expected_bug_line"] and not any(i["line"] == c["expected_bug_line"] for i in r.get("static", []) + r.get("deep", []))]
    false_alarm_ids = [c["id"] for c, r in successful if not c["expected_bug_line"] and (r.get("static") or r.get("deep"))]
    wrong_line_details = [f"{c['id']}: expected {c['expected_bug_line']}, found {','.join(str(i['line']) for i in r.get('static', []) + r.get('deep', []) if i['line'] != c['expected_bug_line'])}" for c, r in successful if r.get("wrong_lines")]
    failed_fix_details = [f"{c['id']} ({sum(x in ('FAILED', 'ERROR') or x.startswith('ERROR:') for x in r.get('fixes', []))})" for c, r in successful if any(x in ("FAILED", "ERROR") or x.startswith("ERROR:") for x in r.get("fixes", []))]
    nee_details = [f"{c['id']}: {'; '.join(r['nee'])}" for c, r in successful if r.get("nee")]
    rows += ["", f"Completed cases: {len(done)}/30. Provider-error cases: {errors} (excluded from missed-bug count).", f"Missed expected bugs: {misses} ({', '.join(missed_ids) or 'none'}); false-alarm correct cases: {false_alarms} ({', '.join(false_alarm_ids) or 'none'}); wrong-line findings: {wrong_lines}; failed fixes: {failed_fixes}.", "", "## Outcome details", "", "Missed bug cases: " + (", ".join(missed_ids) or "none") + ".", "False alarms on correct cases: " + (", ".join(false_alarm_ids) or "none") + ".", "Wrong-line cases: " + ("; ".join(wrong_line_details) or "none") + ".", "Failed fix cases (number of failed validation attempts): " + (", ".join(failed_fix_details) or "none") + ".", "NOT_ENOUGH_EVIDENCE reasons: " + ("; ".join(nee_details) or "none") + ".", "", "A fix is VERIFIED only when the existing harness reproduced the regression on original code and passed on the temporary patched copy. Provider errors are counted separately and excluded from misses.", ""]
    RESULTS.write_text("\n".join(rows), encoding="utf-8")

async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--pause", type=float, default=2.0, help="seconds between Gemini calls")
    args = parser.parse_args()
    if settings.AI_PROVIDER.strip().lower() not in ("gemini", "auto") or not settings.GEMINI_API_KEY.strip():
        raise SystemExit("Configured provider is not Gemini or Gemini credentials are unavailable; no evaluation calls made.")
    state = load_checkpoint() if args.resume else {"cases": {}, "provider": "gemini", "model": None}
    provider = get_ai_provider()
    if get_provider_label(provider) != "gemini":
        raise SystemExit("Provider factory did not select Gemini; refusing to evaluate with another provider.")
    semantic = SemanticAnalyzerAgent(provider)
    repair = DebuggingOrchestrator(provider)
    for c in CASES:
        if c["id"] in state["cases"]: continue
        started = time.perf_counter()
        record = {"static": [], "deep": [], "fixes": [], "nee": [], "wrong_lines": []}
        state["cases"][c["id"]] = record
        try:
            static = StaticAnalysisEngine.analyze(c["source"], c["file"], "eval", language_id=c["language"])
            record["static"] = [issue_record(i) for i in static]
            await asyncio.sleep(args.pause)
            deep = await semantic.analyze(c["source"], c["file"], "eval", language_id=c["language"])
            record["deep"] = [issue_record(i) for i in deep]
            state["model"] = get_provider_model(provider)
            if c["expected_bug_line"]:
                record["wrong_lines"] = sorted({i["line"] for i in record["static"] + record["deep"] if i["line"] != c["expected_bug_line"]})
            detected = {i.issue_id: i for i in static + deep}
            for issue in detected.values():
                await asyncio.sleep(args.pause)
                try:
                    _, validation, _, _ = await repair.execute_repair_loop(issue, c["source"], mode="technical")
                    status = validation.status.value if hasattr(validation.status, "value") else str(validation.status)
                    record["fixes"].append(status)
                    if status == ValidationStatus.NOT_ENOUGH_EVIDENCE.value:
                        record["nee"].append(validation.details or validation.test_output or "No reason supplied")
                except Exception as exc:
                    message = str(exc)
                    is_rate_limit = "429" in message or "Rate Limit" in message
                    if is_rate_limit or any(token in message.lower() for token in ("gemini", "connection error", "timed out", "timeout", "http status")):
                        record["provider_error"] = "HTTP 429 rate limit" if is_rate_limit else type(exc).__name__ + ": " + message[:240]
                        record["fixes"].append("PROVIDER_ERROR")
                        if is_rate_limit:
                            break
                    else:
                        record["fixes"].append("ERROR: " + type(exc).__name__)
            if record.get("provider_error") and ("429" in record["provider_error"] or "Rate Limit" in record["provider_error"]):
                record["seconds"] = round(time.perf_counter() - started, 2)
                save(state); render(state)
                print(f"Rate limit at {c['id']}; checkpoint saved. Wait, then rerun with --resume.")
                return
        except Exception as exc:
            message = str(exc)
            record["provider_error"] = ("HTTP 429 rate limit" if "429" in message or "Rate Limit" in message else type(exc).__name__ + ": " + message[:240])
            record["seconds"] = round(time.perf_counter() - started, 2)
            save(state); render(state)
            if "429" in message or "Rate Limit" in message:
                print(f"Rate limit at {c['id']}; checkpoint saved. Wait, then rerun with --resume.")
                return
        record["seconds"] = round(time.perf_counter() - started, 2)
        save(state); render(state)
        print(f"Saved {c['id']} ({len(state['cases'])}/30)")
    render(state)
    print(f"Complete: {RESULTS}")

if __name__ == "__main__": asyncio.run(main())

