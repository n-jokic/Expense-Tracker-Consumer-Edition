/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network or PC required) with encrypted local storage.
 */
import React, { useState } from "react";
import {
  Alert, Button, KeyboardAvoidingView, Modal, Platform, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { useApp } from "./src/AppProvider";
import { CategoryPicker } from "./src/CategoryPicker";
import { unallocatedBreakdown } from "./core/src/invariant";
import { changedFields, deletionFields, expenseToFields, holdingDeletionFields,
  incomeToFields, loanDeletionFields, loanToFields, newHoldingFields, savingsEntryToFields,
  termAccountToFields } from "./core/src/pushmap";
import { monthBounds } from "./core/src/periods";
import { expenseSummary } from "./core/src/summary";
import { pyRound } from "./core/src/money";
import { useThemeColors } from "./src/theme";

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
  const colors = useThemeColors();
  const { store, account, error, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, queue, bootstrap, rejected } = useApp();
  // The PC's list. Before the first pairing it is unknown, so the category is free text.
  const categories = bootstrap?.taxonomy.categories ?? [];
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
  if (!store || !account) return null;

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
    if (!Number.isFinite(eur) || (editing.kind === "savings" ? eur === 0 : eur <= 0)) return;
    // An input the user did not touch must keep its exact stored value.
    const amountOr = (old: number) => eur === old ? old : pyRound(eur, 2);
    const labelOr = (old: string, fallback: string) => editLabel === old ? old : editLabel.trim() || fallback;
    const queueEdit = (table: string, id: string, before: Record<string, unknown>, after: Record<string, unknown>) => {
      const fields = changedFields(table, before, after);
      if (Object.keys(fields).length) queue(table, id, fields);
    };
    if (editing.kind === "expense") {
      const e = expenses.find((x) => x.id === editing.id);
      if (!e) return;
      const amountEur = amountOr(e.amountEur);
      const ue = {
        ...e, amountEur, currency: amountEur === e.amountEur ? e.currency : "EUR",
        category: labelOr(e.category, ""), note: editNote === e.note ? e.note : editNote.trim(),
      };
      queueEdit("expenses", e.id, expenseToFields(e), expenseToFields(ue));
      void store.updateExpense(ue).then(refreshLedger);
    } else if (editing.kind === "income") {
      const i = incomes.find((x) => x.id === editing.id);
      if (!i) return;
      const ui = { ...i, amountEur: amountOr(i.amountEur), source: labelOr(i.source, "Income") };
      queueEdit("income", i.id, incomeToFields(i), incomeToFields(ui));
      void store.updateIncome(ui).then(refreshLedger);
    } else if (editing.kind === "savings") {
      const s = savings.find((x) => x.id === editing.id);
      if (!s) return;
      const us = { ...s, amountEur: amountOr(s.amountEur), goalName: labelOr(s.goalName, "Goal") };
      queueEdit("savings", s.id, savingsEntryToFields(s), savingsEntryToFields(us));
      void store.updateSavings(us).then(refreshLedger);
    } else if (editing.kind === "account") {
      const a = accounts.find((x) => x.id === editing.id);
      if (!a) return;
      const ua = { ...a, amountEur: amountOr(a.amountEur), goalName: labelOr(a.goalName, "Deposit") };
      queueEdit("savings_accounts", a.id, termAccountToFields(a), termAccountToFields(ua));
      void store.updateAccount(ua).then(refreshLedger);
    } else if (editing.kind === "loan") {
      const l = loans.find((x) => x.id === editing.id);
      if (!l) return;
      const ul = { ...l, principalEur: amountOr(l.principalEur), name: labelOr(l.name, "Loan") };
      queueEdit("loans", l.id, loanToFields(l), loanToFields(ul));
      void store.updateLoan(ul).then(refreshLedger);
    } else if (editing.kind === "holding") {
      const h = holdings.find((x) => x.id === editing.id);
      if (!h) return;
      const updated = {
        ...h,
        symbol: editLabel.trim().toUpperCase() || "ASSET",
      };
      queue("holdings", h.id, { symbol: updated.symbol });
      void store.updateHolding(updated).then(refreshLedger);
    }
    setEditing(null);
  };

  const deleteRow = () => {
    if (!editing) return;
    // Every deletion is queued for the PC before the local row is removed.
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
    else if (editing.kind === "loan") {
      const l = loans.find((x) => x.id === editing.id);
      if (l) queue("loans", l.id, loanDeletionFields(l.name, new Date().toISOString()));
      void store.deleteLoan(editing.id).then(refreshLedger);
    }
    else if (editing.kind === "holding") {
      const h = holdings.find((x) => x.id === editing.id);
      if (h) queue("holdings", h.id, holdingDeletionFields(h.symbol, new Date().toISOString()));
      void store.deleteHolding(editing.id).then(refreshLedger);
    }
    else void store.deleteAccount(editing.id).then(refreshLedger);
    setEditing(null);
  };
  const confirmDelete = () => {
    if (!editing) return;
    Alert.alert(
      "Delete this record?",
      "The local record will be removed, and the deletion will be queued for the PC.",
      [
        { text: "Cancel", style: "cancel" },
        { text: "Delete", style: "destructive", onPress: deleteRow },
      ],
    );
  };
  const inMonth = expenses.filter((e) => {
    const d = e.createdAt.slice(0, 10);
    return d >= bounds.start && d < bounds.end;
  });
  const monthLabel = MONTH_NAMES[Number(bounds.start.slice(5, 7)) - 1] +
    " " + bounds.start.slice(0, 4);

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
      const holdingId = String(Date.now());
      const holding = {
        id: holdingId,
        symbol: note.trim().toUpperCase() || "ASSET",
        costEur: pyRound(eur, 2),
      };
      queue("holdings", holdingId, { ...newHoldingFields(holding), quantity: 1 });
      store.addHolding(holding)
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
      <View style={[st.wrap, { backgroundColor: colors.background }]}>
        <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>Hi, {account.name}</Text>
        <Text style={[st.muted, { color: colors.muted }]}>Offline-first ledger · PC sync ready</Text>
        {error && <Text style={{ color: colors.danger }}>{error}</Text>}

        <View style={st.monthNav}>
          <Button title="‹" accessibilityLabel="Previous month" onPress={() => setMonthCursor(shiftMonth(bounds.start.slice(0, 7), -1))} />
          <Text style={[st.month, { color: colors.text }]}>{monthLabel}</Text>
          <Button title="›" accessibilityLabel="Next month" onPress={() => setMonthCursor(shiftMonth(bounds.start.slice(0, 7), 1))} />
        </View>
        <View style={[st.summary, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <Text style={[st.summaryLine, { color: colors.text }]}>Spent €{summary.spent_eur.toFixed(2)}</Text>
          <Text style={[st.summaryLine, { color: summary.net_eur >= 0 ? colors.success : colors.danger }]}>
            Net {summary.net_eur >= 0 ? "+" : "−"}€{Math.abs(summary.net_eur).toFixed(2)}
          </Text>
          <Text style={[st.muted, { color: colors.muted }]}>Unallocated €{unallocated.unallocated_eur.toFixed(2)}</Text>
          {goalBalances.length > 0 && (
            <Text style={[st.muted, { color: colors.muted }]}>
              Goals: {goalBalances.map((g) => `${g.goal} €${g.balance.toFixed(2)}`).join(" · ")}
            </Text>
          )}
          {summary.top_category && (
            <Text style={[st.muted, { color: colors.muted }]}>Top: {summary.top_category.category}{" "}
              €{summary.top_category.amount_eur.toFixed(2)}</Text>
          )}
          {(monthCursor !== null) && (
            <Text accessibilityRole="button" accessibilityLabel="Back to current month" style={[st.muted, { color: colors.blue }]} onPress={() => setMonthCursor(null)}>Back to current month</Text>
          )}
        </View>

        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={st.modeRow}>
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
        </ScrollView>
        <View style={[st.form, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <TextInput
            accessibilityLabel="Amount in euros"
            style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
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
            placeholderTextColor={colors.muted}
          />
          {mode === "expense" && (categories.length > 0 ? (
            <CategoryPicker label="Expense category" value={category} categories={categories} onChange={setCategory} />
          ) : (
            <TextInput
              accessibilityLabel="Expense category"
              style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
              placeholder="Category"
              placeholderTextColor={colors.muted}
              value={category}
              onChangeText={setCategory}
              autoCapitalize="words"
            />
          ))}
          <TextInput
            accessibilityLabel={mode === "expense" ? "Expense note" : mode === "income" ? "Income source" : mode === "holding" ? "Asset symbol" : mode === "loan" ? "Loan name" : "Goal or account name"}
            style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
            placeholder="Note (optional)"
            placeholderTextColor={colors.muted}
            value={note}
            onChangeText={setNote}
          />
          <Button title={mode === "account" ? "Open" : mode === "loan" ? "Add loan" : mode === "holding" ? "Add asset" : mode === "savings" ? "Move" : mode === "income" ? "Log income" : "Log"} onPress={submitLedger} />
        </View>
        <ScrollView style={st.list}>
          {inMonth.length === 0 && (
            <Text style={[st.muted, { color: colors.muted }]}>Nothing logged this month.</Text>
          )}
          {[...inMonth].reverse().map((e) => (
            <Text key={e.id} accessibilityRole="button" style={[st.row, { color: colors.text, borderBottomColor: colors.border }]} onPress={() => openEditor("expense", e.id)}>
              €{e.amountEur.toFixed(2)}{e.category ? ` · ${e.category}` : ""}
              {e.note ? ` — ${e.note}` : ""}
              {rejected.filter((r) => r.table === "expenses" && r.id === e.id).map((r) => (
                <Text key={r.id} style={{ color: colors.danger }}>{`\n`}Not accepted by the PC: {r.error}. Tap to correct.</Text>
              ))}
            </Text>
          ))}
          {inMonthIncomes.length > 0 && (
            <Text style={[st.section, { color: colors.muted }]}>Income</Text>
          )}
          {[...inMonthIncomes].reverse().map((i) => (
            <Text key={i.id} accessibilityRole="button" style={[st.row, { color: colors.success, borderBottomColor: colors.border }]} onPress={() => openEditor("income", i.id)}>
              +€{i.amountEur.toFixed(2)} · {i.source}
            </Text>
          ))}
          {accounts.length > 0 && (
            <Text style={[st.section, { color: colors.muted }]}>Term accounts</Text>
          )}
          {[...accounts].reverse().map((a) => (
            <Text key={a.id} accessibilityRole="button" style={[st.row, { color: colors.text, borderBottomColor: colors.border }, a.status === "closed" && st.closed]} onPress={() => openEditor("account", a.id)}>
              €{a.amountEur.toFixed(2)} → {a.goalName}{a.status === "closed" ? " (closed)" : ""}
            </Text>
          ))}
          {loans.length > 0 && (
            <Text style={[st.section, { color: colors.muted }]}>Loans</Text>
          )}
          {loans.map((l) => (
            <Text key={l.id} accessibilityRole="button" style={[st.row, { color: colors.danger, borderBottomColor: colors.border }]} onPress={() => openEditor("loan", l.id)}>
              −€{l.principalEur.toFixed(2)} · {l.name}
            </Text>
          ))}
          {holdings.length > 0 && (
            <Text style={[st.section, { color: colors.muted }]}>Assets (cost basis)</Text>
          )}
          {holdings.map((h) => (
            <Text key={h.id} accessibilityRole="button" style={[st.row, { color: colors.text, borderBottomColor: colors.border }]} onPress={() => openEditor("holding", h.id)}>
              {h.symbol} · €{h.costEur.toFixed(2)}
            </Text>
          ))}
          {inMonthSavings.length > 0 && (
            <Text style={[st.section, { color: colors.muted }]}>Savings moves</Text>
          )}
          {[...inMonthSavings].reverse().map((s) => (
            <Text key={s.id} accessibilityRole="button" style={[st.row, { color: colors.text, borderBottomColor: colors.border }]} onPress={() => openEditor("savings", s.id)}>
              {s.amountEur >= 0 ? "+" : "−"}€{Math.abs(s.amountEur).toFixed(2)} → {s.goalName}
            </Text>
          ))}
        </ScrollView>

        <Modal visible={editing !== null} transparent animationType="slide">
          <View style={st.sheetWrap}>
            <View accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
              <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>
                Edit {editing?.kind === "expense" ? "expense" : editing?.kind === "income" ? "income" : editing?.kind === "savings" ? "savings move" : editing?.kind === "account" ? "term account" : editing?.kind}
              </Text>
              {editing?.kind === "holding" ? (
                <Text style={[st.muted, { color: colors.muted }]}>Edit quantity and cost basis on desktop to preserve the original position and currency.</Text>
              ) : (
                <TextInput
                  accessibilityLabel="Edit amount in euros"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
                  placeholder="Amount (EUR)"
                  placeholderTextColor={colors.muted}
                  keyboardType="decimal-pad"
                  value={editAmount}
                  onChangeText={setEditAmount}
                />
              )}
              {editing?.kind === "expense" && categories.length > 0 ? (
                <CategoryPicker label="Edit expense category" value={editLabel} categories={categories} onChange={setEditLabel} />
              ) : <TextInput
                accessibilityLabel="Edit record label"
                style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
                placeholder={editing?.kind === "expense" ? "Category" : editing?.kind === "income" ? "Source" : editing?.kind === "savings" ? "Goal" : editing?.kind === "holding" ? "Symbol" : editing?.kind === "loan" ? "Loan name" : "Goal / deposit name"}
                placeholderTextColor={colors.muted}
                value={editLabel}
                onChangeText={setEditLabel}
                autoCapitalize="words"
              />}
              {editing?.kind === "expense" && (
                <TextInput
                  accessibilityLabel="Edit expense note"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.background }]}
                  placeholder="Note"
                  placeholderTextColor={colors.muted}
                  value={editNote}
                  onChangeText={setEditNote}
                />
              )}
              <View style={st.actions}>
                <Button title="Save" onPress={saveEdit} />
                <Button title="Delete" color={colors.danger} onPress={confirmDelete} />
                <Button title="Cancel" onPress={() => setEditing(null)} />
              </View>
            </View>
          </View>
        </Modal>
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </View>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { flex: 1, padding: 16, gap: 8 },
  h1: { fontSize: 22, fontWeight: "700" },
  muted: { opacity: 0.6 },
  input: {
    width: "100%", borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 10, paddingVertical: 8,
  },
  form: { borderWidth: 1, borderRadius: 14, padding: 12, gap: 8 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  list: { marginTop: 8 },
  row: { paddingVertical: 9, fontSize: 16, borderBottomWidth: StyleSheet.hairlineWidth },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { fontSize: 17, fontWeight: "600", flexGrow: 1, textAlign: "center" },
  summary: { flexDirection: "column", gap: 4, borderWidth: 1, borderRadius: 14, padding: 12 },
  summaryLine: { fontSize: 16, fontWeight: "500" },
  modeRow: { flexDirection: "row", gap: 8, paddingRight: 16 },
  section: { fontWeight: "700", marginTop: 8, opacity: 0.7 },
  closed: { opacity: 0.45 },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { backgroundColor: "white", padding: 20, gap: 10, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
});
