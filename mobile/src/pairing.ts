export type PairingPayload = { url: string; code: string };

export function parsePairingPayload(raw: string): PairingPayload | null {
  if (typeof raw !== "string") return null;
  let value: unknown;
  try { value = JSON.parse(raw); } catch { return null; }
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;

  const input = value as { url?: unknown; code?: unknown };
  if (typeof input.url !== "string" || typeof input.code !== "string") return null;
  const url = input.url.trim();
  const code = input.code.trim();
  if (!url || url.length > 2048 || code.length < 4 || code.length > 128) return null;
  if (!/^(?:http|https):/.test(url)) return null;
  if (url.includes("#")) return null;

  let parsed: URL;
  try { parsed = new URL(url); } catch { return null; }
  if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) return null;
  if (parsed.username || parsed.password || parsed.hash) return null;

  return { url: url.replace(/\/+$/, ""), code };
}
