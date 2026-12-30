/**
 * mobile/core/src/money.ts -- canonical currency engine (TS mirror).
 *
 * Mirrors domain/money.py cent-exact; verified against
 * protocol/golden/money.json by mobile/core/test/money.golden.test.ts.
 * Any change on the Python side must be regenerated (tools/golden_gen.py)
 * before this file may change.
 */

export const SUPPORTED_CURRENCIES: Record<string, string> = {
  EUR: "\u20ac", RSD: "din", USD: "$", GBP: "\u00a3",
  CHF: "CHF", HRK: "kn", BAM: "KM", HUF: "Ft",
  RON: "lei", BGN: "\u043b\u0432", PLN: "z\u0142", CZK: "K\u010d",
};

export const DEFAULT_RATES: Record<string, number> = {
  EUR: 1.0, RSD: 117.0, USD: 1.08, GBP: 0.85, CHF: 0.94,
  HRK: 7.5345, BAM: 1.9558, HUF: 400.0, RON: 5.0, BGN: 1.9558,
  PLN: 4.3, CZK: 25.0,
};

export const MAX_AMOUNT = 1_000_000.0;

/** CPython float(v)-equivalent rate validation: finite and > 0, else null. */
function validRate(v: unknown): number | null {
  if (typeof v === "boolean") return null; // avoid Number(true)=1 surprise
  const f = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(f) || f <= 0) return null;
  return f;
}

function pow10(n: number): bigint {
  let r = 1n;
  for (let i = 0; i < n; i++) r *= 10n;
  return r;
}

/**
 * Quantize a DECIMAL STRING (shortest round-trip repr, as produced by both
 * Python repr(float) and JS String(number)) to `scale` digits after the
 * point. Default ties-to-even (Decimal.quantize default); mode "half-up"
 * mirrors Decimal ROUND_HALF_UP (ties away from zero, sign-aware).
 * Returns value * 10^scale as BigInt.
 */
export function decimalStringToScaled(
  s: string,
  scale: number,
  mode: "even" | "half-up" = "even",
): bigint {
  let str = s.trim();
  let neg = false;
  if (str.startsWith("-")) {
    neg = true;
    str = str.slice(1);
  } else if (str.startsWith("+")) {
    str = str.slice(1);
  }
  let exp10 = 0;
  const eIdx = str.search(/[eE]/);
  if (eIdx >= 0) {
    exp10 = Number(str.slice(eIdx + 1));
    str = str.slice(0, eIdx);
  }
  const dot = str.indexOf(".");
  let digits: string;
  if (dot >= 0) {
    exp10 -= str.length - dot - 1;
    digits = str.slice(0, dot) + str.slice(dot + 1);
  } else {
    digits = str;
  }
  while (digits.length > 1 && digits.startsWith("0")) digits = digits.slice(1);
  const mag = digits === "" ? 0n : BigInt(digits);
  // value = mag * 10^exp10 ; scaled = value * 10^scale
  const total = exp10 + scale;
  let sInt: bigint;
  let remNum = 0n;
  let remDen = 1n;
  if (total >= 0) {
    sInt = mag * pow10(total);
  } else {
    const q = pow10(-total);
    sInt = mag / q;
    remNum = mag % q;
    remDen = q;
  }
  const overHalf = remNum * 2n > remDen;
  const atHalf = remNum * 2n === remDen;
  const bump =
    overHalf ||
    (atHalf && (mode === "half-up" || sInt % 2n === 1n));
  if (bump) sInt += 1n;
  return neg ? -sInt : sInt;
}

/**
 * Exact decimal decomposition of a finite double:
 *   |x| = digits * 10^exp   (digits: integer BigInt)
 * derived from the IEEE-754 bit pattern without any floating-point scaling.
 */
function exactDecimal(x: number): { neg: boolean; digits: bigint; exp: number } {
  const buf = new DataView(new ArrayBuffer(8));
  buf.setFloat64(0, x);
  const bits = buf.getBigUint64(0);
  const neg = (bits & 0x8000000000000000n) !== 0n;
  const expField = Number((bits >> 52n) & 0x7ffn);
  let mantissa = bits & 0xfffffffffffffn;
  let e2: number;
  if (expField === 0) {
    e2 = -1074; // subnormal (or zero); mantissa stays unshifted
  } else {
    mantissa |= 1n << 52n;
    e2 = expField - 1075;
  }
  // |x| = mantissa * 2^e2.
  if (e2 >= 0) {
    return { neg, digits: mantissa << BigInt(e2), exp: 0 };
  }
  // mantissa / 2^k  ==  (mantissa * 5^k) / 10^k
  const k = -e2;
  let fives = 1n;
  for (let i = 0; i < k; i++) fives *= 5n;
  return { neg, digits: mantissa * fives, exp: -k };
}

/**
 * CPython round(x, ndigits): correctly rounded decimal, ties-to-even,
 * computed on the EXACT binary value (no scaling error), like _Py_dg_dtoa.
 */
export function pyRound(x: number, ndigits: number): number {
  if (!Number.isFinite(x)) return x;
  if (x === 0) return x;
  const { neg, digits, exp } = exactDecimal(x);
  const shift = ndigits;
  // scaled = value * 10^shift = digits * 10^(exp+shift)
  let sInt: bigint;
  let remCmp = { num: 0n, den: 1n }; // remainder fraction of one unit
  const total = exp + shift;
  if (total >= 0) {
    sInt = digits * pow10(total);
  } else {
    const q = pow10(-total);
    sInt = digits / q;
    const rem = digits % q;
    remCmp = { num: rem, den: q };
  }
  // ties-to-even on remCmp vs 1/2
  const twice = remCmp.num * 2n;
  if (twice > remCmp.den || (twice === remCmp.den && sInt % 2n === 1n)) {
    sInt += 1n;
  }
  const sign = neg ? "-" : "";
  const s = sInt.toString().padStart(shift + 1, "0");
  const outStr =
    shift > 0
      ? `${sign}${s.slice(0, -shift)}.${s.slice(-shift)}`
      : `${sign}${s}`;
  return parseFloat(outStr); // correctly rounded double of the decimal string
}

/** Mirrors domain.money.get_rates(settings). */
export function getRates(settings: Record<string, unknown>): Record<string, number> {
  const rates: Record<string, number> = { ...DEFAULT_RATES };
  const stored = settings["currency_rates"];
  // Python: isinstance(stored, dict) and stored  -> truthy non-empty dict only
  if (stored && typeof stored === "object" && Object.keys(stored as object).length > 0) {
    for (const [k, v] of Object.entries(stored as Record<string, unknown>)) {
      const f = validRate(v);
      if (f !== null) rates[k] = f;
    }
  } else {
    const legacy = settings["exchange_rate"];
    if (legacy) {
      const f = validRate(legacy);
      if (f !== null) rates["RSD"] = f;
    }
  }
  rates["EUR"] = 1.0;
  return rates;
}

const invalidRatePrefix = (currency: string): string =>
  `Invalid exchange rate for ${currency}`;

/** Mirrors domain.money.to_eur(amount, currency, rates). */
export function toEur(
  amount: number,
  currency: string,
  rates: Record<string, unknown>,
): number {
  if (!currency || currency === "EUR") return pyRound(Number(amount), 4);
  if (!Object.prototype.hasOwnProperty.call(rates, currency)) {
    throw new Error(`No exchange rate for ${currency}`);
  }
  const r = validRate(rates[currency]);
  if (r === null) throw new Error(invalidRatePrefix(currency));
  return pyRound(Number(amount) / r, 4);
}
