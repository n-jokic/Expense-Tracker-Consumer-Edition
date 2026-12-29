/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network or PC required) with encrypted local storage.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo, AppState, Image, Keyboard, KeyboardAvoidingView, Platform, ScrollView,
  StyleSheet, Text, TextInput, useWindowDimensions, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { useApp } from "./src/AppProvider";
import { CategoryPicker } from "./src/CategoryPicker";
import { DatePicker } from "./src/DatePicker";
import { useEditSheet } from "./src/editSheet";
import { clearSaved, EMPTY_DRAFTS, entryDay, readAmount, type EntryDraft, type EntryMode } from "./src/entryDraft";
import { ExpenseHistoryPanel } from "./src/ExpenseHistoryPanel";
import { unallocatedBreakdown } from "./core/src/invariant";
import { expenseToFields, incomeToFields, loanToFields, newHoldingFields, savingsEntryToFields,
  termAccountToFields } from "./core/src/pushmap";
import { dayLabel, monthBounds, monthLabel, parseDate, shiftMonth } from "./core/src/periods";
import { expenseSummary } from "./core/src/summary";
import { formatEuros } from "./src/planWealth";
import { SyncMark, SyncStatus } from "./src/SyncStatus";
import { useThemeColors } from "./src/theme";
import { Button, Panel, Row } from "./src/ui";

const FORMS: Record<EntryMode, { title: string; amount: string; note: string; submit: string }> = {
  expense: { title: "Expense", amount: "Amount (EUR)", note: "Expense note (optional)", submit: "Log expense" },
  income: { title: "Income", amount: "Amount received (EUR)", note: "Income source (optional)", submit: "Log income" },
  savings: { title: "Savings", amount: "Deposit, or withdrawal with a minus (EUR)", note: "Goal name (optional)", submit: "Move savings" },
  account: { title: "Term", amount: "Locked principal (EUR)", note: "Goal or deposit name (optional)", submit: "Open term deposit" },
  loan: { title: "Loan", amount: "Principal (EUR)", note: "Loan name (optional)", submit: "Add loan" },
  holding: { title: "Asset", amount: "Cost basis (EUR)", note: "Asset symbol (optional)", submit: "Add asset" },
};

