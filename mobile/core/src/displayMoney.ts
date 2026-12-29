import { SUPPORTED_CURRENCIES } from "./money.ts";
import { isStale, STALE_AFTER_DAYS } from "./rateCache.ts";
import type { BootstrapJson } from "./sync.ts";

const WITHOUT_DECIMALS = ["RSD", "HUF", "HRK"];

type Rates = Pick<BootstrapJson, "settings" | "rates"> | null;

/** 1 EUR in this currency, from the last sync. null = unknown; it is never guessed. */
export function knownRate(bootstrap: Rates, currency: string): number | null {
  const rate = currency === "EUR" ? 1 : Number(bootstrap?.rates[currency]);
  return Number.isFinite(rate) && rate > 0 ? rate : null;
}

/** The day of the last rate update on the PC (YYYY-MM-DD). */
export function rateDayOf(bootstrap: Rates): string | null {
  const updated = bootstrap?.settings.rates_updated_at;
  return typeof updated === "string" ? updated.slice(0, 10) : null;
}

/** An amount in its own currency, in the format of the PC. */
export function formatAmount(value: number, currency: string): string {
  const digits = WITHOUT_DECIMALS.includes(currency) ? 0 : 2;
  const symbol = SUPPORTED_CURRENCIES[currency] ?? currency;
  const amount = Math.abs(value);
  // Rounds the decimal text, as the PC does: 1.005 is 1.01, but toFixed gives 1.00.
  // A smaller number has an exponent in its text, and is zero here.
  const rounded = amount < 1e-6 ? 0 : Number(`${Math.round(Number(`${amount}e${digits}`))}e-${digits}`);
  const [whole = "", cents] = rounded.toFixed(digits).split(".");
  const text = whole.replace(/\B(?=(\d{3})+$)/g, ",") + (cents ? `.${cents}` : "");
  const sign = value < 0 && /[1-9]/.test(text) ? "−" : "";
  return digits === 0 ? `${sign}${text} ${symbol}` : `${sign}${symbol}${text}`;
}

export type DisplayMoney = {
  currency: string;
  /** 1 EUR in the display currency. */
  rate: number;
  /** The day of the last rate update on the PC (YYYY-MM-DD). */
  rateDay: string | null;
  /** Why the shown amounts can be wrong or are not in the currency of the PC. */
  warning: string | null;
  /** An EUR amount as text. Only for reading: it is never stored or queued. */
  money: (eur: number) => string;
  /** The amount of an expense as text. One in the display currency is shown as it was typed. */
  expenseMoney: (expense: { amountEur: number; amount?: number | null; currency: string }) => string;
};

/** The display currency of the PC, with the rate of the last sync. The format is the one of
 *  the PC (desktop_ui/src/app/money.ts), with the longer minus of the phone. */
export function displayMoney(bootstrap: Rates, today: string): DisplayMoney {
  const chosen = String(bootstrap?.settings.default_currency || "EUR");
  const chosenRate = knownRate(bootstrap, chosen);
  const currency = chosenRate === null ? "EUR" : chosen;
  const rate = chosenRate ?? 1;
  const rateDay = rateDayOf(bootstrap);

  let warning: string | null = null;
  if (chosenRate === null) warning = `The PC shows ${chosen}, but there is no usable rate for it. Amounts are in EUR.`;
  else if (currency !== "EUR" && !rateDay) warning = `The PC gave no date for the ${currency} rate. The amounts can be out of date.`;
  else if (currency !== "EUR" && isStale({ rates: {}, fetchedAt: rateDay }, today)) {
    warning = `The ${currency} rate is from ${rateDay}, more than ${STALE_AFTER_DAYS} days ago. Refresh the rates on the PC, then sync.`;
  }

  const money = (eur: number) => formatAmount(eur * rate, currency);
  return {
    currency, rate, rateDay, warning, money,
    expenseMoney: (e) => e.currency === currency && e.amount != null ? formatAmount(e.amount, currency) : money(e.amountEur),
  };
}
