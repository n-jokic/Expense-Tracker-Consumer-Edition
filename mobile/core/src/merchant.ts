/**
 * Merchant normalization - parity twin of domain/merchant.py.
 * Shared by categorization, recurring detection and OCR on-device:
 * the phone MUST normalize raw text before feeding the pinned
 * categorizer. Pinned by protocol/golden/merchants.json.
 */
const BANK_PREFIXES = /^(?:pos|purchase|payment|debit|c\/o|terminal)\b[\s:]*/;
const MASKED_CARD = /(?:\*+\s*\d{2,4}|x+\d{2,4})/g;
const TX_ID = /\b[a-z]{0,2}\d{6,}\b/g;
const STORE_ID = /(?:#\s*\d+|no\.?\s*\d+|store\s*\d+|prod\s*\d+)/g;
const APOSTROPHES = /['’`´]/g;
const PUNCT = /[^\p{L}\p{N}_\s]+/gu;
const WS = /\s+/g;
const SUFFIX_TOKENS = /\b(?:doo|d\.o\.o\.?|ad|a\.d\.?|beograd|bg|novisad|srbija|srbi?a)\b/g;

const ALIAS: Record<string, string> = {
  lidl: "Lidl",
  kaufland: "Kaufland",
  maxi: "Maxi",
  idea: "Idea",
  tempo: "Tempo",
  dis: "DIS",
  mcdonalds: "McDonald's",
  kfc: "KFC",
};

function stripSuffixWords(s: string): string {
  return s.replace(SUFFIX_TOKENS, " ").trim();
}

export function normalizeMerchant(raw: string): string {
  if (!raw) return "";
  let s = raw.normalize("NFKD").replace(/[\u0300-\u036f]/g, "");
  s = s.replace(/ß/g, "ss");
  s = s.toLowerCase();
  s = s.replace(BANK_PREFIXES, "");
  s = s.replace(MASKED_CARD, " ");
  s = s.replace(TX_ID, " ");
  s = s.replace(STORE_ID, " ");
  s = s.replace(APOSTROPHES, "");
  s = s.replace(PUNCT, " ");
  s = stripSuffixWords(s);
  s = s.replace(WS, " ").trim();
  if (s && s.includes(" ")) {
    const toks = s.split(" ").filter((t) => t);
    for (const t of toks) {
      if (t in ALIAS) return t;
    }
  }
  return s.trim();
}

export type MerchantMatch = {
  raw: string;
  normalized: string;
  canonical: string | null;
  confidence: number;
  source: "none" | "alias" | "known_canonicals" | "token_match" | "normalized";
};

/** Map raw merchant text to normalized + optional canonical. */
export function matchMerchant(raw: string, knownCanonicals: string[] | null = null): MerchantMatch {
  const normalized = normalizeMerchant(raw);
  let canonical: string | null = null;
  let confidence = 0;
  let source: MerchantMatch["source"] = "normalized";
  if (!normalized) {
    return { raw: raw || "", normalized: "", canonical: null, confidence: 0, source: "none" };
  }
  if (normalized in ALIAS) {
    canonical = ALIAS[normalized];
    confidence = 0.9;
    source = "alias";
  } else if (knownCanonicals && knownCanonicals.length) {
    const lookup: Record<string, string> = {};
    for (const c of knownCanonicals) lookup[c.toLowerCase()] = c;
    if (normalized in lookup) {
      canonical = lookup[normalized];
      confidence = 0.85;
      source = "known_canonicals";
    } else {
      const first = normalized.includes(" ") ? normalized.split(" ")[0] : normalized;
      if (first in lookup) {
        canonical = lookup[first];
        confidence = 0.6;
        source = "token_match";
      } else {
        confidence = 0.4;
      }
    }
    if (canonical === null) confidence = 0.4;
  } else {
    confidence = normalized.includes(" ") ? 0.5 : 0.7;
    if (normalized.length >= 3) confidence = Math.max(confidence, 0.6);
  }
  return { raw, normalized, canonical, confidence, source };
}
