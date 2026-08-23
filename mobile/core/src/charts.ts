/**
 * Chart spec validation (T0 second half): ai/charts.py ported.
 * The model may name fields and a chart type — never supply numbers;
 * data always comes from canonical tool-result rows. Anything invalid
 * returns null and callers fall back to text/table rendering.
 */

export type ChartKind = "line" | "bar" | "pie";
export type ChartRow = Record<string, unknown>;
export type ChartSpec = {
  type: ChartKind;
  title: string;
  x: string;
  y: string;
  data: ChartRow[];
};

const ALLOWED_TYPES = new Set(["line", "bar", "pie"]);
const MAX_TITLE_LEN = 120;
const MAX_DATA_ROWS = 60;

const TAG_RE = /<[^>]*>/g;
const BRACE_RE = /[{}]/g;
const CTRL_RE = /[\x00-\x1f\x7f]/g;

function cleanTitle(title: unknown): string {
  if (typeof title !== "string") return "";
  let t = title.replace(TAG_RE, "");
  t = t.replace(BRACE_RE, "");
  t = t.replace(CTRL_RE, " ");
  t = t.replace(/\s+/g, " ").trim();
  return t.slice(0, MAX_TITLE_LEN);
}

export function validateChartSpec(
  spec: unknown,
  rowsIn: unknown,
  maxRows: number = MAX_DATA_ROWS,
): ChartSpec | null {
  if (spec === null || typeof spec !== "object" || Array.isArray(spec)) return null;
  const s = spec as Record<string, unknown>;
  const kindRaw = s.type;
  if (typeof kindRaw !== "string") return null;
  const kind = kindRaw.toLowerCase();
  if (!ALLOWED_TYPES.has(kind)) return null;
  const x = s.x as unknown;
  const y = s.y as unknown;
  for (const field of [x, y]) {
    if (typeof field !== "string" || field.length === 0 || field.length > 60) return null;
    if (!/^[A-Za-z_][A-Za-z0-9_]{0,59}$/.test(field)) return null;
  }
  const xf = x as string;
  const yf = y as string;
  let title = typeof s.title === "string" ? cleanTitle(s.title) : "";
  if (title.length === 0) title = `${kind} chart`;
  if (!Array.isArray(rowsIn)) return null;
  const rows = rowsIn as unknown[];
  if (rows.length < 1 || rows.length > maxRows) return null;
  for (const r of rows) {
    if (r === null || typeof r !== "object" || Array.isArray(r)) return null;
    const row = r as ChartRow;
    if (!(xf in row) || !(yf in row)) return null;
    const v = row[yf];
    if (typeof v === "boolean" || typeof v !== "number") return null;
  }
  return {
    type: kind as ChartKind,
    title, x: xf, y: yf,
    data: rows.map((r) => ({ [xf]: (r as ChartRow)[xf], [yf]: (r as ChartRow)[yf] })),
  };
}

/** Pie over a canonical {category: amount_eur} breakdown (strict). */
export function breakdownChart(
  breakdown: Record<string, unknown> | null | undefined,
  title = "Spending by category",
): ChartSpec | null {
  const items = Object.entries(breakdown ?? {});
  if (items.length === 0) return null;
  if (!items.every(([, v]) => typeof v === "number")) return null;
  const rows = items.map(([k, v]) => ({ category: String(k), amount_eur: Number(v) }));
  return validateChartSpec({ type: "pie", title, x: "category", y: "amount_eur" }, rows);
}

/** Bar over canonical merchant rows [{merchant, amount_eur}] (strict). */
export function merchantsChart(
  merchants: unknown[] | null | undefined,
  title = "Top merchants",
): ChartSpec | null {
  const rowsIn = merchants ?? [];
  if (!Array.isArray(rowsIn) || rowsIn.length === 0) return null;
  const ok = rowsIn.every((m) =>
    m !== null && typeof m === "object" && !Array.isArray(m) &&
    typeof (m as ChartRow).merchant === "string" &&
    typeof (m as ChartRow).amount_eur === "number");
  if (!ok) return null;
  const rows = rowsIn.map((m) => {
    const r = m as ChartRow;
    return { merchant: r.merchant as string, amount_eur: Number(r.amount_eur) };
  });
  return validateChartSpec({ type: "bar", title, x: "merchant", y: "amount_eur" }, rows);
}
