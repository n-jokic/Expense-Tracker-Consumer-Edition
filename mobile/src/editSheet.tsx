import { useState } from "react";
import { Alert, KeyboardAvoidingView, Modal, Platform, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { changedFields, deletionFields, expenseToFields, holdingDeletionFields,
  incomeToFields, loanDeletionFields, loanToFields, savingsEntryToFields,
  termAccountToFields } from "../core/src/pushmap";
import { pyRound } from "../core/src/money";
import { dayLabel } from "../core/src/periods";
import { useApp } from "./AppProvider";
import { CategoryPicker } from "./CategoryPicker";
import { useThemeColors } from "./theme";
import { Button } from "./ui";

/** The sheet that edits or deletes one stored record. It opens over the current
 *  screen, so that screen keeps its position and its filters. */
export function useEditSheet() {
  const colors = useThemeColors();
  const { store, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, queue, bootstrap } = useApp();
  const categories = bootstrap?.taxonomy.categories ?? [];
  const [editing, setEditing] = useState<
    { kind: "expense" | "income" | "savings" | "account" | "loan" | "holding"; id: string } | null
  >(null);
  const [editAmount, setEditAmount] = useState("");
  const [amountError, setAmountError] = useState<string | null>(null);
  const [editLabel, setEditLabel] = useState(""); // category / source / goal
  const [editNote, setEditNote] = useState("");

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
    setAmountError(null);
    setEditing({ kind, id });
  };

  const saveEdit = () => {
    if (!editing || !store) return;
    const eur = Number(editAmount.replace(",", "."));
    if (editing.kind !== "holding" && (!Number.isFinite(eur) || (editing.kind === "savings" ? eur === 0 : eur <= 0))) {
      setAmountError(editing.kind === "savings" ? "Enter a nonzero amount in euros." : "Enter an amount greater than zero.");
      return;
    }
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
    if (!editing || !store) return;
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

  const editedDay = editing?.kind === "expense" ? expenses.find((x) => x.id === editing.id)?.createdAt.slice(0, 10) : undefined;
  const labelName = editing?.kind === "expense" ? "Category" : editing?.kind === "income" ? "Source"
    : editing?.kind === "savings" ? "Goal" : editing?.kind === "holding" ? "Symbol"
    : editing?.kind === "loan" ? "Loan name" : "Goal / deposit name";
  const editTitle = editing?.kind === "savings" ? "savings move" : editing?.kind === "account" ? "term account" : editing?.kind;
  const editSheet = (
    <Modal visible={editing !== null} transparent animationType="slide" onRequestClose={() => setEditing(null)}>
      <KeyboardAvoidingView style={st.sheetWrap} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <SafeAreaView edges={["bottom", "left", "right"]} accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
          <ScrollView keyboardShouldPersistTaps="handled" style={st.scroll} contentContainerStyle={st.content}>
            <View style={st.field}>
              <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>Edit {editTitle}</Text>
              {editedDay && <Text style={[st.date, { color: colors.muted }]}>{dayLabel(editedDay)}</Text>}
            </View>
            {editing?.kind === "holding" ? (
              <Text style={{ color: colors.muted }}>Edit quantity and cost basis on desktop to preserve the original position and currency.</Text>
            ) : (
              <View style={st.field}>
                <Text style={[st.label, { color: colors.text }]}>Amount (EUR)</Text>
                <TextInput
                  accessibilityLabel="Edit amount in euros"
                  accessibilityHint={amountError ?? undefined}
                  style={[st.input, st.amount, { borderColor: amountError ? colors.danger : colors.border, color: colors.text, backgroundColor: colors.field }]}
                  keyboardType={editing?.kind === "savings" ? "numeric" : "decimal-pad"}
                  value={editAmount}
                  onChangeText={(amount) => { setEditAmount(amount); setAmountError(null); }}
                />
              </View>
            )}
            <View style={st.field}>
              <Text style={[st.label, { color: colors.text }]}>{labelName}</Text>
              {editing?.kind === "expense" && categories.length > 0 ? (
                <CategoryPicker label="Edit expense category" value={editLabel} categories={categories} onChange={setEditLabel} />
              ) : (
                <TextInput
                  accessibilityLabel={`Edit ${labelName.toLowerCase()}`}
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  value={editLabel}
                  onChangeText={setEditLabel}
                  autoCapitalize="words"
                />
              )}
            </View>
            {editing?.kind === "expense" && (
              <View style={st.field}>
                <Text style={[st.label, { color: colors.text }]}>Expense note</Text>
                <TextInput
                  accessibilityLabel="Edit expense note"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  value={editNote}
                  onChangeText={setEditNote}
                />
              </View>
            )}
          </ScrollView>
          <View style={[st.footer, { borderTopColor: colors.border }]}>
            {amountError && <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={{ color: colors.danger }}>{amountError}</Text>}
            <View style={st.actions}>
              <Button title="Delete" kind="danger" onPress={confirmDelete} />
              <View style={st.mainActions}>
                <Button title="Cancel" onPress={() => setEditing(null)} />
                <Button kind="primary" title="Save" onPress={saveEdit} />
              </View>
            </View>
          </View>
        </SafeAreaView>
      </KeyboardAvoidingView>
    </Modal>
  );
  return { openEditor, editSheet };
}

const st = StyleSheet.create({
  h1: { fontSize: 21, fontWeight: "700" },
  date: { fontSize: 14 },
  field: { gap: 4 },
  label: { fontSize: 13, fontWeight: "600" },
  input: {
    width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  amount: { fontSize: 18, fontWeight: "600", fontVariant: ["tabular-nums"] },
  actions: { flexDirection: "row", justifyContent: "space-between", flexWrap: "wrap", gap: 8 },
  mainActions: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  scroll: { flexGrow: 0, flexShrink: 1 },
  content: { gap: 10, padding: 16 },
  footer: { borderTopWidth: StyleSheet.hairlineWidth, padding: 12, gap: 6 },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { maxHeight: "92%", borderTopLeftRadius: 18, borderTopRightRadius: 18 },
});
