// Data loading: try the local FastAPI service first; if it is not
// reachable (e.g. the GitHub Pages deployment), fall back to the
// bundled static snapshot in ./data/snapshot.json, which is generated
// from a real pipeline run by scripts/snapshot.py.

export interface FieldInfo {
  value: unknown;
  confidence: number;
  source: string | null;
  snippet: string | null;
  status: "ok" | "abstained" | "missing";
  reason?: string;
  candidates?: { value: unknown; source: string }[];
}

export interface CaseView {
  case_id: string;
  business_name: string;
  status: string;
  stages: Record<string, string>;
  stage_results: {
    extract?: {
      fields: Record<string, FieldInfo>;
      injection_flags: { source: string; line: string }[];
    };
    assemble?: {
      status: string;
      broker_query: string | null;
      submission_hash: string | null;
      missing_fields?: string[];
    };
    quote?: { quotes: Quote[] };
    gate?: { gate: string };
  };
  approval: { approver: string } | null;
  send: { sent_at: number } | null;
}

export interface Quote {
  carrier: string;
  annual_premium: number;
  coverage_limit: number;
  deductible: number | null;
  effective_date: string;
  status: string;
}

export interface LedgerRow {
  idempotency_key: string;
  case_id: string;
  carrier: string;
  submission_hash: string;
  quote: Quote;
  requested_at: number;
}

export interface PendingApproval {
  case_id: string;
  business_name: string;
  submission_hash: string | null;
  quotes: Quote[];
}

export interface AuditRow {
  id: number;
  case_id: string | null;
  event: string;
  detail: Record<string, unknown>;
  at: number;
}

export interface Snapshot {
  cases: CaseView[];
  quotes: LedgerRow[];
  approvals: PendingApproval[];
  audit: AuditRow[];
  eval: {
    total_cases: number;
    scorecard: Record<string, unknown>;
    bars_met: Record<string, boolean>;
    all_bars_met: boolean;
    groups: Record<string, { cases: number }>;
  } | null;
  stages: string[];
}

const API = "http://localhost:8000";

export type LoadResult =
  | { mode: "live"; data: Snapshot }
  | { mode: "snapshot"; data: Snapshot };

async function fetchJson(url: string) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url} -> ${res.status}`);
  return res.json();
}

export async function loadData(): Promise<LoadResult> {
  try {
    const [cases, quotes, approvals, audit, evalResults] = await Promise.all([
      fetchJson(`${API}/api/cases`),
      fetchJson(`${API}/api/quotes`),
      fetchJson(`${API}/api/approvals`),
      fetchJson(`${API}/api/audit`),
      fetchJson(`${API}/api/eval`).catch(() => null),
    ]);
    return {
      mode: "live",
      data: {
        cases,
        quotes,
        approvals,
        audit,
        eval: evalResults,
        stages: ["intake", "extract", "assemble", "quote", "gate", "send"],
      },
    };
  } catch {
    const data = (await fetchJson("./data/snapshot.json")) as Snapshot;
    return { mode: "snapshot", data };
  }
}

export async function approveCase(caseId: string): Promise<void> {
  const res = await fetch(`${API}/api/cases/${caseId}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approver: "dana@brokerage.example" }),
  });
  if (!res.ok) throw new Error(`approve -> ${res.status}`);
}
