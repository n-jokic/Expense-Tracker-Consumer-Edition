import { useState } from "react";
import { Alert, KeyboardAvoidingView, Modal, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";

import { changedFields, deletionFields, expenseToFields, holdingDeletionFields,
  incomeToFields, loanDeletionFields, loanToFields, savingsEntryToFields,
  termAccountToFields } from "../core/src/pushmap";
import { pyRound } from "../core/src/money";
import { dayLabel } from "../core/src/periods";
import { useApp } from "./AppProvider";
import { CategoryPicker, SubcategoryPicker } from "./CategoryPicker";
import { MAX_TEXT } from "./entryDraft";
import type { Expense } from "./store";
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
  const [editLabel, setEditLabel] = useState(""); // category / source / goal
  /** The expense as it was when the sheet opened. A sync can change the stored one. */
  const [opened, setOpened] = useState<Expense | null>(null);
  const [editSubcategory, setEditSubcategory] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editNotes, setEditNotes] = useState("");

  const openEditor = (
    kind: "expense" | "income" | "savings" | "account" | "loan" | "holding",
    id: string,
  ) => {
    if (kind === "expense") {
      const e = expenses.find((x) => x.id === id);
      if (!e) return;
      setEditAmount(String(e.amountEur));
      setEditLabel(e.category);
      setEditSubcategory(e.subcategory ?? "");
      setEditDescription(e.description);
      setEditNotes(e.notes ?? "");
      setOpened(e);
    } else if (kind === "income") {
      const i = incomes.find((x) => x.id === id);
      if (!i) return;
      setEditAmount(String(i.amountEur));
      setEditLabel(i.source);
    } else if (kind === "savings") {
      const s = savings.find((x) => x.id === id);
      if (!s) return;
      setEditAmount(String(s.amountEur));
      setEditLabel(s.goalName);
    } else if (kind === "account") {
      const a = accounts.find((x) => x.id === id);
      if (!a) return;
      setEditAmount(String(a.amountEur));
      setEditLabel(a.goalName);
    } else if (kind === "loan") {
      const l = loans.find((x) => x.id === id);
      if (!l) return;
      setEditAmount(String(l.principalEur));
      setEditLabel(l.name);
    } else if (kind === "holding") {
      const h = holdings.find((x) => x.id === id);
      if (!h) return;
      setEditAmount(String(h.costEur));
      setEditLabel(h.symbol);
    }
    setEditing({ kind, id });
  };

  const saveEdit = () => {
    if (!editing || !store) return;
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
      if (!e || !opened) return;
      // Compared with what the user saw, so that a value that a sync brought meanwhile stays.
      const amountEur = eur === opened.amountEur ? e.amountEur : pyRound(eur, 2);
      const moved = editLabel !== opened.category || editSubcategory !== (opened.subcategory ?? "");
      const ue = {
        ...e, amountEur, currency: amountEur === e.amountEur ? e.currency : "EUR",
        category: moved ? editLabel.trim() : e.category, subcategory: moved ? editSubcategory : e.subcategory,
        description: editDescription === opened.description ? e.description : editDescription.trim(),
        notes: editNotes === (opened.notes ?? "") ? e.notes : editNotes.trim(),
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
  const editSheet = (
    <Modal visible={editing !== null} transparent animationType="slide" onRequestClose={() => setEditing(null)}>
      <KeyboardAvoidingView behavior="padding" style={st.sheetWrap}>
        <View accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
          <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>
            Edit {editing?.kind === "expense" ? "expense" : editing?.kind === "income" ? "income" : editing?.kind === "savings" ? "savings move" : editing?.kind === "account" ? "term account" : editing?.kind}
          </Text>
          {editedDay ? <Text style={{ color: colors.muted }}>{dayLabel(editedDay)}</Text> : null}
          {/* The buttons stay visible when the fields need more space than the screen has. */}
          <ScrollView style={{ flexGrow: 0 }} contentContainerStyle={{ gap: 10 }} keyboardShouldPersistTaps="handled">
            {editing?.kind === "holding" ? (
              <Text style={{ color: colors.muted }}>Edit quantity and cost basis on desktop to preserve the original position and currency.</Text>
            ) : (
              <View style={{ gap: 4 }}>
                <Text style={{ color: colors.text }}>Amount (EUR)</Text>
                <TextInput
                  accessibilityLabel="Edit amount in euros"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  keyboardType="decimal-pad"
                  value={editAmount}
                  onChangeText={setEditAmount}
                />
              </View>
            )}
            {editing?.kind === "expense" && categories.length > 0 ? (
              <CategoryPicker label="Edit expense category" value={editLabel} categories={categories}
                              onChange={(category) => { if (category !== editLabel) setEditSubcategory(""); setEditLabel(category); }} />
            ) : <TextInput
              accessibilityLabel="Edit record label"
              style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
              placeholder={editing?.kind === "expense" ? "Category" : editing?.kind === "income" ? "Source" : editing?.kind === "savings" ? "Goal" : editing?.kind === "holding" ? "Symbol" : editing?.kind === "loan" ? "Loan name" : "Goal / deposit name"}
              placeholderTextColor={colors.muted}
              value={editLabel}
              onChangeText={setEditLabel}
              autoCapitalize="words"
            />}
            {editing?.kind === "expense" && opened && (
              <>
                {opened.notes != null && (
                  <SubcategoryPicker label="Edit expense subcategory" value={editSubcategory} choices={bootstrap?.taxonomy.subcategories[editLabel]}
                                     onChange={setEditSubcategory} />
                )}
                <Text style={{ color: colors.text }}>Description (optional)</Text>
                <TextInput
                  accessibilityLabel="Edit expense description"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  value={editDescription}
                  onChangeText={setEditDescription}
                  // A longer text from the PC must not be cut.
                  maxLength={Math.max(MAX_TEXT, opened.description.length)}
                />
                {opened.notes == null ? (
                  <Text style={{ color: colors.muted }}>The subcategory and the notes of this expense are not on this phone yet. Sync with the PC to see and change them.</Text>
                ) : (
                  <>
                    <Text style={{ color: colors.text }}>Notes (optional)</Text>
                    <TextInput
                      accessibilityLabel="Edit expense notes"
                      style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                      value={editNotes}
                      onChangeText={setEditNotes}
                      maxLength={Math.max(MAX_TEXT, opened.notes.length)}
                      multiline
                    />
                  </>
                )}
              </>
            )}
          </ScrollView>
          <View style={st.actions}>
            <Button kind="primary" title="Save" onPress={saveEdit} />
            <Button title="Delete" kind="danger" onPress={confirmDelete} />
            <Button title="Cancel" onPress={() => setEditing(null)} />
          </View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
  return { openEditor, editSheet };
}

const st = StyleSheet.create({
  h1: { fontSize: 20, fontWeight: "600" },
  input: {
    width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { maxHeight: "90%", padding: 20, gap: 10, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
});
