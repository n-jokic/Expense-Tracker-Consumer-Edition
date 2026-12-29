/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network or PC required) with encrypted local storage.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo, Alert, AppState, KeyboardAvoidingView, Modal, Platform, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { useApp } from "./src/AppProvider";
import { CategoryPicker } from "./src/CategoryPicker";
import { DatePicker } from "./src/DatePicker";
import { clearSaved, EMPTY_DRAFTS, entryDay, readAmount, type EntryDraft, type EntryMode } from "./src/entryDraft";
import { unallocatedBreakdown } from "./core/src/invariant";
import { changedFields, deletionFields, expenseToFields, holdingDeletionFields,
  incomeToFields, loanDeletionFields, loanToFields, newHoldingFields, savingsEntryToFields,
  termAccountToFields } from "./core/src/pushmap";
import { dayLabel, monthBounds, monthLabel, parseDate, shiftMonth } from "./core/src/periods";
import { expenseSummary } from "./core/src/summary";
import { pyRound } from "./core/src/money";
import { useThemeColors } from "./src/theme";
import { Button, Panel, Row } from "./src/ui";

const FORMS: Record<EntryMode, { title: string; amount: string; note: string; submit: string }> = {
  expense: { title: "Expense", amount: "Amount (EUR)", note: "Expense note (optional)", submit: "Log" },
  income: { title: "Income", amount: "Amount received (EUR)", note: "Income source (optional)", submit: "Log income" },
  savings: { title: "Savings", amount: "Deposit, or withdrawal with a minus (EUR)", note: "Goal name (optional)", submit: "Move" },
  account: { title: "Term", amount: "Locked principal (EUR)", note: "Goal or deposit name (optional)", submit: "Open" },
  loan: { title: "Loan", amount: "Principal (EUR)", note: "Loan name (optional)", submit: "Add loan" },
  holding: { title: "Asset", amount: "Cost basis (EUR)", note: "Asset symbol (optional)", submit: "Add asset" },
};

