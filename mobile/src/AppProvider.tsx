import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as LocalAuthentication from "expo-local-authentication";
import { AppState } from "react-native";

import type { Account, Expense, Holding, Income, LocalStore, Loan, RecurringBill, SavingsEntry, TermAccount } from "./store";
import { openDevicePersistence } from "./devicePersistence";
import { saveChange, saveNewEntry, saveOutbox } from "./entrySave";
import type { TransactionalDatabase } from "./sqliteStore";
import type { EntryDraft } from "./entryDraft";
import { makeBootstrapStore, makeDraftStore, makeSyncStateStore, type KV } from "./persist";
import { Outbox } from "../core/src/outbox";
import { type BootstrapJson, type ChangeInput, type RejectedEntry, type SyncSnapshot } from "../core/src/sync";
import { applySnapshotRows, type Trip } from "../core/src/merge";
import { correctedEstimates } from "../core/src/conversion";
import { completeSnapshotPages, getBootstrap, listConflicts, pair, pullAll, pushChanges, resolveConflict, setPinnedRequest, type ConflictJson } from "./syncClient";
import { pinnedRequest } from "./pinnedHttp";
import { afterFailure, AppLocked, NO_PROBLEM } from "./syncProblem";
import { MAX_CHANGES, syncResult } from "./syncText";

setPinnedRequest(pinnedRequest);

export const BIOMETRIC_LOCK_KEY = "security.biometric_lock.v1";
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const authenticate = () => LocalAuthentication.authenticateAsync({
  promptMessage: "Unlock Expense Tracker", cancelLabel: "Cancel",
  fallbackLabel: "Use device passcode", disableDeviceFallback: false,
  biometricsSecurityLevel: "strong",
});

export type UnlockState = "checking" | "locked" | "unlocked";
export type AppProviderValue = {
  store: LocalStore | null;
  account: Account | null;
  expenses: Expense[];
  incomes: Income[];
  savings: SavingsEntry[];
  accounts: TermAccount[];
  loans: Loan[];
  holdings: Holding[];
  recurring: RecurringBill[];
  trips: Trip[];
  loading: boolean;
  startupError: string | null;
  error: string | null;
  locked: boolean;
  unlockState: UnlockState;
  biometricAvailable: boolean;
  biometricEnabled: boolean;
  syncUrl: string;
  syncCode: string;
  setSyncUrl: (value: string) => void;
  setSyncCode: (value: string) => void;
  syncToken: string | null;
  bootstrap: BootstrapJson | null;
  syncBusy: boolean;
  lastSyncAt: string | null;
  /** Changes that wait for the next sync, in the order of the queue. */
  pending: ChangeInput[];
  conflicts: ConflictJson[];
  /** Entries that the PC refused at the last push. They stay queued until the user corrects them. */
  rejected: RejectedEntry[];
  syncError: string | null;
  /** The last automatic sync could not connect to the PC. */
  syncUnreachable: boolean;
  syncInfo: string | null;
  pullInfo: string | null;
  refreshLedger: () => Promise<void>;
  retryUnlock: () => Promise<boolean>;
  toggleBiometric: (enabled?: boolean) => Promise<boolean>;
  createAccount: (name: string) => Promise<Account | null>;
  /** Stores a new entry and queues it for the PC. Rejects if nothing was saved. */
  saveNew: (table: string, id: string, fields: Record<string, unknown>, write: (store: LocalStore) => Promise<void>) => Promise<void>;
  /** The same for an edit or a deletion of a stored entry. */
  saveChange: AppProviderValue["saveNew"];
  /** The new ids that syncs gave to stored entries since the app started, by "table:old id". */
  newIds: Record<string, string>;
  /** The expense draft that waits for an exchange rate. It survives a restart. */
  loadDraft: () => Promise<EntryDraft | null>;
  keepDraft: (draft: EntryDraft | null) => Promise<void>;
  pair: () => Promise<void>;
  /** Sends the queued changes, then gets the changes of the PC. */
  sync: () => Promise<void>;
  /** `conflict` is the one on the card, so that the PC knows which values the user saw. */
  resolveConflict: (conflict: ConflictJson, choice: "device" | "server") => Promise<void>;
};

const AppContext = createContext<AppProviderValue | null>(null);

