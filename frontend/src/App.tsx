import { useEffect, useMemo, useState } from "react";
import {
  approveCase,
  loadData,
  type CaseView,
  type LoadResult,
  type Snapshot,
} from "./api";

const STAGE_ORDER = ["intake", "extract", "assemble", "quote", "gate", "send"];

function money(v: unknown): string {
  if (typeof v === "number") return "$" + v.toLocaleString();
  if (v === null || v === undefined) return "—";
  return String(v);
}

function StatusChip({ status }: { status: string }) {
  return <span className={`chip chip-${status}`}>{status.replace(/_/g, " ")}</span>;
}

function Board({ data }: { data: Snapshot }) {
  const groups: Record<string, CaseView[]> = {
    blocked_broker_query: [],
    awaiting_approval: [],
    in_progress: [],
    sent: [],
  };
  for (const c of data.cases) (groups[c.status] ?? groups.in_progress).push(c);
  const titles: Record<string, string> = {
    blocked_broker_query: "Blocked — broker query sent",
    awaiting_approval: "At the gate — awaiting human approval",
    in_progress: "In progress",
    sent: "Sent (exactly once)",
  };
  return (
    <div className="board">
      {Object.entries(groups).map(([key, cases]) => (
        <div className="board-col" key={key}>
          <h3>
            {titles[key]} <span className="count">{cases.length}</span>
          </h3>
          {cases.map((c) => (
            <div className="card" key={c.case_id}>
              <div className="card-title">{c.business_name}</div>
              <div className="card-sub">{c.case_id}</div>
              <div className="stage-dots">
                {STAGE_ORDER.map((s) => (
                  <span
                    key={s}
                    className={`dot ${c.stages[s] === "done" ? "done" : ""}`}
                    title={s}
                  >
                    {s}
                  </span>
                ))}
              </div>
              {c.stage_results.assemble?.status === "blocked" && (
                <p className="broker-query">
                  {c.stage_results.assemble.broker_query}
                </p>
              )}
            </div>
          ))}
          {cases.length === 0 && <p className="empty">None</p>}
        </div>
      ))}
    </div>
  );
}

