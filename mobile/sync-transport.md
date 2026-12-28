# Sync transport policy (Sync v4)

Status: **normative** for the phone client and the desktop API.

## Rules

| Environment | Transport | Notes |
|---|---|---|
| Same LAN as the PC | Plain `http://<lan-ip>:8502` | Default. The QR payload advertises exactly this URL. |
| Off-LAN | **Tailscale** (recommended) or TLS | Tailscale gives an encrypted private IP — keep plain HTTP inside it. |
| Public exposure | Not supported | Never port-forward 8502 raw to the internet. |

## TLS / certificate pinning trade-offs

- The API can serve TLS itself: set `EXPENSE_TRACKER_TLS=1` and drop a
  self-signed `cert.pem`/`key.pem` into `<data>/certs/`. A self-signed cert
  is invisible to public CAs. The current Expo client intentionally rejects
  that URL because it has no native trust-on-first-use or certificate-pinning
  module; use trusted LAN HTTP or Tailscale for the phone until that module is
  added. The desktop launcher can still use the self-signed certificate.
- CA-signed certificates (e.g. via a public hostname) remove pinning work but
  require DNS + renewal discipline on the PC side — deliberately out of scope
  for a consumer product whose sync is LAN-first.
- The bearer token is SHA-256-hashed at rest server-side and expires after
  90 days (refreshed by use); all payloads are capped (500 changes / call,
  5 000 rows / table). See `tests/test_api.py` for enforced guarantees.

## Client behavior (normative)

1. The phone stores the paired URL verbatim and never upgrades http→https
   on its own; scheme changes are an explicit user action.
2. HTTPS sync URLs are rejected with a clear message until native certificate
   trust/pinning is available — silent fallback
   to plain HTTP off-LAN is forbidden.
3. The bootstrap `protocol_version` must be exactly `4`; missing or mismatched
   versions abort pairing with a clear error.
4. Every request carries `schema_version`; a `426` response means the PC app
   must be updated (or the phone app, if `required < received`).
5. The last page of each sync response carries a `cursor`. The phone stores it
   only after it has stored the snapshot, and sends it as `since` in the next
   request. After a lost response the phone still sends the older cursor, so
   the PC sends the same rows again. A phone without a stored cursor (new
   pairing) sends `1970-01-01T00:00:00` and receives everything.
6. Each queued edit keeps `base`: the cursor the phone had stored when the
   user made the edit. The PC records a conflict if the row changed after
   `base` and the values differ, also when the edit is sent in a later batch
   (more than 500 queued edits). `since` and `base` are never trusted beyond
   the cursor the PC issued.
7. `cursor`, `since` and `base` are additive in protocol 4. An older phone
   sends no `base` and `since: null`: the PC uses the cursor it issued, as
   before. An older PC ignores them and returns no `cursor`.
8. If a response is lost and the user edits the same existing row again before
   the next sync, the PC records a conflict. It cannot tell the phone's first
   edit from a PC edit. Both versions are kept for the user to choose.
