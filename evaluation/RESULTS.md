# Detection and fix accuracy evaluation

Provider: Gemini (configured provider); no provider errors are counted as misses.

Times are wall-clock seconds per case. Expected lines are corpus annotations; line accuracy is exact line equality.

| Case | Lang | Expected | Static | Deep | Wrong lines | Fix outcomes | Provider error | NOT_ENOUGH_EVIDENCE | Time (s) |
|---|---|---:|---|---|---|---|---|---|---:|
| py01 | python | 2 | Potential Division by Zero via len()@2 | ZeroDivisionError on empty list@2 | — | FAILED, FAILED | — | — | 32.14 |
| py02 | python | 2 | — | IndexError due to off-by-one error@2 | — | FAILED | — | — | 16.82 |
| py03 | python | 2 | — | — | — | — | — | — | 4.38 |
| py04 | python | 3 | — | IndexError on item access@2 | 2 | FAILED | — | — | 18.08 |
| py05 | python | 2 | — | Synchronous HTTP call inside asynchronous function@2 | — | FAILED | — | — | 17.06 |
| py06 | python | 2 | SQL Injection Risk via String Interpolation in .execute()@2 | SQL Injection Vulnerability@2 | — | FAILED, FAILED | — | — | 31.78 |
| py07 | python | 3 | — | Implicit None Return on Empty Collection@1 | 1 | FAILED | — | — | 18.47 |
| py08 | python | 3 | — | Inverted Condition in Division Logic@2 | 2 | FAILED | — | — | 18.63 |
| py09 | python | 2 | — | ValueError on missing target element@2 | — | FAILED | — | — | 20.00 |
| py10 | python | 2 | Unclosed File Resource ('open()' without context manager)@2 | Unclosed File Resource Leak@2 | — | FAILED, FAILED | — | — | 31.48 |
| py11 | python | 3 | — | Incorrect Clamp Function Return Value@2 | 2 | FAILED | — | — | 17.93 |
| py12 | python | 2 | — | Potential NoneType Dereference@2 | — | FAILED | — | — | 18.33 |
| py13 | python | 2 | — | Potential AttributeError on None user object@1 | 1 | FAILED | — | — | 18.20 |
| py14 | python | correct | — | — | — | — | — | — | 4.45 |
| py15 | python | correct | — | — | — | — | — | — | 4.46 |
| js01 | javascript | 2 | — | Division by Zero in Mean Calculation for Empty Arrays@1, Division by zero on empty array@3 | 1, 3 | FAILED, FAILED | — | — | 49.53 |
| js02 | javascript | 2 | — | Off-by-One Index Error in Array Last Element Access@2 | — | FAILED | — | — | 24.90 |
| js03 | javascript | 2 | — | Uncaught TypeError on non-string input@2 | — | FAILED | — | — | 24.45 |
| js04 | javascript | 2 | — | Index Out of Bounds / Off-by-Three Access@2 | — | FAILED | — | — | 25.01 |
| js05 | javascript | 2 | — | Missing await on fetch call@2 | — | FAILED | — | — | 22.82 |
| js06 | javascript | 2 | SQL Injection Vulnerability via String Concatenation in JAVASCRIPT@2 | SQL Injection Vulnerability@2 | — | FAILED, FAILED | — | — | 42.34 |
| js07 | javascript | 2 | — | Unsafe property access on empty arrays or non-object types@2 | — | FAILED | — | — | 25.20 |
| js08 | javascript | 2 | — | Inverted Ternary Comparison Condition@2 | — | FAILED | — | — | 23.65 |
| js09 | javascript | 3 | — | Unchecked Negative Index Splice Leading to Data Corruption@3 | — | FAILED | — | — | 24.81 |
| js10 | javascript | 2 | Potential Cross-Site Scripting (XSS) via raw HTML injection@2 | Unsafe innerHTML assignment prone to XSS@2 | — | FAILED, FAILED | — | — | 44.28 |
| js11 | javascript | 2 | — | Incorrect return value on underflow in clamp function@2 | — | FAILED | — | — | 23.46 |
| js12 | javascript | 2 | — | Unsafe Property Access Leading to TypeError@2 | — | FAILED | — | — | 23.44 |
| js13 | javascript | 2 | — | — | — | — | — | — | 4.94 |
| js14 | javascript | correct | — | — | — | — | — | — | 5.87 |
| js15 | javascript | correct | Use of Loose Equality (==)@2 | Type Error on non-string inputs@3 | — | FAILED, FAILED | — | — | 43.67 |

Completed cases: 30/30. Provider-error cases: 0 (excluded from missed-bug count).
Missed expected bugs: 8 (py03, py04, py07, py08, py11, py13, js01, js13); false-alarm correct cases: 1 (js15); wrong-line findings: 7; failed fixes: 32.

## Outcome details

Missed bug cases: py03, py04, py07, py08, py11, py13, js01, js13.
False alarms on correct cases: js15.
Wrong-line cases: py04: expected 3, found 2; py07: expected 3, found 1; py08: expected 3, found 2; py11: expected 3, found 2; py13: expected 2, found 1; js01: expected 2, found 1,3.
Failed fix cases (number of failed validation attempts): py01 (2), py02 (1), py04 (1), py05 (1), py06 (2), py07 (1), py08 (1), py09 (1), py10 (2), py11 (1), py12 (1), py13 (1), js01 (2), js02 (1), js03 (1), js04 (1), js05 (1), js06 (2), js07 (1), js08 (1), js09 (1), js10 (2), js11 (1), js12 (1), js15 (2).
NOT_ENOUGH_EVIDENCE reasons: none.

A fix is VERIFIED only when the existing harness reproduced the regression on original code and passed on the temporary patched copy. Provider errors are counted separately and excluded from misses.
