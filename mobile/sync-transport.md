# Sync transport policy (Sync v4)

Status: **normative** for the phone client and the desktop API.

## Rules

| Environment | Transport | Notes |
|---|---|---|
| Same LAN as the PC | `https://<lan-ip>:8502`, pinned certificate | Default. The QR payload holds this URL and the certificate fingerprint. |
| Off-LAN | **Tailscale** | Same URL with the Tailscale address of the PC and the same fingerprint. |
| `EXPENSE_TRACKER_TLS=0` on the PC | Plain `http://<lan-ip>:8502` | Only for a trusted network. Needed for a phone build without the native module (iPhone). |
| Public exposure | Not supported | Never port-forward 8502 raw to the internet. |

## TLS / certificate pinning

- The PC creates a self-signed `cert.pem`/`key.pem` in `<data>/certs/` once
  and uses it for every start.
- The pairing payload is `{"url", "code", "cert"}`. `cert` is the SHA-256 of
  the certificate (DER) as 64 hex digits. The phone stores it with the
  address as `https://<host>:8502#<cert>`.
- The Android module `mobile/modules/pinned-http/` accepts only a server that
  proves it owns this certificate. It does not check issuer, host name or
  dates: the fingerprint is stricter than all three, and the PC keeps the
  certificate when its address changes. React Native's `fetch` cannot do this.
- A new certificate (new data folder, deleted `certs/`) stops the sync before
  a token is sent. The user must pair again.
- A phone that was paired over plain HTTP sent its token in plain text. Over
  HTTPS the PC refuses that token with 401, and the user must pair again. A
  phone paired before this rule existed counts as such a phone.
- The module exists only for Android. Another build refuses HTTPS addresses.
- `EXPENSE_TRACKER_TLS=0` turns HTTPS off.
- CA-signed certificates (e.g. via a public hostname) remove pinning work but
  require DNS + renewal discipline on the PC side — deliberately out of scope
  for a consumer product whose sync is LAN-first.
- The bearer token is SHA-256-hashed at rest server-side and expires after
  90 days (refreshed by use); all payloads are capped (500 changes and 10 MB / call,
  5 000 rows / table). See `tests/test_api.py` for enforced guarantees.

## Client behavior (normative)

1. The phone stores the paired URL verbatim and never upgrades http→https
   on its own; scheme changes are an explicit user action.
2. HTTPS sync URLs work only with the certificate fingerprint from the QR
   code. Without it, or with another certificate, the phone sends nothing and
   shows a clear message. A silent fallback to plain HTTP is forbidden.
3. The bootstrap `protocol_version` must be exactly `4`; missing or mismatched
   versions abort pairing with a clear error.
4. Every request carries `schema_version`; a `426` response means the PC app
   must be updated (or the phone app, if `required < received`).
5. The last page of each sync response carries a `cursor`. The phone stores it
   only after it has stored the snapshot, and sends it as `since` in the next
   request. After a lost response the phone still sends the older cursor, so
   the PC sends the same rows again. A phone without a stored cursor, and
   the first sync of a new pairing (27), sends `1970-01-01T00:00:00` and receives everything.
   The PC sets the cursor only when no other write is open, so an edit that is
   being saved during the sync is part of the response. An edit can also wait
   for the database lock after it got its timestamp, so rows changed up to 10 s
   before the cursor are sent again. The conflict check in 6 uses the exact
   cursor.
6. Each queued edit keeps `base`: the cursor the phone had stored when the
   user made the edit. The PC records a conflict if the row changed after
   `base` and the values differ, also when the edit is sent in a later batch
   (more than 500 queued edits). `since` and `base` are never trusted beyond
   the cursor the PC issued. An edit without a `base` is described in 27.
7. `cursor`, `since` and `base` are additive in protocol 4. An older phone
   sends no `base` and `since: null`: the PC uses the cursor it issued, as
   before. An older PC ignores them and returns no `cursor`.
8. If a response is lost and the user edits the same existing row again before
   the next sync, the PC records a conflict. It cannot tell the phone's first
   edit from a PC edit. Both versions are kept for the user to choose.
9. The category of an expense comes from the PC's list
   (`bootstrap.taxonomy.categories`). It is free text only before the first pairing.
10. The category budgets come with every sync in `bootstrap.budgets`, as the
   PC's full list. The phone only reads them; they change on the PC. An older PC
   sends no list. The phone then counts no category budget, and Plan says that the
   PC app is too old, which is not the same as an empty list. An older phone ignores
   the list.
11. An entry that the PC rejects stays queued. The app shows it with the reason
   until the user corrects it.
