import { strict as assert } from "node:assert";
import { parsePairingPayload } from "../../src/pairing.ts";

const valid = [
  ["http://192.168.1.20:8502/", "lan1"],
  ["http://my-host.ts.net:8502///", "tailscale"],
] as const;

for (const [url, code] of valid) {
  assert.deepEqual(parsePairingPayload(JSON.stringify({ url, code })), {
    url: url.replace(/\/+$/, ""), code,
  });
}

const cert = "0a".repeat(32);
assert.deepEqual(parsePairingPayload(JSON.stringify({ url: "https://192.168.1.20:8502/", code: "tls1", cert })), {
  url: `https://192.168.1.20:8502#${cert}`, code: "tls1",
});

for (const raw of [
  "not json",
  JSON.stringify({ url: "https://192.168.1.20:8502", code: "1234" }),
  JSON.stringify({ url: "https://192.168.1.20:8502", code: "1234", cert: "0a" }),
  JSON.stringify({ url: "javascript:alert(1)", code: "1234" }),
  JSON.stringify({ url: "file:///tmp/pair", code: "1234" }),
  JSON.stringify({ url: "http://user:pass@example.com", code: "1234" }),
  JSON.stringify({ url: "http://:8502", code: "1234" }),
  JSON.stringify({ url: "http://example.com/#fragment", code: "1234" }),
  JSON.stringify({ url: "http://example.com", code: "123" }),
  JSON.stringify({ url: "http://example.com", code: "x".repeat(129) }),
]) assert.equal(parsePairingPayload(raw), null);

console.log("PAIRING OK");
