/**
 * Phase-0 walking skeleton, ledger increment: month-navigable summary header
 * (parity math from mobile/core) + offline expense logging + filtered list.
 * Fully autonomous (no network, no PC). Encrypted persistence is the next
 * increment (mobile/plan.md Workstream A).
 */
import React, { useEffect, useState } from "react";
import {
  Button, KeyboardAvoidingView, Platform, SafeAreaView, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { Account, Expense, Income, SavingsEntry, openStore } from "./src/store";
import { unallocatedBreakdown } from "./core/src/invariant";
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
  const [mode, setMode] = useState<"expense" | "income" | "savings">("expense");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [category, setCategory] = useState("");
  const [monthCursor, setMonthCursor] = useState<string | null>(null); // null = current

  useEffect(() => {
    store.getAccount().then(setAccount);
  }, []);

  const refreshLedger = () => {
    store.listExpenses().then(setExpenses);
    store.listIncomes().then(setIncomes);
    store.listSavings().then(setSavings);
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
    accounts: [],
    loans: [],
    holdings: [],
  });
  const goalMap = new Map<string, number>();
  for (const s of savings) {
    goalMap.set(s.goalName, (goalMap.get(s.goalName) || 0) + s.amountEur);
  }
  const goalBalances = [...goalMap].map(([goal, balance]) => ({ goal, balance }));
  const inMonth = expenses.filter((e) => {
    const d = e.createdAt.slice(0, 10);
    return d >= bounds.start && d < bounds.end;
  });
  const monthLabel = MONTH_NAMES[Number(bounds.start.slice(5, 7)) - 1] +
    " " + bounds.start.slice(0, 4);

  const submitLedger = () => {
    if (mode === "savings") {
      const eur = Number(amount.replace(",", "."));
      if (!Number.isFinite(eur) || eur === 0) return;
      store
        .addSavings({
          id: String(Date.now()),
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
      store
        .addIncome({
          id: String(Date.now()),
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
    store
      .addExpense({
        id: String(Date.now()),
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
        <Text style={st.muted}>Offline-first ledger — sync arrives later</Text>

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
        </View>
        <View style={st.form}>
          <TextInput
            style={[st.input, st.grow]}
            placeholder={
              mode === "expense" ? "Amount (EUR)" :
              mode === "income" ? "Amount received (EUR)" :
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
          <Button title={mode === "savings" ? "Move" : mode === "income" ? "Log income" : "Log"} onPress={submitLedger} />
        </View>
        <ScrollView style={st.list}>
          {inMonth.length === 0 && (
            <Text style={st.muted}>Nothing logged this month.</Text>
          )}
          {[...inMonth].reverse().map((e) => (
            <Text key={e.id} style={st.row}>
              €{e.amountEur.toFixed(2)}{e.category ? ` · ${e.category}` : ""}
              {e.note ? ` — ${e.note}` : ""}
            </Text>
          ))}
        </ScrollView>
        <StatusBar style="auto" />
      </SafeAreaView>
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  wrap: { flex: 1, padding: 16, gap: 8 },
  center: { flex: 1, justifyContent: "center", padding: 24, gap: 12 },
  h1: { fontSize: 22, fontWeight: "700" },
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
});