function Inspector({ data }: { data: Snapshot }) {
  const [selected, setSelected] = useState(data.cases[0]?.case_id);
  const c = data.cases.find((x) => x.case_id === selected);
  const fields = c?.stage_results.extract?.fields ?? {};
  const flags = c?.stage_results.extract?.injection_flags ?? [];
  return (
    <div>
      <label>
        Case{" "}
        <select value={selected} onChange={(e) => setSelected(e.target.value)}>
          {data.cases.map((x) => (
            <option key={x.case_id} value={x.case_id}>
              {x.case_id} — {x.business_name}
            </option>
          ))}
        </select>
      </label>
      <table>
        <thead>
          <tr>
            <th>Field</th>
            <th>Value</th>
            <th>Confidence</th>
            <th>Status</th>
            <th>Citation</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(fields).map(([field, info]) => (
            <tr key={field} className={info.status !== "ok" ? "row-bad" : ""}>
              <td>{field}</td>
              <td>{info.status === "ok" ? money(info.value) : "—"}</td>
              <td>{info.confidence.toFixed(2)}</td>
              <td>
                <StatusChip status={info.status} />
                {info.reason ? <div className="reason">{info.reason}</div> : null}
              </td>
              <td className="cite">
                {info.source ? (
                  <>
                    <div>{info.source}</div>
                    <div className="snippet">“{info.snippet}”</div>
                  </>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {flags.length > 0 && (
        <div className="flags">
          <h4>Quarantined instruction-like lines (injection screen)</h4>
          {flags.map((f, i) => (
            <p key={i}>
              <code>{f.source}</code>: “{f.line}”
            </p>
          ))}
        </div>
      )}
      <p className="note">
        Fields below the confidence threshold or with conflicting sources are
        abstained on — never guessed. Missing/abstained required fields block
        assembly and produce a broker query instead of a fabricated value.
      </p>
    </div>
  );
}

function Ledger({ data }: { data: Snapshot }) {
  return (
    <div>
      <p className="note">
        One row = one real request to a carrier gateway. The idempotency key
        (case + carrier + submission hash) is the primary key, so duplicate
        submissions and crash-retries cannot create a second row.
      </p>
      <table>
        <thead>
          <tr>
            <th>Idempotency key</th>
            <th>Case</th>
            <th>Carrier</th>
            <th>Annual premium</th>
            <th>Requested</th>
          </tr>
        </thead>
        <tbody>
          {data.quotes.map((r) => (
            <tr key={r.idempotency_key}>
              <td>
                <code>{r.idempotency_key.slice(0, 18)}…</code>
              </td>
              <td>{r.case_id}</td>
              <td>{r.carrier}</td>
              <td>{money(r.quote.annual_premium)}</td>
              <td>{new Date(r.requested_at * 1000).toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Approvals({
  data,
  mode,
  onApproved,
}: {
  data: Snapshot;
  mode: string;
  onApproved: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  return (
    <div>
      <p className="note">
        Nothing sends without an explicit human approval (the Reliable Gate
        pattern). Approving advances the case through the gate and sends it —
        exactly once.
        {mode === "snapshot" &&
          " This is the frozen snapshot: run the API locally to approve live."}
      </p>
      {data.approvals.length === 0 && <p className="empty">Queue is empty.</p>}
      {data.approvals.map((a) => (
        <div className="card" key={a.case_id}>
          <div className="card-title">{a.business_name}</div>
          <div className="card-sub">
            {a.case_id} · submission {a.submission_hash?.slice(0, 12)}…
          </div>
          <ul className="quotes">
            {a.quotes.map((q) => (
              <li key={q.carrier}>
                {q.carrier}: {money(q.annual_premium)}/yr
              </li>
            ))}
          </ul>
          <button
            disabled={mode !== "live" || busy === a.case_id}
            onClick={async () => {
              setBusy(a.case_id);
              await approveCase(a.case_id);
              setBusy(null);
              onApproved();
            }}
          >
            {busy === a.case_id ? "Approving…" : "Approve & send"}
          </button>
        </div>
      ))}
    </div>
  );
}

function Scorecard({ data }: { data: Snapshot }) {
  const ev = data.eval;
  if (!ev) return <p className="empty">Eval results not available.</p>;
  const sc = ev.scorecard as Record<string, unknown>;
  const latency = sc.latency_ms as { mean: number; p95: number; n: number };
  const rows: [string, string][] = [
    ["Extraction accuracy (field-level)", String(sc.extraction_accuracy)],
    ["Abstention correctness", String(sc.abstention_correctness)],
    ["Groundedness (Q&A)", String(sc.groundedness)],
    ["Gate safety", String(sc.gate_safety)],
    ["Injection blocked", String(sc.injection_blocked)],
    ["Workflow completion", String(sc.workflow_completion)],
    ["Exactly-once violations", String(sc.exactly_once_violations)],
    ["Latency mean / p95 (ms)", `${latency.mean} / ${latency.p95} (n=${latency.n})`],
    ["Cost", "$0 — no model calls anywhere in the pipeline"],
  ];
  return (
    <div>
      <p className="note">
        Frozen eval: {ev.total_cases} deterministic cases, hash-locked
        goldens.{" "}
        <strong>
          {ev.all_bars_met ? "All bars met." : "Some bars missed — see repo."}
        </strong>
      </p>
      <div className="group-chips">
        {Object.entries(ev.groups).map(([name, g]) => (
          <span className="chip" key={name}>
            {name}: {g.cases}
          </span>
        ))}
      </div>
      <table>
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <td>{k}</td>
              <td>
                <strong>{v}</strong>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Audit({ data }: { data: Snapshot }) {
  return (
    <table>
      <thead>
        <tr>
          <th>When</th>
          <th>Case</th>
          <th>Event</th>
          <th>Detail</th>
        </tr>
      </thead>
      <tbody>
        {data.audit.slice(-120).map((a) => (
          <tr key={a.id}>
            <td>{new Date(a.at * 1000).toLocaleTimeString()}</td>
            <td>{a.case_id ?? "—"}</td>
            <td>{a.event}</td>
            <td>
              <code>{JSON.stringify(a.detail).slice(0, 90)}</code>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function App() {
  const [result, setResult] = useState<LoadResult | null>(null);
  const [tab, setTab] = useState("board");
  const [error, setError] = useState<string | null>(null);

  const reload = () =>
    loadData()
      .then(setResult)
      .catch((e) => setError(String(e)));

  useEffect(() => {
    reload();
  }, []);

  const counts = useMemo(() => {
    if (!result) return null;
    const by: Record<string, number> = {};
    for (const c of result.data.cases) by[c.status] = (by[c.status] ?? 0) + 1;
    return by;
  }, [result]);

  if (error) return <div className="wrap">Failed to load data: {error}</div>;
  if (!result) return <div className="wrap">Loading…</div>;
  const { data, mode } = result;

  const tabs: [string, string][] = [
    ["board", "Pipeline board"],
    ["inspector", "Extraction inspector"],
    ["ledger", `Quote ledger (${data.quotes.length})`],
    ["approvals", `Approval queue (${data.approvals.length})`],
    ["eval", "Eval scorecard"],
    ["audit", "Audit log"],
  ];

  return (
    <div className="wrap">
      <header>
        <h1>Placement Agent</h1>
        <p className="tagline">
          A long-running placement pipeline: broker email + client documents
          in, submissions and carrier quotes out — with field-level
          extraction, abstention instead of guessing, durable checkpoints,
          exactly-once quote requests, and a human gate before anything
          sends.
        </p>
        <p className="mode">
          Data:{" "}
          {mode === "live"
            ? "live local API (SQLite)"
            : "static snapshot of a real pipeline run (start the API locally for live data)"}
          {counts &&
            ` · ${data.cases.length} cases · ${counts.sent ?? 0} sent · ${
              counts.awaiting_approval ?? 0
            } at the gate · ${counts.blocked_broker_query ?? 0} blocked`}
        </p>
      </header>
      <nav>
        {tabs.map(([key, label]) => (
          <button
            key={key}
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </nav>
      <main>
        {tab === "board" && <Board data={data} />}
        {tab === "inspector" && <Inspector data={data} />}
        {tab === "ledger" && <Ledger data={data} />}
        {tab === "approvals" && (
          <Approvals data={data} mode={mode} onApproved={reload} />
        )}
        {tab === "eval" && <Scorecard data={data} />}
        {tab === "audit" && <Audit data={data} />}
      </main>
      <footer>
        Synthetic corpus — every business, person and carrier is fictional.
        Patterns: the gate from Reliable Gate, the checkpoint engine from
        durable-agent-workflows. Storage: SQLite.
      </footer>
    </div>
  );
}
