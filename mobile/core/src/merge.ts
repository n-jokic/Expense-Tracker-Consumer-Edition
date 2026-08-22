/**
 * Server snapshot row -> local store record mappers. Field names follow the
 * ORM serialization captured in protocol/golden/sync.json; EUR values are
 * authoritative (the server recomputes them). Business `date` wins over
 * created_at so month filtering matches desktop semantics.
 */

function str(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : v == null ? fallback : String(v);
}
function num(v: unknown): number {
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
}
function day(v: unknown): string {
  return typeof v === "string" && v.length >= 10 ? v.slice(0, 10) : "";
}

export type ExpenseRow = { id: string; amountEur: number; currency: string; category: string; note: string; createdAt: string };
export function rowToExpense(row: Record<string, unknown>): ExpenseRow {
  return {
    id: str(row.id),
    amountEur: num(row.amount_eur),
    currency: str(row.currency, "EUR"),
    category: str(row.category),
    note: str(row.description),
    createdAt: str(row.date ?? row.created_at ?? "").slice(0, 10),
  };
}

export type IncomeRow = { id: string; source: string; amountEur: number; createdAt: string };
export function rowToIncome(row: Record<string, unknown>): IncomeRow {
  return {
    id: str(row.id),
    source: str(row.source),
    amountEur: num(row.actual_eur),
    createdAt: str(row.date ?? row.created_at ?? "").slice(0, 10),
  };
}

export type LoanRow = { id: string; name: string; principalEur: number };
export function rowToLoan(row: Record<string, unknown>): LoanRow {
  return { id: str(row.id), name: str(row.name), principalEur: num(row.principal_eur) };
}

export type HoldingRow = { id: string; symbol: string; costEur: number };
export function rowToHolding(row: Record<string, unknown>): HoldingRow {
  return { id: str(row.id), symbol: str(row.symbol), costEur: num(row.cost_eur) };
}

export type SavingsEntryRow = { id: string; goalName: string; amountEur: number; createdAt: string };
export function rowToSavingsEntry(row: Record<string, unknown>): SavingsEntryRow {
  return {
    id: str(row.id),
    goalName: str(row.goal_name),
    amountEur: num(row.deposited_eur),
    createdAt: day(row.date ?? row.created_at),
  };
}

export type TermAccountRow = { id: string; goalName: string; amountEur: number; annualRate: number; status: "active" | "closed" };
export function rowToTermAccount(row: Record<string, unknown>): TermAccountRow {
  const status = str(row.status, "active");
  return {
    id: str(row.id),
    goalName: str(row.goal_name),
    amountEur: num(row.amount_eur),
    annualRate: num(row.annual_rate),
    status: status === "closed" ? "closed" : "active",
  };
}