12. A new entry and its queued change are stored in one database transaction, and
   a sync can send the change only after the commit. If the save fails, the PC gets
   nothing, so a second try cannot create a second entry.
13. The phone stores the notes and the subcategory of an expense since NJO-96. For a
   row from before that, both are unknown (`NULL`), which is not the same as empty.
   The phone never sends an unknown value. While such a row exists, the phone sends
   `since: 1970-01-01T00:00:00` to get everything once; queued edits keep their
   `base`, so the conflict check does not change. What is still unknown after a
   complete snapshot is not on the PC, and becomes empty.
14. A changed subcategory is sent with its category, because the PC clears the
   subcategory when only the category arrives.
15. The phone stores the original amount and currency of an expense since NJO-102. An
   edit of either sends `amount`, `currency` and `amount_eur` together. `amount_eur` is
   the estimate of the phone; the PC calculates it again with its own rate. An edit of
   another field sends none of the three, so the EUR value stays. Since NJO-138 the PC
   uses the rate of the day of the expense, and also calculates again when only `date`
   or `currency` changes. Without a rate for that day it uses its latest rate and adds
   `"latest_rate": true` to the `applied` entry; an older phone ignores this.
16. For an expense from before that, not in EUR, the original amount is unknown (`NULL`).
   It is not sent and cannot be edited, and the phone asks for everything as in 13.
17. If the phone has no rate for the currency, it saves and queues nothing. It never
   guesses a rate.
18. When a change repeats the amount, the currency and the day that the PC already has, the PC
   keeps the stored `amount_eur`. So a retry after a rate change gives no new value and
   no conflict. A PC version before NJO-102 can record a conflict in this case.
19. At the end of every sync the phone gets the open conflicts
   (`GET /api/v2/conflicts?resolved=false`, at most 100) and stores the list. It shows
   the stored list after a restart or a lock. A new pairing clears it, because the ids
   belong to the PC. After a choice the phone does a normal sync at once: the queue
   first, because the cursor must not pass a PC change of an entry whose edit still
   waits. A choice that was already made on the PC changes nothing there.
20. The phone stores the recurring bills of the PC since NJO-105, only for reading: it
   never sends one. The PC sends all of them in every sync, with a delete marker for a
   deleted one. The phone also stores `rec_template_id` and `recurring` of an expense, to
   know which bills are logged, and never sends them. For an expense from before that the
   link is unknown (`NULL`), and the phone asks for everything once, as in 13. Since
   NJO-181 it also stores the `notes` of a bill, to know which one is only an average.
21. The phone stores the trips of the PC since NJO-108, only for reading: it never sends
   one, so all fields of a trip stay as they are on the PC. A trip has only `deleted_at`.
   When it arrives, the phone removes the trip and clears `trip_id` of its expenses, as the
   PC does; a link to a trip that the phone does not have counts as no link. The PC sends a
   trip again only when it changes. So the app update sets `sync.v3.complete`, and the next
   sync asks for everything once. The stored cursor stays, because it is the `base` of
   edits that are queued before that sync.
22. Since NJO-130 the PC refuses a change of the money or the day of a savings entry that
   another part of the PC app wrote, any change of such an income entry, and the deletion
   of both. The change is recorded as a conflict and leaves the queue, and the same
   response sends the row again, because the phone already shows its own version. Only
   the version of the PC can be kept. Since NJO-158 the refusal does not change `updated_at`,
   so a waiting edit on another phone gives no conflict. The phone stores the owner (`managed_by`), makes
   these fields read-only, and asks for everything once after the update, as in 13.
23. Since NJO-123 the response that reports a conflict also holds the PC's row of that
   entry when the row did not change after `since`. A row that changes again during the
   sync comes with the next one, as usual. An edit can wait while the
   cursor passes the PC change of its entry: it is after the first 500, or it was made
   during that sync. The phone then shows its own version on top of the PC's. When the
   edit becomes a conflict, the phone gets the PC's version back, so "Keep PC" leaves
   both the same. `updated_at` does not change, so another phone notices nothing. A
   conflict that an older PC version recorded does not send the row again.
24. Since NJO-160 "Keep mine" calculates the EUR value of a sent amount like an edit
   without a conflict: an amount that came without a currency is in the currency that the
   entry has on the PC, with the latest rate, or for an expense the rate of its day.
   Before, such an amount counted as euros, except for expenses. An edit on the phone
   always sends an amount with its currency.

