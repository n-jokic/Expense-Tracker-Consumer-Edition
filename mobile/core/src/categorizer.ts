/**
 * Learned categorizer INFERENCE (T1-lite): replays forecasting._CategorizerModel
 * from weights exported to protocol/golden/categorizer.json.
 *
 * Faithful to the sklearn pipeline for the exported model family:
 *  - word TF-IDF (token_pattern \\b\\w\\w+\\b, ngrams 1-2, smooth idf, l2),
 *  - char_wb TF-IDF (3-5 grams over space-padded words, l2),
 *  - FeatureUnion order [word, char] then multinomial LR argmax.
 * Merchant normalization is PC-side by contract: callers pass PREPARED
 * texts (fixture exports them verbatim). Labels pinned, not probabilities.
 */

export type TfIdfBlock = { vocab: Record<string, number>; idf: number[] };
export type CategorizerModel = {
  classes: string[];
  word: TfIdfBlock;
  char: TfIdfBlock;
  coef: number[][];
  intercept: number[];
};

export function parseCategorizerModel(raw: unknown): CategorizerModel {
  const m = (raw ?? {}) as Record<string, unknown>;
  const classes = m.classes as string[];
  const word = m.word as TfIdfBlock;
  const char = m.char as TfIdfBlock;
  const coef = m.coef as number[][];
  const intercept = m.intercept as number[];
  if (!Array.isArray(classes) || classes.length < 2) {
    throw new Error("categorizer model needs >=2 classes");
  }
  return { classes, word, char, coef, intercept };
}

function wordTerms(text: string): string[] {
  const tokens = text.toLowerCase().match(/\b\w\w+\b/g) ?? [];
  const out = [...tokens];
  for (let i = 0; i + 1 < tokens.length; i++) out.push(`${tokens[i]} ${tokens[i + 1]}`);
  return out;
}

function charWbTerms(text: string): string[] {
  const ws = text.replace(/\s\s+/g, " ");
  const words = ws.split(" ").filter((w) => w.length > 0);
  const out: string[] = [];
  for (const w of words) {
    const padded = ` ${w} `;
    for (let n = 3; n <= 5; n++) {
      // Mirrors sklearn _char_wb_ngrams EXACTLY: the first (possibly
      // shorter-than-n) window IS emitted, then slide while it fits,
      // and stop enlarging n once no slide happened.
      let offset = 0;
      out.push(padded.slice(offset, offset + n));
      while (offset + n < padded.length) {
        offset++;
        out.push(padded.slice(offset, offset + n));
      }
      if (offset === 0) break;
    }
  }
  return out;
}

function blockSparse(block: TfIdfBlock, terms: string[]): Map<number, number> {
  const counts = new Map<number, number>();
  for (const term of terms) {
    const idx = block.vocab[term];
    if (idx === undefined) continue;
    counts.set(idx, (counts.get(idx) ?? 0) + 1);
  }
  let sq = 0;
  const weighted = new Map<number, number>();
  for (const [idx, c] of counts) {
    const v = c * block.idf[idx];
    weighted.set(idx, v);
    sq += v * v;
  }
  const norm = Math.sqrt(sq);
  if (norm > 0) {
    for (const [idx, v] of weighted) weighted.set(idx, v / norm);
  }
  return weighted;
}

/** Predicted class label for an ALREADY-PREPARED description. */
export function predictCategory(model: CategorizerModel, preparedText: string): string {
  // FeatureUnion column order is [word | char]: char vocab indices are
  // local to their block and must be offset by the word-feature width.
  const charOffset = model.word.idf.length;
  const w = blockSparse(model.word, wordTerms(preparedText));
  const c = blockSparse(model.char, charWbTerms(preparedText));
  let bestIdx = 0;
  let bestScore = -Infinity;
  for (let ci = 0; ci < model.classes.length; ci++) {
    let score = model.intercept[ci];
    const row = model.coef[ci] ?? [];
    for (const [idx, v] of w) score += (row[idx] ?? 0) * v;
    for (const [idx, v] of c) score += (row[charOffset + idx] ?? 0) * v;
    if (score > bestScore) { bestScore = score; bestIdx = ci; }
  }
  return model.classes[bestIdx];
}
