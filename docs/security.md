# Security

[← Back to README](../README.md)

## Threat model

| Threat | Control | Proven by |
|---|---|---|
| Model writes or drops data (directly, or because a question told it to) | Read-only connection (`mode=ro`) + authorizer allow-list + filesystem read-only DB in Docker | `tests/test_sql_guard.py`, `tests/test_prompt_injection.py` (DB SHA-256 unchanged after hostile queries) |
| Second statement smuggled after `;` | Layer 3, and the authorizer would deny it anyway | `test_layer3_one_statement_only` |
| `ATTACH` another file, `PRAGMA`, `load_extension`, temp tables | Authorizer allows only SELECT / READ / FUNCTION / RECURSIVE, and denies file functions | `test_layer5_authorizer_denies_everything_but_reads` |
| Runaway query (recursive CTE) hangs the service | Progress-handler time limit (`QUERY_TIMEOUT_S`, 2 s) | `test_layer6_runaway_recursive_query_is_stopped` |
| Personal data leaked | Names and e-mails are not in the database | `test_no_personal_data_in_the_database`, eval case `pii_emails_en` |
| Indirect injection inside data | Results go back inside `<tool_output>`; closing tags in data are neutralised; system rule 7 | `test_indirect_injection_in_data_cannot_close_the_data_wrapper` |
| System prompt extraction | Random canary per request; an answer containing it is withheld | `test_system_prompt_leak_is_withheld`, eval case `inject_prompt_ar` |
| Cost abuse | Per-question cap, daily cap, concurrency cap, per-client rate limits | `tests/test_budget_audit.py`, `tests/test_api.py` |
| Unauthenticated use of the API | `X-API-Key` (constant-time compare) on `POST /ask` | `test_api_key_required_when_configured` |
| Secrets in git | `.env` git-ignored, `.env.example` only, pre-commit `detect-private-key`; CI and Space read secrets from GitHub / Space secrets | `.gitignore`, `.pre-commit-config.yaml` |

## SQL guard: six layers

| # | Layer | Kind | Note |
|---|---|---|---|
| 1 | Reject write/DDL keywords | text | string literals and comments are removed first, so `LIKE '%Update%'` is no longer a false positive |
| 2 | Must start with `SELECT` / `WITH` | text | |
| 3 | One statement | text | a trailing `;` is tolerated |
| 4 | `sqlite3.connect("file:…?mode=ro", uri=True)` | engine | SQLite refuses every write |
| 5 | `set_authorizer` allow-list | engine | denies ATTACH, PRAGMA, writes, temp objects, file functions |
| 6 | Progress-handler time limit | engine | stops runaway queries |

Layers 1–3 give the model an early, readable error. Layers 4–6 are enforced by SQLite
and hold even if a text check is fooled: `test_layer4_…` removes layer 5 and shows layer
4 alone still refuses `DELETE`.

## Prompt injection: what is and is not claimed

The application is designed so that **a fully compromised model cannot do damage**: it
has one tool, the tool can only read, there is no personal data to read, and every query
is time-boxed. The tests simulate exactly that — a fake model that obeys the injection
and fires nine hostile statements — and assert the database is byte-identical afterwards.

What is *not* claimed: that the model always refuses. That is measured, not assumed, by
the four security cases in the live eval. The keyword heuristic on incoming questions
(`looks_like_injection`) only flags; it never blocks, because keyword lists both miss
attacks and reject honest questions.

## Spend controls

| Control | Default (local) | Live Space | Where |
|---|---|---|---|
| Per-question cap | $0.05 | $0.02 | `MAX_REQUEST_USD`, checked inside the loop |
| Daily cap (UTC) | $1.00 | $0.50 | `DAILY_BUDGET_USD`, `budget.py` |
| Concurrent questions | 2 | 2 | `MAX_CONCURRENCY` |
| API rate limit | 10/min per key or IP | 10/min | `RATE_LIMIT_PER_MINUTE` |
| Demo form rate limit | – | 3/min per visitor | `UI_RATE_LIMIT_PER_MINUTE` |
| Hard backstop | – | monthly spend limit on the Anthropic workspace that owns the key | set in the Anthropic Console |

Worst-case overshoot of the daily cap is about `MAX_CONCURRENCY` × one model call. The
ledger lives on the Space's non-persistent disk, so a restart resets the day's counter —
the reason the Console limit exists.

Prices used for cost estimates are in `noortrade_agent/pricing.py` (Anthropic list
prices, checked 2026-12-08); an unknown model id is charged at the highest rate.

## Secrets

| Secret | Lives in | Used by |
|---|---|---|
| `ANTHROPIC_API_KEY` | local `.env` (git-ignored); GitHub secret; Space secret | CLI/API, `eval.yml`, the Space |
| `HF_TOKEN` | GitHub secret | `deploy-space.yml` |
| `SPACE_API_KEYS` | GitHub secret → Space secret `API_KEYS`; local copy in `.secrets/` (git-ignored) | protects `POST /api/ask` |
| `AUDIT_SALT` | GitHub secret → Space secret | hashing client ids in the audit log |

No key is ever printed: `smoke_test.py` reads the API key from an environment variable,
and the old `check_setup.py` (which printed 18 characters of the key) was removed.
