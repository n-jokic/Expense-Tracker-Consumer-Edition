import { useSyncExternalStore } from 'react';

// Amounts are stored and calculated in EUR. Only what the user reads is
// converted, with the rates and the format of the legacy app
// (domain/money.py to_display, ui/formatting.py).
const SYMBOLS: Record<string, string> = {
  EUR: '€', RSD: 'din', USD: '$', GBP: '£', CHF: 'CHF', HRK: 'kn', BAM: 'KM',
  HUF: 'Ft', RON: 'lei', BGN: 'лв', PLN: 'zł', CZK: 'Kč',
};
const WITHOUT_DECIMALS = ['RSD', 'HUF', 'HRK'];

let display = { currency: 'EUR', rate: 1 };
const listeners = new Set<() => void>();

/** The user's display currency. A missing or invalid rate falls back to EUR. */
export function setDisplayCurrency(currency: string | null, rates: Record<string, number>) {
  const rate = currency === 'EUR' ? 1 : rates[currency ?? ''];
  const usable = Number.isFinite(rate) && rate > 0;
  display = { currency: usable && currency ? currency : 'EUR', rate: usable ? rate : 1 };
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** Draws the calling component again when the display currency or its rate changes. */
export function useDisplayCurrency() {
  useSyncExternalStore(subscribe, () => display);
}

export function displayCurrency(): string {
  return display.currency;
}

function format(amount: number, currency: string): string {
  const digits = WITHOUT_DECIMALS.includes(currency) ? 0 : 2;
  const text = Math.abs(amount).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const sign = amount < 0 && /[1-9]/.test(text) ? '-' : '';
  const symbol = SYMBOLS[currency] ?? currency;
  return digits === 0 ? `${sign}${text} ${symbol}` : `${sign}${symbol}${text}`;
}

/** An EUR amount as text in the display currency. */
export function fromEur(amountEur: number): string {
  return format(amountEur * display.rate, display.currency);
}

/** The amount of a record that has its own currency. The typed amount is shown
 * as it is when it is already in the display currency. */
export function fromRecord(amountEur: number, amount: number, currency: string): string {
  if (currency === display.currency) return format(amount, currency);
  const noRate = currency in SYMBOLS ? '' : ', no rate';
  return `${fromEur(amountEur)} (${amount.toFixed(2)} ${currency}${noRate})`;
}
