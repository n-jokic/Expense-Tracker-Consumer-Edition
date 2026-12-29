/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network or PC required) with encrypted local storage.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo, AppState, Keyboard, KeyboardAvoidingView, Platform, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { useLocalSearchParams } from "expo-router";
import { StatusBar } from "expo-status-bar";

import { useApp } from "./src/AppProvider";
import { CategoryPicker, SubcategoryPicker } from "./src/CategoryPicker";
import { CurrencyWarning, useDisplayMoney } from "./src/CurrencyWarning";
import { DatePicker } from "./src/DatePicker";
import { useEditSheet } from "./src/editSheet";
import { clearSaved, EMPTY_DRAFTS, entryDay, FORMS, MAX_TEXT, readAmount, type EntryDraft, type EntryMode } from "./src/entryDraft";
import { ExpenseHistoryPanel } from "./src/ExpenseHistoryPanel";
import { estimateEur } from "./core/src/conversion";
import { formatAmount } from "./core/src/displayMoney";
import { unallocatedBreakdown } from "./core/src/invariant";
import { expenseToFields, incomeToFields, loanToFields, newHoldingFields, savingsEntryToFields,
  termAccountToFields } from "./core/src/pushmap";
import { SUPPORTED_CURRENCIES } from "./core/src/money";
import { dayLabel, monthBounds, monthLabel, parseDate, shiftMonth } from "./core/src/periods";
import { expenseSummary } from "./core/src/summary";
import { SyncMark, SyncStatus } from "./src/SyncStatus";
import { useThemeColors } from "./src/theme";
import { Button, Panel, Row } from "./src/ui";

/** The last link from Insights that was opened. The lock screen removes this page, and the link must not open again after it. */
let usedLink: string | undefined;

