/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network, no PC). Encrypted persistence is the next
 * increment (mobile/plan.md Workstream A).
 */
import React, { useEffect, useRef, useState } from "react";
import {
  Button, KeyboardAvoidingView, Modal, Platform, SafeAreaView, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import {
  Account,
  Expense,
  Holding,
  Income,
  Loan,
  SavingsEntry,
  TermAccount,
  openStore,
} from "./src/store";
import { unallocatedBreakdown } from "./core/src/invariant";
import { getBootstrap, listConflicts, pair, pullAll, pushChanges, resolveConflict,
  type ConflictJson } from "./src/syncClient";
import { planSnapshotMerge } from "./core/src/sync";
import { rowToExpense, rowToHolding, rowToIncome, rowToLoan, rowToSavingsEntry,
  rowToTermAccount } from "./core/src/merge";
import { deletionFields, expenseToFields, incomeToFields, loanToFields,
  savingsEntryToFields, termAccountToFields } from "./core/src/pushmap";
import { Outbox } from "./core/src/outbox";
import { makeSyncStateStore, MemoryKV } from "./src/persist";
import { monthBounds } from "./core/src/periods";
import { expenseSummary } from "./core/src/summary";
import { pyRound } from "./core/src/money";

const store = openStore();

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December",
];

function shiftMonth(iso: string, delta: number): string {
  let [y, m] = iso.split("-").map(Number);
  m += delta;
  if (m < 1) { y -= 1; m = 12; }
  if (m > 12) { y += 1; m = 1; }
  return y + "-" + (m < 10 ? "0" + m : String(m));
}