export default function App() {
  const colors = useThemeColors();
  const { store, account, error, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, queue, saveNew, bootstrap, rejected } = useApp();
  // The PC's list. Before the first pairing it is unknown, so the category is free text.
  const categories = bootstrap?.taxonomy.categories ?? [];
  const [mode, setMode] = useState<EntryMode>("expense");
  const [drafts, setDrafts] = useState(EMPTY_DRAFTS);
  const draft = drafts[mode];
  const form = FORMS[mode];
  const editDraft = (change: Partial<EntryDraft>) => {
    setSaved(null);
    setDrafts((all) => ({ ...all, [mode]: { ...all[mode], ...change } }));
  };
  const savingRef = useRef(false);
  const [monthCursor, setMonthCursor] = useState<string | null>(null); // null = current
  const [editing, setEditing] = useState<
    { kind: "expense" | "income" | "savings" | "account" | "loan" | "holding"; id: string } | null
  >(null);
  const [editAmount, setEditAmount] = useState("");
  const [editLabel, setEditLabel] = useState(""); // category / source / goal
  const [editNote, setEditNote] = useState("");
  /** The last saved expense, and the month that was shown before it. */
  const [saved, setSaved] = useState<{ text: string; from: string } | null>(null);
  // The day can change while the app is in the background.
  const [, redraw] = useState({});
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) => { if (state === "active") redraw({}); });
    return () => subscription.remove();
  }, []);
  if (!store || !account) return null;

  const bounds = monthBounds(monthCursor ?? "current");
  const shownMonth = bounds.start.slice(0, 7);
  const today = parseDate("today");
  const expenseDay = entryDay(drafts.expense.date, shownMonth, today);
  const dateError = expenseDay ? undefined : drafts.expense.dateError;
  // Reads the clock again: `today` is from the last draw, and midnight can pass before a tap.
  const showMonth = (month: string) => setMonthCursor(parseDate("today").startsWith(month) ? null : month);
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

  const submitLedger = () => {
    if (savingRef.current) return; // a double tap must not save the entry twice
    const { eur, error: amountError } = readAmount(draft.amount, mode);
    const missingDay = mode === "expense" && !expenseDay ? "Choose the day of this expense." : undefined;
    if (eur === undefined || missingDay) {
      editDraft({ amountError, dateError: missingDay, saveError: undefined });
      AccessibilityInfo.announceForAccessibility([amountError, missingDay].filter(Boolean).join(" "));
      return;
    }
    const note = draft.note.trim();
    const category = draft.category.trim();
    // The user can change the type, or type again, before the save ends.
    const onSaved = () => {
      setDrafts((all) => ({ ...all, [mode]: clearSaved(all[mode], draft) }));
      refreshLedger();
      if (mode !== "expense" || !expenseDay) return;
      const text = `Saved €${eur.toFixed(2)} on ${dayLabel(expenseDay)}.`;
      setSaved({ text, from: shownMonth });
      showMonth(expenseDay.slice(0, 7));
      AccessibilityInfo.announceForAccessibility(text);
    };
    const add = (...entry: Parameters<typeof saveNew>) => {
      savingRef.current = true;
      saveNew(...entry).then(onSaved, (e: unknown) => {
        const saveError = `Not saved, and not sent to the PC. Your text is still here, so you can try again. (${e instanceof Error ? e.message : String(e)})`;
        editDraft({ saveError });
        AccessibilityInfo.announceForAccessibility(saveError);
      }).finally(() => { savingRef.current = false; });
    };
    if (mode === "loan") {
      const loanId = String(Date.now());
      add("loans", loanId,
        loanToFields({ name: note || "Loan", principalEur: eur }),
        (s) => s.addLoan({
          id: loanId,
          name: note || "Loan",
          principalEur: eur,
        }));
      return;
    }
    if (mode === "holding") {
      const holdingId = String(Date.now());
      const holding = {
        id: holdingId,
        symbol: note.toUpperCase() || "ASSET",
        costEur: eur,
      };
      add("holdings", holdingId, { ...newHoldingFields(holding), quantity: 1 },
        (s) => s.addHolding(holding));
      return;
    }
    if (mode === "account") {
      const acctId = String(Date.now());
      add("savings_accounts", acctId,
        termAccountToFields({ goalName: note || "Deposit", amountEur: eur, status: "active" }),
        (s) => s.addAccount({
          id: acctId,
          goalName: note || "Deposit",
          amountEur: eur,
          status: "active",
        }));
      return;
    }
    if (mode === "savings") {
      const savId = String(Date.now());
      add("savings", savId,
        savingsEntryToFields({ goalName: note || "Goal", amountEur: eur, createdAt: new Date().toISOString().slice(0, 10) }),
        (s) => s.addSavings({
          id: savId,
          goalName: note || "Goal",
          amountEur: eur,
          createdAt: new Date().toISOString(),
        }));
      return;
    }
    if (mode === "income") {
      const incId = String(Date.now());
      add("income", incId,
        incomeToFields({ source: note || "Income", amountEur: eur, createdAt: new Date().toISOString().slice(0, 10) }),
        (s) => s.addIncome({
          id: incId,
          source: note || "Income",
          amountEur: eur,
          createdAt: new Date().toISOString(),
        }));
      return;
    }
    if (!expenseDay) return;
    const expense = { id: String(Date.now()), amountEur: eur, currency: "EUR", category, note, createdAt: expenseDay };
    add("expenses", expense.id, expenseToFields(expense), (s) => s.addExpense(expense));
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1 }}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <ScrollView keyboardShouldPersistTaps="handled" style={{ backgroundColor: colors.background }} contentContainerStyle={st.wrap}>
        {error && <Text style={{ color: colors.danger }}>{error}</Text>}

        <View style={st.monthNav}>
          <Button title="‹" accessibilityLabel="Previous month" onPress={() => setMonthCursor(shiftMonth(shownMonth, -1))} />
          <Text style={[st.month, { color: colors.text }]}>{monthLabel(shownMonth)}</Text>
          <Button title="›" accessibilityLabel="Next month" onPress={() => setMonthCursor(shiftMonth(shownMonth, 1))} />
        </View>
        <Panel>
          <View style={st.monthNumbers}>
            <Text style={[st.summaryLine, { color: colors.text }]}>Spent €{summary.spent_eur.toFixed(2)}</Text>
            <Text style={[st.summaryLine, { color: summary.net_eur >= 0 ? colors.success : colors.danger }]}>
              Net {summary.net_eur >= 0 ? "+" : "−"}€{Math.abs(summary.net_eur).toFixed(2)}
            </Text>
          </View>
          <Text style={{ color: colors.muted }}>Unallocated €{unallocated.unallocated_eur.toFixed(2)}</Text>
          {(monthCursor !== null) && (
            <Text accessibilityRole="button" accessibilityLabel="Back to current month" style={{ color: colors.primary }} onPress={() => setMonthCursor(null)}>Back to current month</Text>
          )}
        </Panel>

        <Panel title="Add an entry">
          <View style={st.modeRow}>
            {(Object.keys(FORMS) as EntryMode[]).map((value) => (
              <Button key={value} title={FORMS[value].title} selected={mode === value} onPress={() => setMode(value)} />
            ))}
          </View>
          <View style={st.field}>
            <Text style={{ color: colors.text }}>{form.amount}</Text>
            <TextInput
              accessibilityLabel={form.amount}
              accessibilityHint={draft.amountError}
              style={[st.input, { borderColor: draft.amountError ? colors.danger : colors.border, color: colors.text, backgroundColor: colors.field }]}
              // On Android only "numeric" offers the minus key.
              keyboardType={mode === "savings" ? "numeric" : "decimal-pad"}
              value={draft.amount}
              onChangeText={(amount) => editDraft({ amount, amountError: undefined })}
            />
          </View>
          {mode === "expense" && (
            <View style={st.field}>
              <Text style={{ color: colors.text }}>Date</Text>
              <DatePicker label="Date" value={expenseDay} month={shownMonth} today={today} invalid={dateError !== undefined}
                          onChange={(date) => editDraft({ date, dateError: undefined })} />
            </View>
          )}
          {mode === "expense" && (
            <View style={st.field}>
              <Text style={{ color: colors.text }}>Expense category</Text>
              {categories.length > 0 ? (
                <CategoryPicker label="Expense category" value={draft.category} categories={categories} onChange={(category) => editDraft({ category })} />
              ) : (
                <TextInput
                  accessibilityLabel="Expense category"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  value={draft.category}
                  onChangeText={(category) => editDraft({ category })}
                  autoCapitalize="words"
                />
              )}
            </View>
          )}
          <View style={st.field}>
            <Text style={{ color: colors.text }}>{form.note}</Text>
            <TextInput
              accessibilityLabel={form.note}
              style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
              value={draft.note}
              onChangeText={(note) => editDraft({ note })}
            />
          </View>
          {/* Next to the button, because an open keyboard can hide the amount field. */}
          {draft.amountError && <Text style={{ color: colors.danger }}>{draft.amountError}</Text>}
          {mode === "expense" && dateError && <Text style={{ color: colors.danger }}>{dateError}</Text>}
          {draft.saveError && <Text style={{ color: colors.danger }}>{draft.saveError}</Text>}
          <Button kind="primary" title={form.submit} onPress={submitLedger} />
          {mode === "expense" && saved && <Text style={{ color: colors.success }}>{saved.text}</Text>}
          {mode === "expense" && saved && saved.from !== shownMonth && (
            <Button title={`Back to ${monthLabel(saved.from)}`} onPress={() => showMonth(saved.from)} />
          )}
        </Panel>
        <Panel title="Expenses">
          {inMonth.length === 0 && (
            <Text style={{ color: colors.muted }}>Nothing logged this month.</Text>
          )}
          {[...inMonth].reverse().map((e) => (
            <Row key={e.id} name={e.note || e.category || "Expense"} value={`€${e.amountEur.toFixed(2)}`}
                 note={`${e.createdAt.slice(0, 10)}${e.note && e.category ? ` · ${e.category}` : ""}`}
                 onPress={() => openEditor("expense", e.id)}>
              {rejected.filter((r) => r.table === "expenses" && r.id === e.id).map((r) => (
                <Text key={r.id} style={{ color: colors.danger }}>Not accepted by the PC: {r.error}. Tap to correct.</Text>
              ))}
            </Row>
          ))}
        </Panel>
        {inMonthIncomes.length > 0 && (
          <Panel title="Income">
            {[...inMonthIncomes].reverse().map((i) => (
              <Row key={i.id} name={i.source} note={i.createdAt.slice(0, 10)} value={`+€${i.amountEur.toFixed(2)}`} tone="success"
                   onPress={() => openEditor("income", i.id)} />
            ))}
          </Panel>
        )}
        {inMonthSavings.length > 0 && (
          <Panel title="Savings moves">
            {[...inMonthSavings].reverse().map((s) => (
              <Row key={s.id} name={s.goalName} note={s.createdAt.slice(0, 10)}
                   value={`${s.amountEur >= 0 ? "+" : "−"}€${Math.abs(s.amountEur).toFixed(2)}`}
                   onPress={() => openEditor("savings", s.id)} />
            ))}
          </Panel>
        )}
        {accounts.length > 0 && (
          <Panel title="Term accounts">
            {[...accounts].reverse().map((a) => (
              <Row key={a.id} name={a.goalName} note={a.status === "closed" ? "closed" : undefined}
                   value={`€${a.amountEur.toFixed(2)}`} tone={a.status === "closed" ? "muted" : undefined}
                   onPress={() => openEditor("account", a.id)} />
            ))}
          </Panel>
        )}
        {loans.length > 0 && (
          <Panel title="Loans">
            {loans.map((l) => (
              <Row key={l.id} name={l.name} value={`−€${l.principalEur.toFixed(2)}`} tone="danger"
                   onPress={() => openEditor("loan", l.id)} />
            ))}
          </Panel>
        )}
        {holdings.length > 0 && (
          <Panel title="Assets, cost basis">
            {holdings.map((h) => (
              <Row key={h.id} name={h.symbol} value={`€${h.costEur.toFixed(2)}`} onPress={() => openEditor("holding", h.id)} />
            ))}
          </Panel>
        )}

        <Modal visible={editing !== null} transparent animationType="slide">
          <View style={st.sheetWrap}>
            <View accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
              <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>
                Edit {editing?.kind === "expense" ? "expense" : editing?.kind === "income" ? "income" : editing?.kind === "savings" ? "savings move" : editing?.kind === "account" ? "term account" : editing?.kind}
              </Text>
              {editing?.kind === "holding" ? (
                <Text style={{ color: colors.muted }}>Edit quantity and cost basis on desktop to preserve the original position and currency.</Text>
              ) : (
                <TextInput
                  accessibilityLabel="Edit amount in euros"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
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
                style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                placeholder={editing?.kind === "expense" ? "Category" : editing?.kind === "income" ? "Source" : editing?.kind === "savings" ? "Goal" : editing?.kind === "holding" ? "Symbol" : editing?.kind === "loan" ? "Loan name" : "Goal / deposit name"}
                placeholderTextColor={colors.muted}
                value={editLabel}
                onChangeText={setEditLabel}
                autoCapitalize="words"
              />}
              {editing?.kind === "expense" && (
                <TextInput
                  accessibilityLabel="Edit expense note"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  placeholder="Note"
                  placeholderTextColor={colors.muted}
                  value={editNote}
                  onChangeText={setEditNote}
                />
              )}
              <View style={st.actions}>
                <Button kind="primary" title="Save" onPress={saveEdit} />
                <Button title="Delete" kind="danger" onPress={confirmDelete} />
                <Button title="Cancel" onPress={() => setEditing(null)} />
              </View>
            </View>
          </View>
        </Modal>
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
  h1: { fontSize: 20, fontWeight: "600" },
  input: {
    width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  field: { gap: 4 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { fontSize: 17, fontWeight: "600", flexGrow: 1, textAlign: "center" },
  monthNumbers: { flexDirection: "row", justifyContent: "space-between" },
  summaryLine: { fontSize: 18, fontWeight: "600" },
  modeRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { padding: 20, gap: 10, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
});
