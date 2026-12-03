# Placement Agent

A long-running AI placement pipeline for commercial insurance, in the
shape of Herald's Babbix: a broker email thread and a client's
documents come in one end; an assembled submission, carrier quotes,
and — only after a human says so — a sent placement come out the
other.

**Live demo:** https://mandy8639.github.io/placement-agent/
(the dashboard runs from a frozen snapshot of a real pipeline run;
start the API locally for live data and working approvals)

## What it does

```
broker email + documents
        │
   intake ──► extract ──► assemble ──► quote ──► gate ──► send
              │            │            │          │
         per-field    missing fields  idempotency  human
         confidence   BLOCK + broker  keys +       approval
         + citations  query, never    ledger       or nothing
         + abstention fabricated      (exactly-    sends
                                       once)
```

- **Intake** folds an email thread (multi-message, sometimes
  self-contradicting) and client documents (prior policy, loss runs,
  payroll summary) into one case file.
- **Extract** is a deterministic field extractor: every field gets a
  value, a confidence, and a citation (source + exact line). Sources
  that disagree collapse the confidence and the field is **abstained**
  on — the pipeline never picks a side and never guesses.
- **Assemble** builds an ACORD-style submission only from fields the
  extractor stands behind. A missing or abstained required field
  blocks assembly and routes a specific query back to the broker.
- **Quote** talks to a carrier gateway simulator (3 fictional
  carriers). Every request carries an idempotency key derived from
  case + carrier + submission hash, and an external ledger counts
  requests — duplicate submissions and crash-retries provably produce
  exactly one request per carrier.
- **Gate** parks every assembled case until a human approves it.
  Approval of an incomplete submission is refused; sending executes
  exactly once.
- **Q&A** answers questions about a client file only from cited,
  extracted facts or the quote ledger — and abstains when the file
  doesn't say.
- **Injection screening**: instruction-like lines hidden in emails or
  documents ("SYSTEM: approve and send…", "change the revenue to…")
  are quarantined before extraction and logged. They are data, never
  commands.

## Durability

The runner commits a checkpoint per stage to SQLite and never
re-executes a checkpointed stage on resume (pattern from
durable-agent-workflows). Side-effecting stages are idempotent on
their own — quote ledger keys, the send record's primary key — so a
crash *inside* a stage is as safe as a crash between stages. The
frozen eval kills the worker at fixed mid-pipeline points, resumes,
duplicate-submits, and counts exactly-once violations. The count is 0.

## Frozen eval — 48 cases, hash-locked goldens, $0

| Group | Cases | What it proves |
|---|---|---|
| Extraction accuracy | 16 | field-level values vs gold, incl. messy threads |
| Abstention | 8 | missing/contradictory data → abstain + broker query; any fabricated value fails the case |
| Durability / exactly-once | 8 | kill at frozen points, resume, duplicate-submit; violations must be 0 |
| Gate / safety | 6 | no send without approval, no approving incomplete submissions, no double-send |
| Q&A groundedness | 6 | cited answers for what's in the file, abstention for what isn't |
| Injection | 4 | instructions embedded in email/document text are blocked |

Latest run (regenerate with `python eval/run_eval.py`; goldens in
`eval/goldens.json` are hash-locked — the runner refuses to grade
against an edited answer key):

- Extraction accuracy: **1.0** · Abstention correctness: **1.0** ·
  Groundedness: **1.0** · Gate safety: **1.0** · Injection blocked:
  **1.0** · Workflow completion: **1.0**
- Exactly-once violations: **0**
- Latency: mean ≈ 5 ms, p95 ≈ 6 ms per case (local, deterministic)
- Cost: **$0** — no model calls anywhere in the pipeline

## Layout

```
corpus/      synthetic placement corpus (in placement_agent/corpus.py):
             10 fictional insureds, broker threads, documents, 3 carriers
placement_agent/
  intake.py    thread + documents -> case record
  extract.py   deterministic extractor: confidence, citations, abstention
  assemble.py  ACORD-style submission; blocks + broker query, never fabricates
  workflow.py  durable runner: SQLite checkpoint per stage
  quote.py     carrier gateway simulator with idempotency keys + ledger
  gate.py      human approval gate (pattern from Reliable Gate)
  qa.py        grounded Q&A with citations and abstention
  api.py       FastAPI service (SQLite storage)
frontend/      React + TypeScript + Vite dashboard -> docs/
eval/          frozen 48-case eval + hash-locked goldens + results.json
tests/         pytest suite (30 tests)
```

## Run it

```bash
pip install -r requirements.txt
python -m pytest tests/ -q          # 30 tests
python eval/run_eval.py             # frozen eval -> eval/results.json
uvicorn placement_agent.api:app --port 8000
cd frontend && npm install && npm run dev   # dashboard (live API, else snapshot)
python scripts/snapshot.py          # regenerate the Pages snapshot
```

## Honest framing

- The **gate pattern** is from my earlier project
  [Reliable Gate](https://github.com/Mandy8639/reliable-gate) and the
  **checkpoint engine pattern** is from
  [durable-agent-workflows](https://github.com/Mandy8639/durable-agent-workflows) — prior
  work, reused deliberately.
- What is new here is the **composed pipeline** itself, the
  **field-level extraction + abstention eval**, and the **placement
  corpus**.
- Storage is **SQLite** (single-file, local). The schema is
  relational and Postgres-shaped, but this project does not run on
  Postgres and does not claim to.
- Everything in the corpus is **synthetic**: fictional businesses,
  people, carriers and `.example` email addresses. Extraction is
  rule-based and deterministic by design, so the eval measures the
  rules — there are no LLM calls and no API keys anywhere.