export default function App() {
  const [account, setAccount] = useState<Account | null>(null);
  const [name, setName] = useState("");
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [incomes, setIncomes] = useState<Income[]>([]);
  const [savings, setSavings] = useState<SavingsEntry[]>([]);
  const [accounts, setAccounts] = useState<TermAccount[]>([]);
  const [loans, setLoans] = useState<Loan[]>([]);
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [mode, setMode] = useState<
    "expense" | "income" | "savings" | "account" | "loan" | "holding"
  >("expense");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [category, setCategory] = useState("");
  const [monthCursor, setMonthCursor] = useState<string | null>(null); // null = current
  const [editing, setEditing] = useState<
    { kind: "expense" | "income" | "savings" | "account" | "loan" | "holding"; id: string } | null
  >(null);
  const [editAmount, setEditAmount] = useState("");
  const [editLabel, setEditLabel] = useState(""); // category / source / goal
  const [editNote, setEditNote] = useState("");
  const [syncUrl, setSyncUrl] = useState("");
  const [syncCode, setSyncCode] = useState("");
  const [syncInfo, setSyncInfo] = useState<string | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [syncToken, setSyncToken] = useState<string | null>(null);
  const [pullInfo, setPullInfo] = useState<string | null>(null);
  const outboxRef = useRef(new Outbox());
  const syncStoreRef = useRef(makeSyncStateStore(new MemoryKV()));
  const [pendingCount, setPendingCount] = useState(0);
  const [conflictsList, setConflictsList] = useState<ConflictJson[]>([]);

  useEffect(() => {
    store.getAccount().then(setAccount);
  }, []);
  // Restore sync state once on mount: token/url rehydrate the panel,
  // a persisted outbox resumes pending pushes after a reload.
  useEffect(() => {
    syncStoreRef.current.load().then(({ token, url, outbox }) => {
      if (outbox.size > 0) {
        outboxRef.current = outbox;
        setPendingCount(outbox.size);
      }
      if (token && url) {
        setSyncToken(token);
        setSyncUrl(url);
      }
    });
  }, []);

  const refreshLedger = () => {
    store.listExpenses().then(setExpenses);
    store.listIncomes().then(setIncomes);
    store.listSavings().then(setSavings);
    store.listAccounts().then(setAccounts);
    store.listLoans().then(setLoans);
    store.listHoldings().then(setHoldings);
  };
  useEffect(refreshLedger, [account]);

  if (!account) {
    return (
      <SafeAreaView style={st.center}>
        <Text style={st.h1}>Expense Tracker</Text>
        <Text style={st.muted}>Local account (stays on this phone)</Text>
        <TextInput
          style={st.input}
          placeholder="Your name"
          value={name}
          onChangeText={setName}
          autoCapitalize="words"
        />
        <Button
          title="Create local account"
          disabled={name.trim().length === 0}
          onPress={() => store
            .putAccount({ id: String(Date.now()), name: name.trim() })
            .then(() => store.getAccount())
            .then(setAccount)}
        />
        <StatusBar style="auto" />
      </SafeAreaView>
    );
  }

  const bounds = monthBounds(monthCursor ?? "current");
  const summary = expenseSummary(
    {
      expenses: expenses.map((e) => ({
        date: e.createdAt.slice(0, 10),
        amount_eur: e.amountEur,
        category: e.category,
      })),
      income: incomes.map((i) => ({
        date: i.createdAt.slice(0, 10),
        actual_eur: i.amountEur,
      })),
      budgets: [],
      settings: { fun_money: 0, monthly_budget: 0 },
    },
    monthCursor ?? "current",
  );
  const unallocated = unallocatedBreakdown({
    income: incomes.map((i) => ({ actual_eur: i.amountEur })),
    expenses: expenses.map((e) => ({ amount_eur: e.amountEur })),
    savings: savings.map((s) => ({ deposited_eur: s.amountEur })),
    accounts: accounts.filter((a) => a.status !== "closed").map((a) => ({ amount_eur: a.amountEur })),
    loans: loans.map((l) => ({ principal_eur: l.principalEur })),
    holdings: holdings.map((h) => ({ cost_eur: h.costEur })),
  });
  const goalMap = new Map<string, number>();
  for (const s of savings) {
    goalMap.set(s.goalName, (goalMap.get(s.goalName) || 0) + s.amountEur);
  }
  const goalBalances = [...goalMap].map(([goal, balance]) => ({ goal, balance }));
  const inMonthIncomes = incomes.filter((i) => {
    const d = i.createdAt.slice(0, 10);
    return d >= bounds.start && d < bounds.end;
  });
  const inMonthSavings = savings.filter((s) => {
    const d = s.createdAt.slice(0, 10);
    return d >= bounds.start && d < bounds.end;
  });

  const openEditor = (
    kind: "expense" | "income" | "savings" | "account" | "loan" | "holding",
    id: string,
  ) => {
    if (kind === "expense") {
      const e = expenses.find((x) => x.id === id);
      if (!e) return;
      setEditAmount(String(e.amountEur));
      setEditLabel(e.category);
      setEditNote(e.note);
    } else if (kind === "income") {
      const i = incomes.find((x) => x.id === id);
      if (!i) return;
      setEditAmount(String(i.amountEur));
      setEditLabel(i.source);
      setEditNote("");
    } else if (kind === "savings") {
      const s = savings.find((x) => x.id === id);
      if (!s) return;
      setEditAmount(String(s.amountEur));
      setEditLabel(s.goalName);
      setEditNote("");
    } else if (kind === "account") {
      const a = accounts.find((x) => x.id === id);
      if (!a) return;
      setEditAmount(String(a.amountEur));
      setEditLabel(a.goalName);
      setEditNote("");
    } else if (kind === "loan") {
      const l = loans.find((x) => x.id === id);
      if (!l) return;
      setEditAmount(String(l.principalEur));
      setEditLabel(l.name);
      setEditNote("");
    } else if (kind === "holding") {
      const h = holdings.find((x) => x.id === id);
      if (!h) return;
      setEditAmount(String(h.costEur));
      setEditLabel(h.symbol);
      setEditNote("");
    }
    setEditing({ kind, id });
  };

  const saveEdit = () => {
    if (!editing) return;
    const eur = Number(editAmount.replace(",", "."));
    if (!Number.isFinite(eur)) return;
    if (editing.kind === "expense") {
      const e = expenses.find((x) => x.id === editing.id);
      if (!e) return;
      const ue = { ...e, amountEur: pyRound(eur, 2), category: editLabel.trim(), note: editNote.trim() };
      queue("expenses", e.id, expenseToFields(ue));
      void store.updateExpense(ue).then(refreshLedger);
    } else if (editing.kind === "income") {
      const i = incomes.find((x) => x.id === editing.id);
      if (!i) return;
      const ui = { ...i, amountEur: pyRound(eur, 2), source: editLabel.trim() || "Income" };
      queue("income", i.id, incomeToFields(ui));
      void store.updateIncome(ui).then(refreshLedger);
    } else if (editing.kind === "savings") {
      const s = savings.find((x) => x.id === editing.id);
      if (!s) return;
      const us = { ...s, amountEur: pyRound(eur, 2), goalName: editLabel.trim() || "Goal" };
      queue("savings", s.id, savingsEntryToFields(us));
      void store.updateSavings(us).then(refreshLedger);
    } else if (editing.kind === "account") {
      const a = accounts.find((x) => x.id === editing.id);
      if (!a) return;
      const ua = { ...a, amountEur: pyRound(eur, 2), goalName: editLabel.trim() || "Deposit" };
      queue("savings_accounts", a.id, termAccountToFields(ua));
      void store.updateAccount(ua).then(refreshLedger);
    } else if (editing.kind === "loan") {
      const l = loans.find((x) => x.id === editing.id);
      if (!l) return;
      const ul = { ...l, principalEur: pyRound(eur, 2), name: editLabel.trim() || "Loan" };
      queue("loans", l.id, loanToFields(ul));
      void store.updateLoan(ul).then(refreshLedger);
    } else if (editing.kind === "holding") {
      const h = holdings.find((x) => x.id === editing.id);
      if (!h) return;
      void store.updateHolding({ ...h, costEur: pyRound(eur, 2), symbol: editLabel.trim().toUpperCase() }).then(refreshLedger);
    }
    setEditing(null);
  };

  const deleteRow = () => {
    if (!editing) return;
    // Tombstone tables queue a soft-delete push; loans/holdings have no
    // soft-delete column server-side, so their deletes stay local-only.
    if (editing.kind === "expense" || editing.kind === "income" ||
        editing.kind === "savings" || editing.kind === "account") {
      const table = editing.kind === "expense" ? "expenses"
        : editing.kind === "income" ? "income"
        : editing.kind === "savings" ? "savings" : "savings_accounts";
      queue(table, editing.id, deletionFields(new Date().toISOString()));
    }
    if (editing.kind === "expense") void store.deleteExpense(editing.id).then(refreshLedger);
    else if (editing.kind === "income") void store.deleteIncome(editing.id).then(refreshLedger);
    else if (editing.kind === "savings") void store.deleteSavings(editing.id).then(refreshLedger);
    else if (editing.kind === "loan") void store.deleteLoan(editing.id).then(refreshLedger);
    else if (editing.kind === "holding") void store.deleteHolding(editing.id).then(refreshLedger);
    else void store.deleteAccount(editing.id).then(refreshLedger);
    setEditing(null);
  };
  const inMonth = expenses.filter((e) => {
    const d = e.createdAt.slice(0, 10);
    return d >= bounds.start && d < bounds.end;
  });
  const monthLabel = MONTH_NAMES[Number(bounds.start.slice(5, 7)) - 1] +
    " " + bounds.start.slice(0, 4);

  const queue = (table: string, id: string, fields: Record<string, unknown>) => {
    outboxRef.current.push(table, id, fields);
    setPendingCount(outboxRef.current.size);
    void syncStoreRef.current.saveOutbox(outboxRef.current);
  };

  const submitLedger = () => {
    if (mode === "loan") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur <= 0) return;
      const loanId = String(Date.now());
      queue("loans", loanId,
        loanToFields({ name: note.trim() || "Loan", principalEur: pyRound(eur, 2) }));
      store
        .addLoan({
          id: loanId,
          name: note.trim() || "Loan",
          principalEur: pyRound(eur, 2),
        })
        .then(() => {
          setAmount("");
          setNote("");
          refreshLedger();
        });
      return;
    }
    if (mode === "holding") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur <= 0) return;
      store
        .addHolding({
          id: String(Date.now()),
          symbol: note.trim().toUpperCase() || "ASSET",
          costEur: pyRound(eur, 2),
        })
        .then(() => {
          setAmount("");
          setNote("");
          refreshLedger();
        });
      return;
    }
    if (mode === "account") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur <= 0) return;
      const acctId = String(Date.now());
      queue("savings_accounts", acctId,
        termAccountToFields({ goalName: note.trim() || "Deposit", amountEur: pyRound(eur, 2), status: "active" }));
      store
        .addAccount({
          id: acctId,
          goalName: note.trim() || "Deposit",
          amountEur: pyRound(eur, 2),
          status: "active",
        })
        .then(() => {
          setAmount("");
          setNote("");
          refreshLedger();
        });
      return;
    }
    if (mode === "savings") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur === 0) return;
      const savId = String(Date.now());
      queue("savings", savId,
        savingsEntryToFields({ goalName: note.trim() || "Goal", amountEur: pyRound(eur, 2), createdAt: new Date().toISOString().slice(0, 10) }));
      store
        .addSavings({
          id: savId,
          goalName: note.trim() || "Goal",
          amountEur: pyRound(eur, 2),
          createdAt: new Date().toISOString(),
        })
        .then(() => {
          setAmount("");
          setNote("");
          refreshLedger();
        });
      return;
    }
    if (mode === "income") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur <= 0) return;
      const incId = String(Date.now());
      queue("income", incId,
        incomeToFields({ source: note.trim() || "Income", amountEur: pyRound(eur, 2), createdAt: new Date().toISOString().slice(0, 10) }));
      store
        .addIncome({
          id: incId,
          source: note.trim() || "Income",
          amountEur: pyRound(eur, 2),
          createdAt: new Date().toISOString(),
        })
        .then(() => {
          setAmount("");
          setNote("");
          refreshLedger();
        });
      return;
    }
    const eur = Number(amount.replace(",", "."));
    if (!Number.isFinite(eur) || eur <= 0) return;
    const expId = String(Date.now());
    queue("expenses", expId,
      expenseToFields({ amountEur: pyRound(eur, 2), category: category.trim(), note: note.trim(), createdAt: new Date().toISOString().slice(0, 10) }));
    store
      .addExpense({
        id: expId,
        amountEur: pyRound(eur, 2),
        currency: "EUR",
        category: category.trim(),
        note: note.trim(),
        createdAt: new Date().toISOString(),
      })
      .then(() => {
        setAmount("");
        setNote("");
        refreshLedger();
      });
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1 }}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <SafeAreaView style={st.wrap}>
        <Text style={st.h1}>Hi, {account.name}</Text>
        <Text style={st.muted}>Offline-first ledger · PC sync ready</Text>

        <View style={st.monthNav}>
          <Button title="‹" onPress={() => setMonthCursor(shiftMonth(bounds.start.slice(0, 7), -1))} />
          <Text style={st.month}>{monthLabel}</Text>
          <Button title="›" onPress={() => setMonthCursor(shiftMonth(bounds.start.slice(0, 7), 1))} />
        </View>
        <View style={st.summary}>
          <Text style={st.summaryLine}>Spent €{summary.spent_eur.toFixed(2)}</Text>
          <Text style={st.summaryLine}>Net −€{(-summary.net_eur).toFixed(2)}</Text>
          <Text style={st.muted}>Unallocated €{unallocated.unallocated_eur.toFixed(2)}</Text>
          {goalBalances.length > 0 && (
            <Text style={st.muted}>
              Goals: {goalBalances.map((g) => `${g.goal} €${g.balance.toFixed(2)}`).join(" · ")}
            </Text>
          )}
          {summary.top_category && (
            <Text style={st.muted}>Top: {summary.top_category.category} 
              €{summary.top_category.amount_eur.toFixed(2)}</Text>
          )}
          {(monthCursor !== null) && (
            <Text style={st.muted} onPress={() => setMonthCursor(null)}>Back to current month</Text>
          )}
        </View>

        <View style={st.modeRow}>
          <Button
            title={mode === "expense" ? "● Expense" : "Expense"}
            onPress={() => setMode("expense")}
          />
          <Button
            title={mode === "income" ? "● Income" : "Income"}
            onPress={() => setMode("income")}
          />
          <Button
            title={mode === "savings" ? "● Savings" : "Savings"}
            onPress={() => setMode("savings")}
          />
          <Button
            title={mode === "account" ? "● Term" : "Term"}
            onPress={() => setMode("account")}
          />
          <Button
            title={mode === "loan" ? "● Loan" : "Loan"}
            onPress={() => setMode("loan")}
          />
          <Button
            title={mode === "holding" ? "● Asset" : "Asset"}
            onPress={() => setMode("holding")}
          />
        </View>
        <View style={st.form}>
          <TextInput
            style={[st.input, st.grow]}
            placeholder={
              mode === "expense" ? "Amount (EUR)" :
              mode === "income" ? "Amount received (EUR)" :
              mode === "account" ? "Locked principal (EUR)" :
              mode === "loan" ? "Principal (EUR)" :
              mode === "holding" ? "Cost basis EUR" :
              "Deposit (+) / withdrawal (−) EUR"
            }
            keyboardType="decimal-pad"
            value={amount}
            onChangeText={setAmount}
          />
          <TextInput
            style={[st.input, st.grow]}
            placeholder="Category"
            value={category}
            onChangeText={setCategory}
            autoCapitalize="words"
          />
          <TextInput
            style={[st.input, st.grow]}
            placeholder="Note (optional)"
            value={note}
            onChangeText={setNote}
          />
          <Button title={mode === "account" ? "Open" : mode === "loan" ? "Add loan" : mode === "holding" ? "Add asset" : mode === "savings" ? "Move" : mode === "income" ? "Log income" : "Log"} onPress={submitLedger} />
        </View>
        <ScrollView style={st.list}>
          {inMonth.length === 0 && (
            <Text style={st.muted}>Nothing logged this month.</Text>
          )}
          {[...inMonth].reverse().map((e) => (
            <Text key={e.id} style={st.row} onPress={() => openEditor("expense", e.id)}>
              €{e.amountEur.toFixed(2)}{e.category ? ` · ${e.category}` : ""}
              {e.note ? ` — ${e.note}` : ""}
            </Text>
          ))}
          {inMonthIncomes.length > 0 && (
            <Text style={st.section}>Income</Text>
          )}
          {[...inMonthIncomes].reverse().map((i) => (
            <Text key={i.id} style={[st.row, st.income]} onPress={() => openEditor("income", i.id)}>
              +€{i.amountEur.toFixed(2)} · {i.source}
            </Text>
          ))}
          {accounts.length > 0 && (
            <Text style={st.section}>Term accounts</Text>
          )}
          {[...accounts].reverse().map((a) => (
            <Text key={a.id} style={[st.row, a.status === "closed" && st.closed]} onPress={() => openEditor("account", a.id)}>
              €{a.amountEur.toFixed(2)} → {a.goalName}{a.status === "closed" ? " (closed)" : ""}
            </Text>
          ))}
          {loans.length > 0 && (
            <Text style={st.section}>Loans</Text>
          )}
          {loans.map((l) => (
            <Text key={l.id} style={[st.row, st.liability]} onPress={() => openEditor("loan", l.id)}>
              −€{l.principalEur.toFixed(2)} · {l.name}
            </Text>
          ))}
          {holdings.length > 0 && (
            <Text style={st.section}>Assets (cost basis)</Text>
          )}
          {holdings.map((h) => (
            <Text key={h.id} style={st.row} onPress={() => openEditor("holding", h.id)}>
              {h.symbol} · €{h.costEur.toFixed(2)}
            </Text>
          ))}
          {inMonthSavings.length > 0 && (
            <Text style={st.section}>Savings moves</Text>
          )}
          {[...inMonthSavings].reverse().map((s) => (
            <Text key={s.id} style={st.row} onPress={() => openEditor("savings", s.id)}>
              {s.amountEur >= 0 ? "+" : "−"}€{Math.abs(s.amountEur).toFixed(2)} → {s.goalName}
            </Text>
          ))}
        </ScrollView>

        <View style={st.section}>
          <Text style={st.h2}>PC sync (experimental)</Text>
          <TextInput
            style={st.input}
            placeholder="Sync API URL (e.g. http://192.168.1.10:8502)"
            value={syncUrl}
            onChangeText={setSyncUrl}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <TextInput
            style={st.input}
            placeholder="Pairing code (see PC Settings -> Sync)"
            value={syncCode}
            onChangeText={setSyncCode}
            autoCapitalize="characters"
          />
          <Button
            title="Pair"
            disabled={!syncUrl.trim() || syncCode.trim().length < 4}
            onPress={() => {
              setSyncError(null);
              const pairedUrl = syncUrl.trim();
              pair(pairedUrl, syncCode)
                .then(({ token }) => {
                  setSyncToken(token);
                  void syncStoreRef.current.saveToken(pairedUrl, token);
                  return getBootstrap(pairedUrl, token);
                })
                .then((b) => setSyncInfo(`Paired as user ${b.user_id} - protocol v${b.protocol_version} - revision ${b.revision} - ${b.taxonomy.categories.length} categories`))
                .catch((e) => setSyncError(e instanceof Error ? e.message : String(e)));
            }}
          />
          {syncInfo && <Text style={st.muted}>{syncInfo}</Text>}
          {syncToken && (
            <Button title="Pull server data" onPress={() => {
              setSyncError(null);
              pullAll(syncUrl, syncToken)
                .then(({ snapshot, newIdMap }) => {
                  for (const m of newIdMap) {
                    void store.remapSyncedId(
                      m.table as Parameters<typeof store.remapSyncedId>[0],
                      m.from, m.to);
                  }
                  const plan = planSnapshotMerge(snapshot as never);
                  const by: Record<string, Record<string, unknown>[]> = {};
                  for (const p of plan) {
                    (by[p.table] ??= []).push(p.row);
                  }
                  const mapped = {
                    expenses: (by.expenses ?? []).map(rowToExpense),
                    incomes: (by.income ?? []).map(rowToIncome),
                    savingsEntries: (by.savings ?? []).map(rowToSavingsEntry),
                    accounts: (by.savings_accounts ?? []).map(rowToTermAccount),
                    loans: (by.loans ?? []).map(rowToLoan),
                    holdings: (by.holdings ?? []).map(rowToHolding),
                  };
                  return store.upsertSynced(mapped).then(() => {
                    refreshLedger();
                    const n = mapped.expenses.length + mapped.incomes.length +
                      mapped.savingsEntries.length + mapped.accounts.length +
                      mapped.loans.length + mapped.holdings.length;
                    setPullInfo(`Merged ${n} records across 6 tables`);
                  });
                })
                .catch((e) => setSyncError(e instanceof Error ? e.message : String(e)));
            }} />
          )}
          <Button
            title={`Push ${pendingCount} pending change${pendingCount === 1 ? "" : "s"}`}
            disabled={!syncToken || !syncUrl.trim() || pendingCount === 0}
            onPress={() => {
              if (!syncToken || !syncUrl.trim()) return;
              setSyncError(null);
              const batch = outboxRef.current.drain(500);
              pushChanges(syncUrl, syncToken, batch, null)
                .then(({ applied, conflicts, failed, appliedEntries }) => {
                  outboxRef.current.ack(appliedEntries);
                  setPendingCount(outboxRef.current.size);
                  void syncStoreRef.current.saveOutbox(outboxRef.current);
                  setPullInfo(`Pushed ${applied}, ${conflicts} conflict(s), ${failed} failed`);
                  if (conflicts > 0) {
                    listConflicts(syncUrl, syncToken).then(setConflictsList).catch(() => {});
                  }
                })
                .catch((e) => setSyncError(e instanceof Error ? e.message : String(e)));
            }}
          />
          {pullInfo && <Text style={st.muted}>{pullInfo}</Text>}
          {conflictsList.length > 0 && (
            <View style={{ width: "100%" }}>
              {conflictsList.map((c) => (
                <View key={String(c.id)} style={st.section}>
                  <Text style={st.muted}>
                    Conflict on {c.table_name} · {c.record_id}
                  </Text>
                  <View style={st.form}>
                    <Button title="Keep mine" onPress={() => {
                      if (!syncToken || !syncUrl.trim()) return;
                      resolveConflict(syncUrl, syncToken, c.id, "device")
                        .then(() => listConflicts(syncUrl, syncToken))
                        .then(setConflictsList)
                        .then(refreshLedger)
                        .catch((e) => setSyncError(e instanceof Error ? e.message : String(e)));
                    }} />
                    <Button title="Keep PC" onPress={() => {
                      if (!syncToken || !syncUrl.trim()) return;
                      resolveConflict(syncUrl, syncToken, c.id, "server")
                        .then(() => listConflicts(syncUrl, syncToken))
                        .then((next) => { setConflictsList(next); refreshLedger(); })
                        .catch((e) => setSyncError(e instanceof Error ? e.message : String(e)));
                    }} />
                  </View>
                </View>
              ))}
            </View>
          )}
          {syncError && <Text style={[st.muted, st.closed]}>{syncError}</Text>}
        </View>
        <Modal visible={editing !== null} transparent animationType="slide">
          <View style={st.sheetWrap}>
            <View style={st.sheet}>
              <Text style={st.h1}>
                Edit {editing?.kind === "expense" ? "expense" : editing?.kind === "income" ? "income" : editing?.kind === "savings" ? "savings move" : "term account"}
              </Text>
              <TextInput
                style={st.input}
                placeholder="Amount (EUR)"
                keyboardType="decimal-pad"
                value={editAmount}
                onChangeText={setEditAmount}
              />
              <TextInput
                style={st.input}
                placeholder={editing?.kind === "expense" ? "Category" : editing?.kind === "income" ? "Source" : editing?.kind === "savings" ? "Goal" : "Goal / deposit name"}
                value={editLabel}
                onChangeText={setEditLabel}
                autoCapitalize="words"
              />
              {editing?.kind === "expense" && (
                <TextInput
                  style={st.input}
                  placeholder="Note"
                  value={editNote}
                  onChangeText={setEditNote}
                />
              )}
              <View style={st.form}>
                <Button title="Save" onPress={saveEdit} />
                <Button title="Delete" onPress={deleteRow} />
                <Button title="Cancel" onPress={() => setEditing(null)} />
              </View>
            </View>
          </View>
        </Modal>
        <StatusBar style="auto" />
      </SafeAreaView>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { flex: 1, padding: 16, gap: 8 },
  center: { flex: 1, justifyContent: "center", padding: 24, gap: 12 },
  h1: { fontSize: 22, fontWeight: "700" },
  h2: { fontSize: 17, fontWeight: "600" },
  muted: { opacity: 0.6 },
  input: {
    borderWidth: 1, borderColor: "#bbb", borderRadius: 8,
    paddingHorizontal: 10, paddingVertical: 8,
  },
  form: { flexDirection: "row", alignItems: "center", gap: 8 },
  grow: { flexGrow: 1 },
  list: { marginTop: 8 },
  row: { paddingVertical: 4, fontSize: 16 },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { fontSize: 17, fontWeight: "600", flexGrow: 1, textAlign: "center" },
  summary: { flexDirection: "column", gap: 2 },
  summaryLine: { fontSize: 16, fontWeight: "500" },
  modeRow: { flexDirection: "row", gap: 8 },
  section: { fontWeight: "700", marginTop: 8, opacity: 0.7 },
  income: { color: "#1a7f37" },
  closed: { opacity: 0.45 },
  liability: { color: "#b3261e" },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { backgroundColor: "white", padding: 20, gap: 10, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
});