25. Since NJO-156 an entry that was deleted on the PC also leaves the phone when an edit of
   it waited on the phone and has the same values as the PC. The PC accepts that edit without
   a conflict, and the response holds the deleted row again, as in 23. An edit that gives
   another value to a field of a deleted entry is a conflict, also if its `base` is newer
   than the deletion (not for dashboards). An entry that stayed on a phone before that leaves it with the next edit, or
   with a new pairing.

26. Since NJO-159 the list of open conflicts holds the PC's row as it is now, not as it was
   at the conflict, and a `revision` for each conflict. "Keep mine" sends the `revision` of
   the card as `If-Match`. If the entry changed on the PC after the user saw the card, the PC
   answers `409 CONFLICT_CHANGED` and writes nothing; the phone then syncs, which brings the
   new values to the card. "Keep PC" is never refused, because it keeps the newest version.
   An older phone sends no `If-Match`: the PC refuses "Keep mine" if the entry changed after
   the last sync of that phone, and the phone shows the reason. An older PC sends no
   `revision` and checks nothing, as before. An amount with a value in EUR that came without a
   currency (24) is in the currency that the entry had at the conflict, also if the PC
   changes it while the card is open.

27. A phone that is paired again already has entries. Since NJO-157 it keeps its last cursor as
   the `base` of new edits, and its first sync sends `since: 1970-01-01T00:00:00` with the mark
   from 21, to get everything. A `base` from before the pairing can be from another PC with a
   copy of the data. So the PC takes a `base` only if it gave exactly this cursor to a phone of
   the user that is still paired. Since NJO-171 it keeps the last 200 cursors of each phone for
   that; before, it compared times, which can be wrong for a phone that moves between two PCs.
   Every other `base` counts as missing, except one equal to the entry's `updated_at` (29). A
   `since` that this PC did not give means that the phone can show the rows of another PC, so
   the PC sends every row again (one with a time in the future when that time is over). After the restore of a backup the PC does not know the cursors
   that it gave after that backup, and after the update to NJO-171 it knows only the last one of
   each phone. An edit that waits then can give a conflict that is not needed.
   Since NJO-177 the PC removes the cursors that are later than its own time, at the start of
   the app and at each sync. They come from a clock that ran ahead, on the old PC or here before
   it was corrected, and could hide a change that this PC makes now. Since NJO-186 each write to
   the database does this too, in the same transaction. So a change is also sent if the clock of
   this PC is set back while the app runs and the next sync comes only after the old, wrong time.
   An entry that the old PC changed with a time still in the future conflicts with each edit of
   the phone until that time is over, which can be a conflict that is not needed. The same holds
   for a waiting edit after one start of the app, or one write, with a clock far in the past,
   because the PC then removes every cursor.
   A phone app before NJO-157 forgets the cursor at the pairing, and an edit before its first
   sync has no `base`. A request with `since` but a change without `base` means that the phone
   had no cursor, so the PC does not know which version was edited. It then records a conflict
   if the values differ and the entry changed later than its creation, in the first request and
   also after the first 500 edits. This can be a conflict that is not needed, if the phone
   already had the last change; both versions are kept. Before, the PC took the edit without a
   word. For an app without cursors (7) this holds for its first sync; later the PC uses the
   cursor it issued, as before.

28. Since NJO-165 a change of only the currency keeps the amounts of an entry, and the PC
   calculates their EUR values again: 100 USD becomes 100 RSD. If one amount comes with the
   new currency, the other amounts of an income entry or a loan keep their value instead,
   with the rate of today. The same currency again changes nothing. The phone app never sends a
   currency without its amount.

29. An entry that the user edits again during the sync that sends its first part stays queued.
   Since NJO-168 each `applied` entry with status `updated` holds the `base` for that rest: the
   time of the accepted change (or its own `base`, if that is later), so that a later change of
   the PC is a conflict. `null` means that the entry had changed before, with the same values as
   the first part. This happens after a lost response, and the phone still shows the version of
   its old `base`, so it keeps that one. The rest is then a conflict, also if only the lost edit
   of the phone changed the entry (8). For an entry that the phone created with the lost request,
   `base` is one second after the creation, and there is no conflict if the PC did not change it.
   An older phone ignores `base` and uses the new cursor; an older PC sends none, and the phone
   does the same. Two limits stay. An entry with status `created` has no `base`, so a PC change
   of it before the end of the same sync is not seen. After a new pairing, the rest can give a
   conflict although the PC changed nothing, if the old pairing was removed.

30. Since NJO-174 a conflict holds only the fields that the phone sent, with their EUR values.
   When the phone sends an amount of an income entry or a loan in another currency, the PC
   converts the other amounts (28) at "Keep mine", from the newest version of the entry and
   with the latest rates. Before, it converted them at the conflict, so "Keep mine" could
   bring back an old budget, and the same edit sent again after a rate change made a second
   conflict. A conflict that an older PC version recorded still holds the converted amounts.