export default function App() {
  const colors = useThemeColors();
  const { store, account, error, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, saveNew, loadDraft, keepDraft, bootstrap } = useApp();
  // The PC's list. Before the first pairing it is unknown, so the category is free text.
  const categories = bootstrap?.taxonomy.categories ?? [];
  const [mode, setMode] = useState<EntryMode>("expense");
  const [drafts, setDrafts] = useState(EMPTY_DRAFTS);
  const draft = drafts[mode];
  const form = FORMS[mode];
  const currency = mode === "expense" ? draft.currency ?? "EUR" : "EUR";
  const amountLabel = mode === "expense" ? `Amount (${currency})` : form.amount;
  const editDraft = (change: Partial<EntryDraft>) => {
    setSaved(null);
    setDrafts((all) => ({ ...all, [mode]: { ...all[mode], ...change } }));
  };
  const savingRef = useRef(false);
  const { openEditor, editSheet } = useEditSheet();
  const { money } = useDisplayMoney();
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
  // An expense that waits for an exchange rate is stored, with each later change.
  const waitingRef = useRef(false);
  useEffect(() => {
    void loadDraft().then((kept) => {
      if (!kept) return;
      waitingRef.current = true;
      setDrafts((all) => all.expense === EMPTY_DRAFTS.expense ? { ...all, expense: kept } : all);
    });
  }, [loadDraft]);
  useEffect(() => {
    if (waitingRef.current) void keepDraft({ ...drafts.expense, amountError: undefined, dateError: undefined, saveError: undefined });
  }, [drafts.expense, keepDraft]);
  // Reads the clock again, because midnight can pass between the last draw and a tap.
  const showMonth = (month: string) => setMonthCursor(parseDate("today").startsWith(month) ? null : month);
  const showHistory = () => pageRef.current?.scrollTo({ y: historyTop.current, animated: false });
  // The open keyboard takes the lower half of the screen, where the results are.
  useEffect(() => {
    const subscription = Keyboard.addListener("keyboardDidShow", () => { if (searchRef.current?.isFocused()) showHistory(); });
    return () => subscription.remove();
  }, []);
  // Insights opens one category of one month. `at` is new for each tap. For a moment, the page
  // follows the list while the page is drawn again.
  const link = useLocalSearchParams<{ category?: string; month?: string; at?: string }>();
  const [opened, setOpened] = useState<{ at: string; category?: string } | null>(null);
  const followRef = useRef(false);
  useEffect(() => {
    if (!link.at || link.at === usedLink || !/^\d{4}-(0[1-9]|1[0-2])$/.test(link.month ?? "")) return;
    usedLink = link.at;
    setOpened({ at: link.at, category: link.category });
    showMonth(link.month!);
    followRef.current = true;
    showHistory();
    setTimeout(() => { followRef.current = false; }, 1000);
  }, [link.at]);
  if (!store || !account) return null;

  const bounds = monthBounds(monthCursor ?? "current");
  const shownMonth = bounds.start.slice(0, 7);
  const today = parseDate("today");
  const expenseDay = entryDay(drafts.expense.date, shownMonth, today);
  const dateError = expenseDay ? undefined : drafts.expense.dateError;
  const typed = readAmount(draft.amount, mode).amount;
  const conversion = estimateEur(bootstrap, typed ?? 0, currency, today);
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
    const { amount, error: amountError } = readAmount(draft.amount, mode);
    const missingDay = mode === "expense" && !expenseDay ? "Choose the day of this expense." : undefined;
    if (amount === undefined || missingDay) {
      editDraft({ amountError, dateError: missingDay, saveError: undefined });
      AccessibilityInfo.announceForAccessibility([amountError, missingDay].filter(Boolean).join(" "));
      return;
    }
    const { eur, text: rateText } = estimateEur(bootstrap, amount, currency, today);
    if (eur === null) {
      // Nothing is saved. The day is kept too, because "today" can be another day after the sync.
      waitingRef.current = true;
      editDraft({ date: expenseDay, amountError: undefined, dateError: undefined, saveError: "Not saved yet. Your text stays here, also after a restart of the app." });
      AccessibilityInfo.announceForAccessibility(`Not saved yet. ${rateText}`);
      return;
    }
    const text = draft.text.trim();
    const category = draft.category.trim();
    // The user can change the type, or type again, before the save ends.
    const onSaved = () => {
      setDrafts((all) => ({ ...all, [mode]: clearSaved(all[mode], draft) }));
      refreshLedger();
      if (mode === "expense" && waitingRef.current) {
        waitingRef.current = false;
        void keepDraft(null);
      }
      if (mode !== "expense" || !expenseDay) return;
      const about = currency === "EUR" ? "" : ` (about ${formatAmount(eur, "EUR")})`;
      const text = `Saved ${formatAmount(amount, currency)}${about} on ${dayLabel(expenseDay)}.`;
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
        loanToFields({ name: text || "Loan", principalEur: eur }),
        (s) => s.addLoan({
          id: loanId,
          name: text || "Loan",
          principalEur: eur,
          status: "active", // the value the PC gives a new loan
        }));
      return;
    }
    if (mode === "holding") {
      const holdingId = String(Date.now());
      const holding = {
        id: holdingId,
        symbol: text.toUpperCase() || "ASSET",
        costEur: eur,
      };
      add("holdings", holdingId, { ...newHoldingFields(holding), quantity: 1 },
        (s) => s.addHolding({ ...holding, quantity: 1 }));
      return;
    }
    if (mode === "account") {
      const acctId = String(Date.now());
      add("savings_accounts", acctId,
        termAccountToFields({ goalName: text || "Deposit", amountEur: eur, status: "active" }),
        (s) => s.addAccount({
          id: acctId,
          goalName: text || "Deposit",
          amountEur: eur,
          status: "active",
        }));
      return;
    }
    if (mode === "savings") {
      const savId = String(Date.now());
      add("savings", savId,
        savingsEntryToFields({ goalName: text || "Goal", amountEur: eur, createdAt: new Date().toISOString().slice(0, 10) }),
        (s) => s.addSavings({
          id: savId,
          goalName: text || "Goal",
          amountEur: eur,
          createdAt: new Date().toISOString(),
        }));
      return;
    }
    if (mode === "income") {
      const incId = String(Date.now());
      add("income", incId,
        incomeToFields({ source: text || "Income", amountEur: eur, createdAt: new Date().toISOString().slice(0, 10) }),
        (s) => s.addIncome({
          id: incId,
          source: text || "Income",
          amountEur: eur,
          createdAt: new Date().toISOString(),
        }));
      return;
    }
    if (!expenseDay) return;
    const expense = { id: String(Date.now()), amount, amountEur: eur, currency, category,
      subcategory: draft.subcategory ?? "", description: text, notes: (draft.notes ?? "").trim(), createdAt: expenseDay, recTemplateId: "" };
    add("expenses", expense.id, expenseToFields(expense), (s) => s.addExpense(expense));
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1 }}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <ScrollView ref={pageRef} onTouchStart={() => { followRef.current = false; }} keyboardShouldPersistTaps="handled" style={{ backgroundColor: colors.background }} contentContainerStyle={st.wrap}>
        {error && <Text style={{ color: colors.danger }}>{error}</Text>}
        <SyncStatus onlyIfNeeded />
        <CurrencyWarning />

        <View style={st.monthNav}>
          <Button title="‹" accessibilityLabel="Previous month" onPress={() => setMonthCursor(shiftMonth(shownMonth, -1))} />
          <Text style={[st.month, { color: colors.text }]}>{monthLabel(shownMonth)}</Text>
          <Button title="›" accessibilityLabel="Next month" onPress={() => setMonthCursor(shiftMonth(shownMonth, 1))} />
        </View>
        <Panel>
          <View style={st.monthNumbers}>
            <Text style={[st.summaryLine, { color: colors.text }]}>Spent {money(summary.spent_eur)}</Text>
            <Text style={[st.summaryLine, { color: summary.net_eur >= 0 ? colors.success : colors.danger }]}>
              Net {summary.net_eur >= 0 ? "+" : ""}{money(summary.net_eur)}
            </Text>
          </View>
          <Text style={{ color: colors.muted }}>Unallocated {money(unallocated.unallocated_eur)}</Text>
          {(monthCursor !== null) && (
            <Text accessibilityRole="button" accessibilityLabel="Back to current month" style={{ color: colors.primary }} onPress={() => setMonthCursor(null)}>Back to current month</Text>
          )}
          <Button title="Find an expense" onPress={() => { showHistory(); searchRef.current?.focus(); }} />
        </Panel>

        <Panel title="Add an entry">
          <View style={st.modeRow}>
            {(Object.keys(FORMS) as EntryMode[]).map((value) => (
              <Button key={value} title={FORMS[value].title} selected={mode === value} onPress={() => setMode(value)} />
            ))}
          </View>
          <View style={st.field}>
            <Text style={{ color: colors.text }}>{amountLabel}</Text>
            <TextInput
              accessibilityLabel={amountLabel}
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
              <Text style={{ color: colors.text }}>Currency</Text>
              <CategoryPicker label="Currency" title="Choose a currency" value={currency} categories={Object.keys(SUPPORTED_CURRENCIES)}
                              onChange={(currency) => editDraft({ currency, saveError: undefined })} />
              {conversion.text && (conversion.eur === null || typed !== undefined) && (
                <Text style={{ color: conversion.eur === null ? colors.danger : colors.muted }}>{conversion.text}</Text>
              )}
            </View>
          )}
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
                <CategoryPicker label="Expense category" value={draft.category} categories={categories}
                                onChange={(category) => editDraft({ category, subcategory: category === draft.category ? draft.subcategory : undefined })} />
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
          {mode === "expense" && (
            <SubcategoryPicker label="Expense subcategory" value={draft.subcategory ?? ""} choices={bootstrap?.taxonomy.subcategories[draft.category]}
                               onChange={(subcategory) => editDraft({ subcategory })} />
          )}
          <View style={st.field}>
            <Text style={{ color: colors.text }}>{form.text}</Text>
            <TextInput
              accessibilityLabel={form.text}
              style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
              value={draft.text}
              onChangeText={(text) => editDraft({ text })}
              maxLength={mode === "expense" ? MAX_TEXT : undefined}
            />
          </View>
          {mode === "expense" && (
            <View style={st.field}>
              <Text style={{ color: colors.text }}>Notes (optional)</Text>
              <TextInput
                accessibilityLabel="Notes (optional)"
                style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                value={draft.notes ?? ""}
                onChangeText={(notes) => editDraft({ notes })}
                maxLength={MAX_TEXT}
                multiline
              />
            </View>
          )}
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
        <View onLayout={(event) => {
          historyTop.current = event.nativeEvent.layout.y;
          if (followRef.current) showHistory();
        }}>
          <ExpenseHistoryPanel key={opened?.at} firstCategory={opened?.category} expenses={expenses} month={shownMonth} searchRef={searchRef}
                               onOpen={(id) => openEditor("expense", id)} onCurrentMonth={() => setMonthCursor(null)} />
        </View>
        {inMonthIncomes.length > 0 && (
          <Panel title="Income">
            {[...inMonthIncomes].reverse().map((i) => (
              <Row key={i.id} name={i.source} note={i.createdAt.slice(0, 10)} value={`+${money(i.amountEur)}`} tone="success"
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
                   value={`${s.amountEur >= 0 ? "+" : ""}${money(s.amountEur)}`}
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
                   value={money(a.amountEur)} tone={a.status === "closed" ? "muted" : undefined}
                   onPress={() => openEditor("account", a.id)}>
                <SyncMark table="savings_accounts" id={a.id} />
              </Row>
            ))}
          </Panel>
        )}
        {loans.length > 0 && (
          <Panel title="Loans">
            {loans.map((l) => (
              <Row key={l.id} name={l.name} value={money(-l.principalEur)} tone="danger"
                   onPress={() => openEditor("loan", l.id)}>
                <SyncMark table="loans" id={l.id} />
              </Row>
            ))}
          </Panel>
        )}
        {holdings.length > 0 && (
          <Panel title="Assets, cost basis">
            {holdings.map((h) => (
              <Row key={h.id} name={h.symbol} value={money(h.costEur)} onPress={() => openEditor("holding", h.id)}>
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
  wrap: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
  input: {
    width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  field: { gap: 4 },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { fontSize: 17, fontWeight: "600", flexGrow: 1, textAlign: "center" },
  monthNumbers: { flexDirection: "row", justifyContent: "space-between" },
  summaryLine: { fontSize: 18, fontWeight: "600" },
  modeRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
});