export default function App() {
  const colors = useThemeColors();
  const { width, fontScale } = useWindowDimensions();
  const compactFields = width >= 390 && fontScale <= 1.25;
  const { store, account, error, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, saveNew, bootstrap } = useApp();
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
  const { openEditor, editSheet } = useEditSheet();
  const pageRef = useRef<ScrollView>(null);
  const searchRef = useRef<TextInput>(null);
  const historyTop = useRef(0);
  const [monthCursor, setMonthCursor] = useState<string | null>(null); // null = current
  /** The last saved expense, and the month that was shown before it. */
  const [saved, setSaved] = useState<{ text: string; from: string } | null>(null);
  // The day can change while the app is in the background.
  const [, redraw] = useState({});
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) => { if (state === "active") redraw({}); });
    return () => subscription.remove();
  }, []);
  const showHistory = () => pageRef.current?.scrollTo({ y: historyTop.current, animated: false });
  // The open keyboard takes the lower half of the screen, where the results are.
  useEffect(() => {
    const subscription = Keyboard.addListener("keyboardDidShow", () => { if (searchRef.current?.isFocused()) showHistory(); });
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
      <ScrollView ref={pageRef} keyboardShouldPersistTaps="handled" style={{ backgroundColor: colors.background }} contentContainerStyle={st.wrap}>
        {error && <Text style={{ color: colors.danger }}>{error}</Text>}
        <SyncStatus onlyIfNeeded />

        <Panel>
          <View style={st.monthNav}>
            <Button title="‹" accessibilityLabel="Previous month" onPress={() => setMonthCursor(shiftMonth(shownMonth, -1))} />
            <Text accessibilityRole="header" style={[st.month, { color: colors.text }]}>{monthLabel(shownMonth)}</Text>
            <Button title="›" accessibilityLabel="Next month" onPress={() => setMonthCursor(shiftMonth(shownMonth, 1))} />
          </View>
          <View style={st.monthNumbers}>
            <View style={st.metric}>
              <Text style={[st.metricLabel, { color: colors.muted }]}>Spent</Text>
              <Text style={[st.metricValue, { color: colors.primary }]}>{formatEuros(summary.spent_eur)}</Text>
            </View>
            <View style={st.metric}>
              <Text style={[st.metricLabel, { color: colors.muted }]}>Net</Text>
              <Text style={[st.metricValue, { color: summary.net_eur >= 0 ? colors.success : colors.danger }]}>
                {summary.net_eur >= 0 ? "+" : "−"}{formatEuros(Math.abs(summary.net_eur))}
              </Text>
            </View>
            <View style={st.metric}>
              <Text style={[st.metricLabel, { color: colors.muted }]}>Unallocated · all time</Text>
              <Text style={[st.metricValue, { color: colors.text }]}>{formatEuros(unallocated.unallocated_eur)}</Text>
            </View>
          </View>
          <View style={st.shortcuts}>
            <Button title="Find an expense" onPress={() => { showHistory(); searchRef.current?.focus(); }} />
            {monthCursor !== null && <Button title="Back to current month" onPress={() => setMonthCursor(null)} />}
          </View>
        </Panel>

        <Panel>
          <View style={st.entryTitle}>
            <View style={[st.entryIcon, { backgroundColor: colors.soft }]} importantForAccessibility="no-hide-descendants">
              <Image source={require("./assets/icons/plus.png")} style={st.plus} tintColor={colors.primary} />
            </View>
            <Text accessibilityRole="header" style={[st.sectionTitle, { color: colors.text }]}>Add an entry</Text>
          </View>
          <View style={st.modeRow}>
            {(Object.keys(FORMS) as EntryMode[]).map((value) => (
              <View key={value} style={st.modeChoice}>
                <Button title={FORMS[value].title} selected={mode === value} onPress={() => setMode(value)} />
              </View>
            ))}
          </View>
          <View style={st.field}>
            <Text style={[st.fieldLabel, { color: colors.text }]}>{form.amount}</Text>
            <TextInput
              accessibilityLabel={form.amount}
              accessibilityHint={draft.amountError}
              style={[st.input, st.amountInput, { borderColor: draft.amountError ? colors.danger : colors.border, color: colors.text, backgroundColor: colors.field }]}
              placeholder="0.00"
              placeholderTextColor={colors.muted}
              // On Android only "numeric" offers the minus key.
              keyboardType={mode === "savings" ? "numeric" : "decimal-pad"}
              value={draft.amount}
              onChangeText={(amount) => editDraft({ amount, amountError: undefined })}
            />
          </View>
          {mode === "expense" && (
            <View style={compactFields ? st.fieldRow : st.fieldStack}>
              <View style={[st.field, compactFields && st.fieldHalf]}>
                <Text style={[st.fieldLabel, { color: colors.text }]}>Date</Text>
                <DatePicker label="Date" value={expenseDay} month={shownMonth} today={today} invalid={dateError !== undefined}
                            onChange={(date) => editDraft({ date, dateError: undefined })} />
              </View>
              <View style={[st.field, compactFields && st.fieldHalf]}>
                <Text style={[st.fieldLabel, { color: colors.text }]}>Expense category</Text>
                {categories.length > 0 ? (
                  <CategoryPicker label="Expense category" value={draft.category} categories={categories} onChange={(category) => editDraft({ category })} />
                ) : (
                  <TextInput
                    accessibilityLabel="Expense category"
                    placeholder="Category"
                    placeholderTextColor={colors.muted}
                    style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                    value={draft.category}
                    onChangeText={(category) => editDraft({ category })}
                    autoCapitalize="words"
                  />
                )}
              </View>
            </View>
          )}
          <View style={st.field}>
            <Text style={[st.fieldLabel, { color: colors.text }]}>{form.note}</Text>
            <TextInput
              accessibilityLabel={form.note}
              style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
              value={draft.note}
              onChangeText={(note) => editDraft({ note })}
            />
          </View>
          {/* Next to the button, because an open keyboard can hide the amount field. */}
          {(draft.amountError || (mode === "expense" && dateError) || draft.saveError) && (
            <View style={[st.feedback, { borderLeftColor: colors.danger, backgroundColor: colors.field }]}>
              {draft.amountError && <Text style={{ color: colors.danger }}>{draft.amountError}</Text>}
              {mode === "expense" && dateError && <Text style={{ color: colors.danger }}>{dateError}</Text>}
              {draft.saveError && <Text style={{ color: colors.danger }}>{draft.saveError}</Text>}
            </View>
          )}
          <Button kind="primary" title={form.submit} onPress={submitLedger} />
          {mode === "expense" && saved && (
            <View style={[st.feedback, { borderLeftColor: colors.success, backgroundColor: colors.field }]}>
              <Text style={{ color: colors.success }}>{saved.text}</Text>
              {saved.from !== shownMonth && (
                <Button title={`Back to ${monthLabel(saved.from)}`} onPress={() => showMonth(saved.from)} />
              )}
            </View>
          )}
        </Panel>
        <View onLayout={(event) => { historyTop.current = event.nativeEvent.layout.y; }}>
          <ExpenseHistoryPanel expenses={expenses} month={shownMonth} searchRef={searchRef}
                               onOpen={(id) => openEditor("expense", id)} onCurrentMonth={() => setMonthCursor(null)} />
        </View>
        {inMonthIncomes.length > 0 && (
          <Panel title="Income">
            {[...inMonthIncomes].reverse().map((i) => (
              <Row key={i.id} name={i.source} note={i.createdAt.slice(0, 10)} value={`+€${i.amountEur.toFixed(2)}`} tone="success"
                   onPress={() => openEditor("income", i.id)}>
                <SyncMark table="income" id={i.id} />
              </Row>
            ))}
          </Panel>
        )}
        {inMonthSavings.length > 0 && (
          <Panel title="Savings moves">
            {[...inMonthSavings].reverse().map((s) => (
              <Row key={s.id} name={s.goalName} note={s.createdAt.slice(0, 10)}
                   value={`${s.amountEur >= 0 ? "+" : "−"}€${Math.abs(s.amountEur).toFixed(2)}`}
                   onPress={() => openEditor("savings", s.id)}>
                <SyncMark table="savings" id={s.id} />
              </Row>
            ))}
          </Panel>
        )}
        {accounts.length > 0 && (
          <Panel title="Term accounts">
            {[...accounts].reverse().map((a) => (
              <Row key={a.id} name={a.goalName} note={a.status === "closed" ? "closed" : undefined}
                   value={`€${a.amountEur.toFixed(2)}`} tone={a.status === "closed" ? "muted" : undefined}
                   onPress={() => openEditor("account", a.id)}>
                <SyncMark table="savings_accounts" id={a.id} />
              </Row>
            ))}
          </Panel>
        )}
        {loans.length > 0 && (
          <Panel title="Loans">
            {loans.map((l) => (
              <Row key={l.id} name={l.name} value={`−€${l.principalEur.toFixed(2)}`} tone="danger"
                   onPress={() => openEditor("loan", l.id)}>
                <SyncMark table="loans" id={l.id} />
              </Row>
            ))}
          </Panel>
        )}
        {holdings.length > 0 && (
          <Panel title="Assets, cost basis">
            {holdings.map((h) => (
              <Row key={h.id} name={h.symbol} value={`€${h.costEur.toFixed(2)}`} onPress={() => openEditor("holding", h.id)}>
                <SyncMark table="holdings" id={h.id} />
              </Row>
            ))}
          </Panel>
        )}

        {editSheet}
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { flexGrow: 1, padding: 14, paddingTop: 4, paddingBottom: 20, gap: 12 },
  input: {
    width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  amountInput: { fontSize: 20, fontWeight: "600", fontVariant: ["tabular-nums"] },
  field: { gap: 4 },
  fieldLabel: { fontSize: 13, fontWeight: "600" },
  fieldRow: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  fieldStack: { gap: 10 },
  fieldHalf: { flex: 1 },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 8 },
  month: { flex: 1, fontSize: 18, fontWeight: "700", textAlign: "center" },
  monthNumbers: { flexDirection: "row", flexWrap: "wrap", gap: 8, paddingVertical: 2 },
  metric: { flexGrow: 1, flexBasis: 94, justifyContent: "space-between", gap: 3 },
  metricLabel: { fontSize: 12, fontWeight: "600" },
  metricValue: { fontSize: 17, fontWeight: "700", fontVariant: ["tabular-nums"] },
  shortcuts: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  entryTitle: { flexDirection: "row", alignItems: "center", gap: 8 },
  entryIcon: { width: 28, height: 28, borderRadius: 8, alignItems: "center", justifyContent: "center" },
  plus: { width: 17, height: 17 },
  sectionTitle: { fontSize: 17, fontWeight: "700", flexShrink: 1 },
  modeRow: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  modeChoice: { flexBasis: "30%", flexGrow: 1 },
  feedback: { gap: 6, borderLeftWidth: 3, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8 },
});