31. Since NJO-175 a refresh of the market price of a holding does not change the `revision` (26)
   of its conflict, so "Keep mine" is not refused after it, and the new price stays. Any other
   change of the holding still refuses it, and so does a new price if the device sent a price
   itself (the phone app does not).

32. Since NJO-176 the PC answers "Keep mine" with `422 CONFLICT_RESOLVE_INVALID` if it cannot
   write the phone's version, for example because the entry is gone or the choice would restore
   a deleted one. The conflict stays open with the phone's values, the phone shows the reason, and
   "Keep PC" closes it. Before, the answer was `200` with `applied: false`, and the phone said
   that the choice was saved.

33. Since NJO-180 a synced quantity, cost or currency of a holding also changes its saved buys
   (`holding_lots`), each by its share, so that a sale uses the new cost. The dates of the buys
   and the trade list stay. The same cost again keeps its EUR value, also after a rate change.
   The phone app sends these fields only when it adds a holding.

## Unknown fields

The PC database is the hub. An unknown field is one that this PC version has
no meaning for, for example from a later phone version.

- **Storage:** the PC keeps it in `sync_extra_fields`, beside the record, and
  returns it unchanged in every snapshot, tombstone and conflict. It never
  reaches a database column. If a stored name is also a real column, the
  column wins.
- **Merge:** a change replaces only the fields it names. A change of only an
  unknown field also reaches the other devices.
- **Conflict:** unknown fields are compared like known ones. Both sides are
  kept, and "keep device" writes them back.
- **Phone:** the phone does not store fields it does not know. This loses
  nothing, because an edit sends only the fields that the user changed. The
  outbox keeps every queued field unchanged until the PC accepts the change.
- **Rejected, whole change:** protected fields (`id`, `user_id`, `created_at`,
  `updated_at`, `revision`), every column or synced field name of any synced
  table, names that are not `[A-Za-z][A-Za-z0-9_]{0,63}`, values that are not
  valid JSON, more than 8,192 bytes per record, and more than 10 levels.
  Unknown keys inside `definition_json` and `checklist_json` are rejected too.
  The response lists the change in `failed` with the reason. The phone keeps it
  queued and sends it again, so a newer field goes through once the PC app
  knows it.
- **Later versions:** a migration that adds a synced column must copy the
  values stored under that name in `sync_extra_fields`.

## Compatibility matrix

Real requests and responses: `protocol/golden/sync_matrix.json`, recorded from
the API by `tools/sync_matrix_fixtures.py` and replayed by the phone code in
`mobile/core/test/sync.matrix.test.ts`. Server tests:
`tests/test_sync_unknown_fields.py` (U) and `tests/test_sync_cursor.py` (C).

| Case | Result | Evidence |
|---|---|---|
| v3 phone, v3 PC | Not supported. No v3 build exists in this repository, so it cannot be tested. | none |
| v3 phone, v4 PC | `426`, `required 4, received 3`. Nothing is written and the cursor does not move. The queued change goes through after the update. | U, recording |
| v4 phone, v3 PC | Pairing stops at the bootstrap version. A sync gets `426`, `required 3, received 4`. The queue and the cursor are kept. The v3 PC is simulated by its version number. | U, `sync.matrix.test.ts`, `sync.transport.test.ts` |
| v4 phone, v4 PC | Unknown fields make the round trip unchanged on all nine tables. | U, recording |
| Request without a version | Accepted as v4 (older clients). | `tests/test_schema_negotiation.py` |
| Offline | An offline create and its edits stay in one queued entry and survive a restart. Edits from before the first sync do not replace a PC change (27). | C, recording, `edits.test.ts` |
| Conflict | A stale edit is stored once, with both versions. Either choice reaches both phones, also for an edit that waited during a sync (23). "Keep mine" does not replace a PC change that the card did not show (26). | U, C, recording, `tests/test_sync_open_conflict.py` |
| Tombstone | The deletion reaches the other phone and keeps the unknown fields. It also reaches a phone with a waiting edit of the entry (25). | U, C, recording |
| Retry | A lost response is sent again. The repeated change is applied once. An edit made during the retry does not replace a PC change (29). | C, recording, `outbox.test.ts` |
| Duplicate | A repeated create makes no second row; a repeated conflict makes no second conflict. | U, C, recording |
| Convergence | Both phones hold the same rows, and the next sync is empty, apart from the 10 s overlap in 5. | recording |

Not covered here: a physical phone (NJO-18).