export function useApp(): AppProviderValue {
  const value = useContext(AppContext);
  if (!value) throw new Error("useApp must be used inside AppProvider");
  return value;
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [store, setStore] = useState<LocalStore | null>(null);
  const [deviceKV, setDeviceKV] = useState<KV | null>(null);
  const dbRef = useRef<TransactionalDatabase | null>(null);
  const syncStoreRef = useRef<ReturnType<typeof makeSyncStateStore> | null>(null);
  const bootstrapStoreRef = useRef<ReturnType<typeof makeBootstrapStore> | null>(null);
  const outboxRef = useRef(new Outbox());
  const cursorRef = useRef<string | null>(null);
  const syncBusyRef = useRef(false);
  const unlockSyncDue = useRef(true);
  const [account, setAccount] = useState<Account | null>(null);
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [incomes, setIncomes] = useState<Income[]>([]);
  const [savings, setSavings] = useState<SavingsEntry[]>([]);
  const [accounts, setAccounts] = useState<TermAccount[]>([]);
  const [loans, setLoans] = useState<Loan[]>([]);
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [recurring, setRecurring] = useState<RecurringBill[]>([]);
  const [trips, setTrips] = useState<Trip[]>([]);
  const [newIds, setNewIds] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [startupError, setStartupError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [unlockState, setUnlockState] = useState<UnlockState>("checking");
  const unlockStateRef = useRef<UnlockState>("checking");
  unlockStateRef.current = unlockState;
  const [biometricAvailable, setBiometricAvailable] = useState(false);
  const [biometricEnabled, setBiometricEnabled] = useState(false);
  const [syncUrl, setSyncUrl] = useState("");
  const [syncCode, setSyncCode] = useState("");
  const [syncToken, setSyncToken] = useState<string | null>(null);
  const [bootstrap, setBootstrap] = useState<BootstrapJson | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [lastSyncAt, setLastSyncAt] = useState<string | null>(null);
  const [pending, setPending] = useState<ChangeInput[]>([]);
  const [conflicts, setConflicts] = useState<ConflictJson[]>([]);
  const [rejected, setRejected] = useState<RejectedEntry[]>([]);
  const [syncProblem, setSyncProblem] = useState(NO_PROBLEM);
  const [syncInfo, setSyncInfo] = useState<string | null>(null);
  const [pullInfo, setPullInfo] = useState<string | null>(null);

  const clearSensitiveState = useCallback(() => {
    setAccount(null); setExpenses([]); setIncomes([]); setSavings([]);
    setAccounts([]); setLoans([]); setHoldings([]); setRecurring([]); setTrips([]); setBootstrap(null);
    setConflicts([]); setRejected([]); setSyncInfo(null); setPullInfo(null);
  }, []);

  const refreshLedger = useCallback(async () => {
    if (!store || unlockStateRef.current !== "unlocked") return;
    try {
      const [e, i, s, a, l, h, r, t] = await Promise.all([
        store.listExpenses(), store.listIncomes(), store.listSavings(),
        store.listAccounts(), store.listLoans(), store.listHoldings(), store.listRecurring(), store.listTrips(),
      ]);
      if (unlockStateRef.current !== "unlocked") return;
      setExpenses(e); setIncomes(i); setSavings(s); setAccounts(a); setLoans(l); setHoldings(h); setRecurring(r); setTrips(t);
      setError(null);
    } catch (e) { setError(message(e)); }
  }, [store]);

  useEffect(() => {
    let active = true;
    openDevicePersistence().then(async ({ store: opened, kv, db }) => {
      if (!active) return;
      dbRef.current = db;
      syncStoreRef.current = makeSyncStateStore(kv); bootstrapStoreRef.current = makeBootstrapStore(kv); setDeviceKV(kv); setStore(opened);
      const savedSync = await syncStoreRef.current.load();
      if (!active) return;
      outboxRef.current = savedSync.outbox; cursorRef.current = savedSync.cursor; setPending(savedSync.outbox.toJSON());
      if (savedSync.token) setSyncToken(savedSync.token);
      if (savedSync.token && savedSync.lastSuccessAt) setLastSyncAt(savedSync.lastSuccessAt);
      if (savedSync.url) setSyncUrl(savedSync.url);
      const enabled = (await kv.get(BIOMETRIC_LOCK_KEY)) === "1";
      const available = await LocalAuthentication.hasHardwareAsync() && await LocalAuthentication.isEnrolledAsync();
      if (enabled && !available) { await kv.set(BIOMETRIC_LOCK_KEY, "0"); setBiometricEnabled(false); }
      else setBiometricEnabled(enabled);
      setBiometricAvailable(available);
      if (enabled && available) {
        const result = await authenticate();
        setUnlockState(result.success ? "unlocked" : "locked");
      } else setUnlockState("unlocked");
      setLoading(false);
    }).catch((e) => { if (active) { setStartupError(message(e)); setLoading(false); setUnlockState("locked"); } });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (unlockState !== "unlocked") clearSensitiveState();
    else void refreshLedger();
  }, [clearSensitiveState, refreshLedger, unlockState]);

  useEffect(() => {
    if (unlockState !== "unlocked" || !store || !bootstrapStoreRef.current) return;
    let active = true;
    Promise.all([store.getAccount(), bootstrapStoreRef.current.load(), syncStoreRef.current?.loadConflicts()]).then(([savedAccount, savedBootstrap, savedConflicts]) => {
      if (!active || unlockStateRef.current !== "unlocked") return;
      setAccount(savedAccount);
      if (syncToken && savedBootstrap) setBootstrap(savedBootstrap);
      setConflicts(syncToken && savedConflicts ? savedConflicts : []);
    }).catch((error) => { if (active) setError(message(error)); });
    return () => { active = false; };
  }, [store, syncToken, unlockState]);

  const retryUnlock = useCallback(async () => {
    try { const result = await authenticate(); if (result.success) setUnlockState("unlocked"); return result.success; }
    catch (e) { setError(message(e)); return false; }
  }, []);

  const toggleBiometric = useCallback(async (enabled = !biometricEnabled) => {
    if (!deviceKV || !biometricAvailable) return false;
    try {
      if (enabled && !(await authenticate()).success) return false;
      await deviceKV.set(BIOMETRIC_LOCK_KEY, enabled ? "1" : "0"); setBiometricEnabled(enabled); return true;
    } catch (e) { setError(message(e)); return false; }
  }, [biometricAvailable, biometricEnabled, deviceKV]);

  const createAccount = useCallback(async (name: string) => {
    if (!store || unlockStateRef.current !== "unlocked" || !name.trim()) return null;
    try { const next = { id: String(Date.now()), name: name.trim() }; await store.putAccount(next); setAccount(next); return next; }
    catch (e) { setError(message(e)); return null; }
  }, [store]);

  const saveNew = useCallback<AppProviderValue["saveNew"]>(async (table, id, fields, write) => {
    if (!dbRef.current || unlockStateRef.current !== "unlocked") throw new Error("The app is locked");
    await saveNewEntry(dbRef.current, outboxRef.current, cursorRef.current, table, id, fields, write);
    setPending(outboxRef.current.toJSON());
  }, []);

  const saveStored = useCallback<AppProviderValue["saveChange"]>(async (table, id, fields, write) => {
    if (!dbRef.current || unlockStateRef.current !== "unlocked") throw new Error("The app is locked");
    await saveChange(dbRef.current, outboxRef.current, cursorRef.current, table, id, fields, write);
    setPending(outboxRef.current.toJSON());
    setRejected((current) => current.filter((entry) => entry.table !== table || entry.id !== id));
  }, []);

  const loadDraft = useCallback(async () => deviceKV ? makeDraftStore(deviceKV).load() : null, [deviceKV]);
  const keepDraft = useCallback(async (draft: EntryDraft | null) => {
    try { if (deviceKV) await makeDraftStore(deviceKV).save(draft); }
    catch (e) { setError(message(e)); }
  }, [deviceKV]);

  const rememberBootstrap = useCallback(async (value: BootstrapJson) => {
    await bootstrapStoreRef.current?.save(value);
    if (unlockStateRef.current !== "unlocked") return;
    setBootstrap(value);
  }, []);

  const runSync = useCallback(async (action: () => Promise<void>, automatic = false) => {
    if (syncBusyRef.current) return;
    syncBusyRef.current = true;
    setSyncBusy(true);
    if (!automatic) setSyncProblem(NO_PROBLEM);
    setSyncInfo(null);
    setPullInfo(null);
    try {
      await action();
      if (unlockStateRef.current !== "unlocked") throw new AppLocked();
      const completedAt = new Date().toISOString();
      await syncStoreRef.current?.saveLastSuccess(completedAt);
      setLastSyncAt(completedAt);
      setSyncProblem(NO_PROBLEM);
    } catch (e) {
      setSyncProblem((before) => afterFailure(before, e, automatic));
    } finally {
      syncBusyRef.current = false;
      setSyncBusy(false);
    }
  }, []);

  const pairAction = useCallback(async () => {
    if (unlockStateRef.current !== "unlocked" || !syncUrl.trim() || !syncCode.trim() || syncBusyRef.current) return;
    syncBusyRef.current = true;
    setSyncBusy(true);
    try { setSyncProblem(NO_PROBLEM); setPullInfo(null); const result = await pair(syncUrl, syncCode); const b = await getBootstrap(syncUrl, result.token); await rememberBootstrap(b); await syncStoreRef.current?.saveToken(syncUrl.trim(), result.token); cursorRef.current = null; if (unlockStateRef.current !== "unlocked") return; setSyncToken(result.token); setSyncCode(""); setSyncInfo("Paired with the PC. Tap Sync now to copy your entries."); }
    catch (e) { setSyncProblem(afterFailure(NO_PROBLEM, e, false)); }
    finally { syncBusyRef.current = false; setSyncBusy(false); }
  }, [rememberBootstrap, syncCode, syncUrl]);

  const applySnapshot = useCallback(async (snapshot: Record<string, unknown>, newIdMap: Array<{ table: string; from: string; to: string }>, preserve: ChangeInput[], complete: boolean) => {
    // Throw, so that the cursor of a snapshot that was not stored is not saved.
    if (!store || unlockStateRef.current !== "unlocked") throw new AppLocked();
    for (const m of newIdMap) await store.remapSyncedId(m.table as Parameters<LocalStore["remapSyncedId"]>[0], m.from, m.to);
    if (newIdMap.length) setNewIds((current) => ({ ...current, ...Object.fromEntries(newIdMap.map((m) => [`${m.table}:${m.from}`, m.to])) }));
    await applySnapshotRows(store, snapshot as SyncSnapshot, preserve);
    if (complete) await store.settleExpenseDetails();
    await refreshLedger();
  }, [refreshLedger, store]);

  /** The cursor to sync from. null asks for everything: at the first sync, and
   *  once after an app update that added a table, or fields the stored expenses do not have. The
   *  original amount is unknown only for an expense that is not in EUR. */
  const syncFrom = useCallback(async () => {
    if (await syncStoreRef.current?.needsCompleteSync()) return null;
    const rows = await store?.listExpenses() ?? [];
    return rows.some((row) => row.notes == null || row.amount == null || row.recTemplateId == null) ? null : cursorRef.current;
  }, [store]);

  const rememberCursor = useCallback(async (cursor: string | null) => {
    if (!cursor) return; // an older PC app sends no cursor
    await syncStoreRef.current?.saveCursor(cursor);
    cursorRef.current = cursor;
  }, []);

  const rememberConflicts = useCallback(async (open: ConflictJson[]) => {
    await syncStoreRef.current?.saveConflicts(open);
    if (unlockStateRef.current === "unlocked") setConflicts(open);
  }, []);

  /** Sends the queue and gets the changes and the open conflicts of the PC. Returns the text about it. */
  const send = useCallback(async (token: string) => {
    const from = await syncFrom(); const drained = outboxRef.current.drain(MAX_CHANGES); const result = await pushChanges(syncUrl, token, drained, from); const complete = await completeSnapshotPages(syncUrl, token, result); await applySnapshot(complete.snapshot, complete.newIdMap, outboxRef.current.pendingAfter(drained, result.newIdMap), from === null); await rememberBootstrap(await getBootstrap(syncUrl, token)); if (unlockStateRef.current !== "unlocked") throw new AppLocked(); outboxRef.current.ack(result.appliedEntries, drained, result.newIdMap, complete.cursor, result.conflictEntries); setPending(outboxRef.current.toJSON()); setRejected(result.failedEntries); if (dbRef.current) await saveOutbox(dbRef.current, outboxRef.current); await rememberCursor(complete.cursor);
    let open = result.conflicts; let info = "";
    try { const list = await listConflicts(syncUrl, token); await rememberConflicts(list); open = list.length; }
    finally {
      info = [syncResult(result.applied, open, result.failed), correctedEstimates(drained, result.appliedEntries, result.newIdMap, complete.snapshot as SyncSnapshot)].filter(Boolean).join(" ");
      if (unlockStateRef.current === "unlocked") setPullInfo(info);
    }
    return info;
  }, [applySnapshot, rememberBootstrap, rememberConflicts, rememberCursor, syncFrom, syncUrl]);

  /** Gets the changes and the open conflicts of the PC, and returns the text about it. */
  const receive = useCallback(async (token: string) => {
    const from = await syncFrom(); const result = await pullAll(syncUrl, token, from);
    await applySnapshot(result.snapshot, result.newIdMap, outboxRef.current.pendingAfter([]), from === null);
    await rememberBootstrap(await getBootstrap(syncUrl, token)); await rememberCursor(result.cursor);
    const open = await listConflicts(syncUrl, token); await rememberConflicts(open);
    return syncResult(0, open.length, 0);
  }, [applySnapshot, rememberBootstrap, rememberConflicts, rememberCursor, syncFrom, syncUrl]);

  /** Queued edits go first, so that one sync both sends and receives, and so that the
   *  PC checks a waiting edit before the cursor passes its own change of that entry. */
  const exchange = useCallback((token: string) => outboxRef.current.size > 0 ? send(token) : receive(token), [receive, send]);

  const pull = useCallback(async (automatic: boolean) => {
    if (unlockStateRef.current !== "unlocked" || !syncToken || !syncUrl.trim()) return;
    await runSync(async () => { const info = await exchange(syncToken); if (unlockStateRef.current === "unlocked") setPullInfo(info); }, automatic);
  }, [exchange, runSync, syncToken, syncUrl]);

  const syncNow = useCallback(() => pull(false), [pull]);

  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) => {
      if (state !== "active") {
        if (biometricEnabled) setUnlockState("locked");
        return;
      }
      if (!syncToken || unlockStateRef.current !== "unlocked") return;
      void pull(true);
    });
    return () => subscription.remove();
  }, [biometricEnabled, pull, syncToken]);

  // An app start and an unlock also sync, once. If a sync from before the lock still
  // runs, the new one starts when that one ends.
  useEffect(() => {
    if (unlockState !== "unlocked") { unlockSyncDue.current = true; return; }
    if (!unlockSyncDue.current || syncBusy) return;
    unlockSyncDue.current = false;
    void pull(true);
  }, [pull, syncBusy, unlockState]);

  const resolve = useCallback(async (conflict: ConflictJson, choice: "device" | "server") => {
    if (unlockStateRef.current !== "unlocked" || !syncToken || !syncUrl.trim()) return;
    // The sync is a part of the choice: an edit of the old version on this phone would
    // be a new conflict.
    await runSync(async () => {
      const { resolved, changed } = await resolveConflict(syncUrl, syncToken, conflict, choice);
      const saved = resolved ? "Your choice is saved on the PC."
        : changed ? "The PC changed this entry again, so nothing was saved. Check its new values and choose again."
        : "This choice was already made on the PC, so nothing was changed.";
      // A changed conflict stays open. The sync gets its new values.
      if (!changed) await rememberConflicts((await syncStoreRef.current?.loadConflicts() ?? []).filter(({ id }) => id !== conflict.id));
      let info = "Sync again to show it on this phone.";
      try { info = await exchange(syncToken); }
      finally { if (unlockStateRef.current === "unlocked") setPullInfo(`${saved} ${info}`); }
    });
  }, [exchange, rememberConflicts, runSync, syncToken, syncUrl]);

  const value = useMemo<AppProviderValue>(() => {
    const exposed = unlockState === "unlocked";
    return {
      store: exposed ? store : null, account: exposed ? account : null,
      expenses: exposed ? expenses : [], incomes: exposed ? incomes : [], savings: exposed ? savings : [],
      accounts: exposed ? accounts : [], loans: exposed ? loans : [], holdings: exposed ? holdings : [],
      recurring: exposed ? recurring : [], trips: exposed ? trips : [], newIds,
      loading, startupError, error, locked: unlockState === "locked", unlockState, biometricAvailable, biometricEnabled,
      syncUrl, syncCode, setSyncUrl, setSyncCode, syncToken: exposed ? syncToken : null,
      bootstrap: exposed ? bootstrap : null, syncBusy, lastSyncAt,
      pending: exposed ? pending : [], conflicts: exposed ? conflicts : [], rejected: exposed ? rejected : [], syncError: syncProblem.error, syncUnreachable: syncProblem.unreachable, syncInfo: exposed ? syncInfo : null,
      pullInfo: exposed ? pullInfo : null, refreshLedger, retryUnlock, toggleBiometric, createAccount, saveNew, saveChange: saveStored, loadDraft, keepDraft,
      pair: pairAction, sync: syncNow, resolveConflict: resolve,
    };
  }, [account, accounts, biometricAvailable, biometricEnabled, bootstrap, conflicts, createAccount, error, expenses, holdings, incomes, keepDraft, lastSyncAt, loadDraft, loading, loans, newIds, pairAction, pending, pullInfo, recurring, refreshLedger, rejected, resolve, retryUnlock, saveNew, saveStored, savings, startupError, store, syncBusy, syncCode, syncInfo, syncNow, syncProblem, syncToken, syncUrl, toggleBiometric, trips, unlockState]);
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
