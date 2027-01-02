import { formatAmount, knownRate, rateDayOf } from "./displayMoney.ts";
import { toEur } from "./money.ts";
import { isStale, STALE_AFTER_DAYS } from "./rateCache.ts";
import type { BootstrapJson, ChangeInput, SyncSnapshot } from "./sync.ts";

/** The amount as it was typed, in the format that the PC uses next to a converted amount. */
export const originalAmount = (amount: number, currency: string) => `${amount.toFixed(2)} ${currency}`;

/** The EUR value that this phone expects, and the rate behind it in words. The PC calculates the
 *  final value. Without a rate `eur` is null, and the expense cannot be saved. */
export function estimateEur(
  bootstrap: Pick<BootstrapJson, "settings" | "rates"> | null, amount: number, currency: string, today: string,
): { eur: number | null; text: string | null } {
  if (currency === "EUR") return { eur: amount, text: null };
  const rate = knownRate(bootstrap, currency);
  if (rate === null) {
    return { eur: null, text: `This phone has no ${currency} rate, so it cannot save this amount yet. Sync with the PC to get the rate, or enter the amount in EUR.` };
  }
  const eur = toEur(amount, currency, { [currency]: rate });
  const day = rateDayOf(bootstrap);
  const age = day === null ? "of an unknown day" : `of ${day}`;
  const old = day !== null && isStale({ rates: {}, fetchedAt: day }, today) ? ` This rate is more than ${STALE_AFTER_DAYS} days old.` : "";
  return { eur, text: `About ${formatAmount(eur, "EUR")}, with 1 EUR = ${rate} ${currency} ${age}.${old} The PC calculates the final value at the sync.` };
}

/** True when the PC has not calculated the EUR value of this queued expense yet. */
export const isEstimated = ({ table, fields }: ChangeInput) =>
  table === "expenses" && "amount" in fields && fields.currency !== "EUR";

/** `latestRate`: the PC has no rate for the day of this expense. `base`: for an edit made during this
 *  sync, see Outbox.ack. An older PC does not say either. */
export type AppliedEntry = { table: string; id: string; latestRate?: boolean; base?: string | null };

/** Says which estimates of this phone the PC replaced with another value, and which values do not
 *  use the rate of their day. */
export function correctedEstimates(
  sent: ChangeInput[], applied: AppliedEntry[],
  remaps: Array<{ table: string; from: string; to: string }>, snapshot: SyncSnapshot,
): string {
  const lines: string[] = [];
  for (const change of sent.filter(isEstimated)) {
    if (!applied.some((a) => a.table === "expenses" && a.id === change.id)) continue;
    const id = remaps.find((m) => m.table === "expenses" && m.from === change.id)?.to ?? change.id;
    const row = (snapshot.expenses ?? []).find((r) => r.id === id);
    const { amount, currency, amount_eur } = change.fields;
    if (!row || row.amount !== amount || row.currency !== currency) continue;
    const [estimate, final] = [amount_eur, row.amount_eur].map((eur) => formatAmount(Number(eur), "EUR"));
    if (estimate !== final) lines.push(`${originalAmount(Number(amount), String(currency))} is ${final}, not ${estimate}`);
  }
  const more = lines.length > 3 ? `, and ${lines.length - 3} more` : "";
  const latest = applied.filter((a) => a.latestRate).length;
  return [
    lines.length ? `The PC used its own rate: ${lines.slice(0, 3).join("; ")}${more}.` : "",
    latest ? `The PC has no exchange rate for the day of ${latest} expense${latest === 1 ? "" : "s"}, so it used its latest rate.` : "",
  ].filter(Boolean).join(" ");
}
