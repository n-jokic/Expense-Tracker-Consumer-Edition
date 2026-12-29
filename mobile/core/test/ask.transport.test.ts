/**
 * Ask transport tests: askQuestion + applyProposal against a stubbed
 * fetch (no live server needed).
 */
import { applyProposal, askQuestion, type AskProposalJson } from "../../src/syncClient.ts";

let pass = 0;
const failures: string[] = [];
function check(name: string, ok: boolean, detail = ""): void {
  if (ok) pass++;
  else failures.push(`${name}${detail ? " — " + detail : ""}`);
}

function fakeFetch(routes: Record<string, { status: number; body: unknown }>) {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  const fn = async (url: string, init?: RequestInit) => {
    calls.push({ url, init: (init ?? {}) as RequestInit });
    const key = Object.keys(routes).find((k) => url.endsWith(k));
    if (!key) throw new Error("unexpected url " + url);
    const r = routes[key];
    return {
      ok: r.status < 400,
      status: r.status,
      text: async () => JSON.stringify(r.body),
      json: async () => r.body,
    } as unknown as Response;
  };
  return { fn: fn as unknown as typeof fetch, calls };
}

{
  const f = fakeFetch({ "/api/v2/ask": { status: 200, body: {
    answer: "You spent €50.00", error: null, proposal: null,
    requires_local_model: false, tool_calls: [{ tool: "aggregate_spending", result: { total_eur: 50 } }],
  } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await askQuestion("http://x:8502", "tok", "How much did I spend this month?");
  globalThis.fetch = orig;
  check("ask parses answer", out.answer === "You spent €50.00");
  check("ask maps tool_calls", out.toolCalls[0]?.tool === "aggregate_spending");
  check("ask local-model flag", out.requiresLocalModel === false);
  const sent = JSON.parse(String(f.calls[0].init.body));
  check("ask payload", sent.question === "How much did I spend this month?");
  check("auth header", String((f.calls[0].init.headers as Record<string, string>).Authorization) === "Bearer tok");
}

{
  const f = fakeFetch({ "/api/v2/ask": { status: 200, body: { answer: null, error: null, requires_local_model: true, tool_calls: [] } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await askQuestion("http://x:8502", "t", "life advice?");
  globalThis.fetch = orig;
  check("llm-needed mapped", out.requiresLocalModel === true && out.proposal === null);
}

const proposal: AskProposalJson = {
  type: "budget_change", category: "Dining Out", amount_eur: 350, year: 2026, month: 6,
};

{
  const f = fakeFetch({ "/api/v2/ask/apply": { status: 200, body: { applied: true, revision: 7, affected_ids: ["2026-06:Dining Out"] } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await applyProposal("http://x:8502", "t", proposal, true, "key-1");
  globalThis.fetch = orig;
  check("apply applied", out.kind === "applied" && out.revision === 7 &&
    (out.affectedIds?.[0] ?? "") === "2026-06:Dining Out");
  const sent = JSON.parse(String(f.calls[0].init.body));
  check("apply payload confirmed", sent.confirmed === true && sent.amount_eur === 350);
}

{
  const f = fakeFetch({ "/api/v2/ask/apply": { status: 200, body: { applied: false, requires_confirmation: true, threshold_eur: 500 } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await applyProposal("http://x:8502", "t", proposal, false, "key-1");
  globalThis.fetch = orig;
  check("apply needs-confirm mapping", out.kind === "needs_confirmation" && out.thresholdEur === 500);
}

{
  const f = fakeFetch({ "/api/v2/ask/apply": { status: 429, body: {
    error: { code: "AGENT_MUTATION_RATE_LIMITED", message: "agent mutation cap reached (20/24h)", details: null },
  } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await applyProposal("http://x:8502", "t", proposal, true, "key-1");
  globalThis.fetch = orig;
  check("apply rate-limit mapping", out.kind === "rate_limited");
  check("apply rate-limit envelope code", out.kind === "rate_limited" &&
    out.detail.includes("AGENT_MUTATION_RATE_LIMITED"));
}

{
  const f = fakeFetch({ "/api/v2/ask/apply": { status: 400, body: {
    error: { code: "PROPOSAL_INVALID", message: "unknown budget category: Nope", details: null },
  } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await applyProposal("http://x:8502", "t", { ...proposal, category: "Nope" }, true, "key-1");
  globalThis.fetch = orig;
  check("apply rejected mapping", out.kind === "rejected" && out.detail.includes("category"));
  check("apply rejected envelope code", out.kind === "rejected" &&
    out.detail.includes("PROPOSAL_INVALID"));
}

{
  const f = fakeFetch({ "/api/v2/ask/apply": { status: 409, body: {
    error: { code: "PROPOSAL_REVISION_CONFLICT", message: "changed", details: null },
  } } });
  const orig = globalThis.fetch;
  globalThis.fetch = f.fn;
  const out = await applyProposal("http://x:8502", "t", { ...proposal, revision: "rev-1" }, true, "key-1");
  await applyProposal("http://x:8502", "t", proposal, true, "key-1");
  globalThis.fetch = orig;
  const [withRevision, without] = f.calls.map((c) => c.init.headers as Record<string, string>);
  check("apply conflict mapping", out.kind === "conflict" &&
    out.detail.includes("PROPOSAL_REVISION_CONFLICT"));
  check("apply sends key and revision", withRevision["Idempotency-Key"] === "key-1" &&
    withRevision["If-Match"] === "rev-1");
  check("apply without a server revision", !("If-Match" in without));
}

if (failures.length) {
  console.error(`ASK TRANSPORT FAILED (${failures.length}):`);
  for (const f of failures) console.error("  - " + f);
  process.exit(1);
}
console.log(`ASK TRANSPORT OK: ${pass} checks`);
