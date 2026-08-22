/**
 * Phase-0 walking skeleton: local account, offline expense logging, list view.
 * Fully autonomous (no network, no PC). Encrypted-at-rest persistence is the
 * very next increment (mobile/plan.md Workstream A).
 */
import React, { useEffect, useState } from "react";
import {
  Button, KeyboardAvoidingView, Platform, SafeAreaView, ScrollView,
  StyleSheet, Text, TextInput, View,
} from "react-native";
import { StatusBar } from "expo-status-bar";

import { Account, Expense, openStore } from "./src/store";

const store = openStore();

export default function App() {
  const [account, setAccount] = useState<Account | null>(null);
  const [name, setName] = useState("");
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    store.getAccount().then(setAccount);
  }, []);

  const refreshExpenses = () => {
    store.listExpenses().then(setExpenses);
  };
  useEffect(refreshExpenses, [account]);

  if (!account) {
    return (
      <SafeAreaView style={s.center}>
        <Text style={s.h1}>Expense Tracker</Text>
        <Text style={s.muted}>Local account (stays on this phone)</Text>
        <TextInput
          style={s.input}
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

  const logExpense = () => {
    const eur = Number(amount.replace(",", "."));
    if (!Number.isFinite(eur) || eur <= 0) return;
    store
      .addExpense({
        id: String(Date.now()),
        amountEur: Math.round(eur * 100) / 100,
        currency: "EUR",
        note: note.trim(),
        createdAt: new Date().toISOString(),
      })
      .then(() => {
        setAmount("");
        setNote("");
        refreshExpenses();
      });
  };

  return (
    <KeyboardAvoidingView
      style={{ flex: 1 }}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <SafeAreaView style={s.wrap}>
        <Text style={s.h1}>Hi, {account.name}</Text>
        <Text style={s.muted}>Offline-first ledger — sync arrives later</Text>
        <View style={s.form}>
          <TextInput
            style={[s.input, s.grow]}
            placeholder="Amount (EUR)"
            keyboardType="decimal-pad"
            value={amount}
            onChangeText={setAmount}
          />
          <TextInput
            style={[s.input, s.grow]}
            placeholder="Note (optional)"
            value={note}
            onChangeText={setNote}
          />
          <Button title="Log" onPress={logExpense} />
        </View>
        <ScrollView style={s.list}>
          {expenses.length === 0 && (
            <Text style={s.muted}>Nothing logged yet.</Text>
          )}
          {[...expenses].reverse().map((e) => (
            <Text key={e.id} style={s.row}>
              €{e.amountEur.toFixed(2)}
              {e.note ? ` — ${e.note}` : ""}
            </Text>
          ))}
        </ScrollView>
        <StatusBar style="auto" />
      </SafeAreaView>
    </KeyboardAvoidingView>
  );
}

const s = StyleSheet.create({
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
});
