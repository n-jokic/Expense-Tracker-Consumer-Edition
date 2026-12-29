# Expense Tracker — phone app

Offline-first companion of the PC app, built with Expo SDK 57 / React Native.
It keeps an encrypted copy of the ledger on the phone, and syncs with the PC on
the same network. It has five tabs: Home, Activity, Plan, Wealth and Insights.
The gear at the top right opens Settings (sync and security).

**State:** experimental. The shared core and the sync client have automatic
tests. On 2026-12-28 the owner reported that pairing and sync over HTTPS work on a
physical Android phone, and that the redesigned app works there. Later changes and
the full phone test (offline edits, restart, lock, conflicts, deletions) are not
checked on a phone yet (NJO-18). The exact list is in
[IMPLEMENTATION_STATUS.md](../IMPLEMENTATION_STATUS.md#android-phone-what-was-checked).
No test on an iPhone is recorded. Active tasks are in Linear; the sync evidence is in
[sync-transport.md](./sync-transport.md).

## Layout

- `app/` — screens and tabs (Expo Router).
- `src/` — storage, pairing and sync client. `sqliteStore.ts` holds the ledger
  in `expo-sqlite` with SQLCipher. The key and the pairing token are in
  `expo-secure-store`.
- `core/` — TypeScript copy of the money, period and sync rules of the PC, with
  no dependencies. It is tested against `../protocol/golden/`, which the scripts
  in `../tools/` create from the Python code.

## Run the tests (no phone needed)

```
npm ci
npm run test
```

This checks the types and runs the core tests. Use Node 26.7.0 as CI does: with
Node 22 one result differs in the last digit. The output shows the number of
passed tests, and one `PARITY OK` line for each golden file.

## Run the app

The app needs a **development build**. Expo Go cannot run it, because it does
not contain SQLCipher. Install Android Studio (or Xcode on a Mac) first, and
connect a phone or start an emulator:

```
npm ci
npm run android
```

This makes a debug build. Build it again after an update that changes
`modules/`: Expo Go and an older build do not have the HTTPS sync. `npm run ios`
builds for an iPhone, which can sync only over plain HTTP (see below). When the build is installed, `npm start`
starts only the development server.

## Pair with the PC

1. Start the PC app, so that the sync API runs on port 8502. The phone must be
   in the same network.
2. In the PC app, open Settings, then Sync, and create a pairing code.
3. In the phone app, tap the gear (Settings), scan the QR code and tap Pair with this PC.
   Then tap Pull from PC to copy your entries.

The sync uses HTTPS. The QR code holds the certificate fingerprint of the PC,
and the phone accepts no other certificate, so an address typed by hand is not
enough. A phone paired with an older version must be paired again. For an
iPhone, or a phone build that is not updated yet, set `EXPENSE_TRACKER_TLS=0` on
the PC: then the sync uses plain HTTP. The rules and the reason
are in [sync-transport.md](./sync-transport.md).
