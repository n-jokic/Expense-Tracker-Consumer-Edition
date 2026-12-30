import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Alert, KeyboardAvoidingView, Modal, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { changedFields, deletionFields, expenseToFields, holdingDeletionFields,
  incomeToFields, loanDeletionFields, loanToFields, savingsEntryToFields,
  termAccountToFields } from "../core/src/pushmap";
import { estimateEur, isEstimated, originalAmount } from "../core/src/conversion";
import { formatAmount } from "../core/src/displayMoney";
import { SUPPORTED_CURRENCIES } from "../core/src/money";
import { dayLabel, monthLabel, parseDate } from "../core/src/periods";
import { useApp } from "./AppProvider";
import { CategoryPicker, SubcategoryPicker } from "./CategoryPicker";
import { DatePicker } from "./DatePicker";
import { DATED, FORMS, MAX_TEXT, readAmount, readEditedAmount } from "./entryDraft";
import { takeNewer, type Shown } from "./newerValues";
import type { Expense } from "./store";
import { useThemeColors } from "./theme";
import { Button } from "./ui";

const TABLES = { expense: "expenses", income: "income", savings: "savings", account: "savings_accounts", loan: "loans", holding: "holdings" };
const NOT_YET = "Not saved yet.";

/** The sheet that edits or deletes one stored record. It opens over the current
 *  screen, so that screen keeps its position and its filters. */
export function useEditSheet() {
  const colors = useThemeColors();
  const { store, expenses, incomes, savings, accounts, loans, holdings, refreshLedger, saveChange, newIds, bootstrap, pending } = useApp();
  const categories = bootstrap?.taxonomy.categories ?? [];
  const [editing, setEditing] = useState<
    { kind: keyof typeof TABLES; id: string } | null
  >(null);
  const [editAmount, setEditAmount] = useState("");
  /** The stored values that the user has seen: from when the sheet opened, or from the last sync since then. */
  const [shown, setShown] = useState<Shown | null>(null);
  const openedAmount = shown?.amount ?? 0;
  /** Values of the PC that a save would replace, and that the user has not seen yet. */
  const [newer, setNewer] = useState<Record<string, string>>({});
  const [amountError, setAmountError] = useState<string>();
  const [saveError, setSaveError] = useState<string>();
  const savingRef = useRef(false);
  const [editCurrency, setEditCurrency] = useState("EUR");
  const [editDate, setEditDate] = useState("");
  const [editLabel, setEditLabel] = useState(""); // category / source / goal
  /** The stored expense behind `shown`. */
  const [opened, setOpened] = useState<Expense | null>(null);
  const [editSubcategory, setEditSubcategory] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editNotes, setEditNotes] = useState("");

  /** The values of a stored entry that the sheet shows. */
  const readStored = (kind: keyof typeof TABLES, id: string): { values: Shown; expense?: Expense } | undefined => {
    const values = (amount: number, label: string, date = ""): Shown => ({ amount, label, date: date.slice(0, 10), currency: "EUR", subcategory: "", description: "", notes: "" });
    if (kind === "expense") {
      const e = expenses.find((x) => x.id === id);
      return e && { expense: e, values: { amount: e.amount ?? e.amountEur, date: e.createdAt.slice(0, 10), currency: e.currency, label: e.category,
        subcategory: e.subcategory ?? "", description: e.description, notes: e.notes ?? "" } };
    } else if (kind === "income") {
      const i = incomes.find((x) => x.id === id);
      return i && { values: values(i.amountEur, i.source, i.createdAt) };
    } else if (kind === "savings") {
      const s = savings.find((x) => x.id === id);
      return s && { values: values(s.amountEur, s.goalName, s.createdAt) };
    } else if (kind === "account") {
      const a = accounts.find((x) => x.id === id);
      return a && { values: values(a.amountEur, a.goalName) };
    } else if (kind === "loan") {
      const l = loans.find((x) => x.id === id);
      return l && { values: values(l.principalEur, l.name) };
    }
    const h = holdings.find((x) => x.id === id);
    return h && { values: values(h.costEur, h.symbol) };
  };
  const show = (stored: NonNullable<ReturnType<typeof readStored>>, inputs: Omit<Shown, "amount"> & { amount: string }) => {
    setShown(stored.values);
    setOpened(stored.expense ?? null);
    setEditAmount(inputs.amount);
    setEditDate(inputs.date);
    setEditCurrency(inputs.currency);
    setEditLabel(inputs.label);
    setEditSubcategory(inputs.subcategory);
    setEditDescription(inputs.description);
    setEditNotes(inputs.notes);
  };

  const openEditor = (kind: keyof typeof TABLES, id: string) => {
    const stored = readStored(kind, id);
    if (!stored) return;
    show(stored, { ...stored.values, amount: String(stored.values.amount) });
    setNewer({});
    setAmountError(undefined);
    setSaveError(undefined);
    setEditing({ kind, id });
  };

  const kind = editing?.kind ?? "expense";
  // A sync can give the open entry another id, or remove it. Then this is the new id, or undefined.
  const stored: { id: string }[] = { expense: expenses, income: incomes, savings, account: accounts, loan: loans, holding: holdings }[kind];
  const id = editing ? [editing.id, newIds[`${TABLES[kind]}:${editing.id}`]].find((x) => stored.some((entry) => entry.id === x)) : undefined;
  const labelName = kind === "expense" ? "Expense category" : FORMS[kind].text;

  // Runs when a sync brings new values for the open entry.
  useEffect(() => {
    const current = id === undefined ? undefined : readStored(kind, id);
    if (!current || !shown) return;
    const result = takeNewer(shown, current.values, { amount: editAmount, date: editDate, currency: editCurrency, label: editLabel,
      subcategory: editSubcategory, description: editDescription, notes: editNotes }, labelName.replace(" (optional)", ""), newer);
    show(current, result.typed);
    setNewer(result.newer);
    // The question can name an older value of the PC.
    if (Object.keys(result.newer).length) setSaveError((error) => error?.startsWith(NOT_YET) ? undefined : error);
  }, [id, expenses, incomes, savings, accounts, loans, holdings]);

  // The PC refuses another amount or day for an entry that it manages, and its deletion. It also
  // refuses another name for such an income entry. Before the first sync after an app update the
  // phone knows only the moves of term deposits.
  const move = kind === "savings" ? savings.find((x) => x.id === id) : undefined;
  const managed = kind === "income" ? incomes.find((x) => x.id === id)?.managedBy : move?.managedBy ?? (move?.termTransfer ? "term deposit" : null);
  const readOnly = Boolean(managed) && kind === "income";

  const newCurrency = kind === "expense" && opened?.amount != null && editCurrency !== opened.currency;
  // With a new currency the amount is sent again, so it must be one that the PC accepts.
  const typed = managed ? { amount: openedAmount } : newCurrency ? readAmount(editAmount, kind) : readEditedAmount(editAmount, openedAmount, kind);
  // Amount and currency change together, or both stay as they are stored.
  const newMoney = opened?.amount != null && (newCurrency || typed.amount !== opened.amount);
  const conversion = estimateEur(bootstrap, typed.amount ?? 0, editCurrency, parseDate("today"));

  /** The sheet stays open until the end, so that a failed save cannot look like a good one. */
  const close = () => { if (!savingRef.current) setEditing(null); };
  const showError = (text: string) => {
    setSaveError(text);
    AccessibilityInfo.announceForAccessibility(text);
  };
  const change = (failed: string, ...entry: Parameters<typeof saveChange>) => {
    savingRef.current = true;
    saveChange(...entry).then(() => {
      setEditing(null);
      void refreshLedger();
    }, (e: unknown) => {
      showError(`${failed} (${e instanceof Error ? e.message : String(e)})`);
      void refreshLedger(); // if a sync changed the entry, the next try finds it
    }).finally(() => { savingRef.current = false; });
  };

  const saveEdit = () => {
    if (!editing || !store || savingRef.current) return;
    setSaveError(undefined);
    if (!id) {
      showError("Not saved. This entry was deleted on the PC, and a sync removed it from this phone. Your text stays here until you close this sheet.");
      return;
    }
    if (Object.keys(newer).length) { // the next Save replaces what the user has now seen
      showError(`${NOT_YET} The PC changed this entry while you edited it. On the PC now: ${Object.entries(newer).map(([name, value]) => `${name}: ${value}`).join("; ")}. Save again to replace this with your change, or cancel to keep it.`);
      setNewer({});
      return;
    }
    const { amount, error } = typed;
    if (amount === undefined) { // the sheet stays open and shows why
      setAmountError(error);
      AccessibilityInfo.announceForAccessibility(`Not saved. ${error}`);
      return;
    }
    // An input the user did not touch must keep its exact stored value.
    const amountOr = (old: number) => amount === openedAmount ? old : amount;
    const labelOr = (old: string, fallback: string) => editLabel === old ? old : editLabel.trim() || fallback;
    // The stored day can be a full timestamp, so it changes only with the day.
    const dayOr = (old: string) => managed || editDate === shown?.date ? old : editDate;
    const failed = "Not saved, and not sent to the PC. Your change is still here, so you can try again.";
    const saveFields = (table: string, id: string, before: Record<string, unknown>, after: Record<string, unknown>,
                        write: Parameters<typeof saveChange>[3]) => {
      const fields = changedFields(table, before, after);
      if (Object.keys(fields).length) change(failed, table, id, fields, write);
      else setEditing(null);
    };
    if (editing.kind === "expense") {
      const e = expenses.find((x) => x.id === id);
      if (!e || !opened) return;
      if (newMoney && conversion.eur === null) { // the sheet stays open and shows why
        AccessibilityInfo.announceForAccessibility(`Not saved. ${conversion.text}`);
        return;
      }
      const moved = editLabel !== opened.category || editSubcategory !== (opened.subcategory ?? "");
      const ue = {
        ...e, ...(newMoney && conversion.eur !== null ? { amount, currency: editCurrency, amountEur: conversion.eur } : {}),
        createdAt: dayOr(e.createdAt), category: moved ? editLabel.trim() : e.category, subcategory: moved ? editSubcategory : e.subcategory,
        description: editDescription === opened.description ? e.description : editDescription.trim(),
        notes: editNotes === (opened.notes ?? "") ? e.notes : editNotes.trim(),
      };
      saveFields("expenses", e.id, expenseToFields(e), expenseToFields(ue), (s) => s.updateExpense(ue));
    } else if (editing.kind === "income") {
      const i = incomes.find((x) => x.id === id);
      if (!i) return;
      const ui = { ...i, amountEur: amountOr(i.amountEur), source: labelOr(i.source, "Income"), createdAt: dayOr(i.createdAt) };
      saveFields("income", i.id, incomeToFields(i), incomeToFields(ui), (s) => s.updateIncome(ui));
    } else if (editing.kind === "savings") {
      const s = savings.find((x) => x.id === id);
      if (!s) return;
      const us = { ...s, amountEur: amountOr(s.amountEur), goalName: labelOr(s.goalName, "Goal"), createdAt: dayOr(s.createdAt) };
      saveFields("savings", s.id, savingsEntryToFields(s), savingsEntryToFields(us), (s) => s.updateSavings(us));
    } else if (editing.kind === "account") {
      const a = accounts.find((x) => x.id === id);
      if (!a) return;
      const ua = { ...a, amountEur: amountOr(a.amountEur), goalName: labelOr(a.goalName, "Deposit") };
      saveFields("savings_accounts", a.id, termAccountToFields(a), termAccountToFields(ua), (s) => s.updateAccount(ua));
    } else if (editing.kind === "loan") {
      const l = loans.find((x) => x.id === id);
      if (!l) return;
      const ul = { ...l, principalEur: amountOr(l.principalEur), name: labelOr(l.name, "Loan") };
      saveFields("loans", l.id, loanToFields(l), loanToFields(ul), (s) => s.updateLoan(ul));
    } else if (editing.kind === "holding") {
      const h = holdings.find((x) => x.id === id);
      if (!h) return;
      const updated = {
        ...h,
        symbol: editLabel.trim().toUpperCase() || "ASSET",
      };
      change(failed, "holdings", h.id, { symbol: updated.symbol }, (s) => s.updateHolding(updated));
    }
  };

  const deleteRow = () => {
    if (!editing || !store || savingRef.current) return;
    setSaveError(undefined);
    const failed = "Not deleted, and not sent to the PC. You can try again.";
    if (!id) {
      showError("This entry is already deleted. It was deleted on the PC, and a sync removed it from this phone.");
      return;
    }
    const now = new Date().toISOString();
    if (editing.kind === "expense") change(failed, "expenses", id, deletionFields(now), (s) => s.deleteExpense(id));
    else if (editing.kind === "income") change(failed, "income", id, deletionFields(now), (s) => s.deleteIncome(id));
    else if (editing.kind === "savings") change(failed, "savings", id, deletionFields(now), (s) => s.deleteSavings(id));
    else if (editing.kind === "account") change(failed, "savings_accounts", id, deletionFields(now), (s) => s.deleteAccount(id));
    else if (editing.kind === "loan") {
      const l = loans.find((x) => x.id === id);
      if (l) change(failed, "loans", id, loanDeletionFields(l.name, now), (s) => s.deleteLoan(id));
    } else {
      const h = holdings.find((x) => x.id === id);
      if (h) change(failed, "holdings", id, holdingDeletionFields(h.symbol, now), (s) => s.deleteHolding(id));
    }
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

  /** What the sheet says about the EUR value of an expense. */
  const valueNote = () => {
    if (editing?.kind !== "expense" || !opened) return null;
    const value = formatAmount(opened.amountEur, "EUR");
    if (opened.amount == null) return `This expense is in ${opened.currency}, and its original amount is not on this phone yet. Its value is ${value}. Sync with the PC to see and change the amount.`;
    if (newMoney) {
      const relabeled = editCurrency !== opened.currency && typed.amount === opened.amount
        ? `The number is not converted: ${originalAmount(opened.amount, opened.currency)} becomes ${originalAmount(opened.amount, editCurrency)}.` : null;
      return [relabeled, typed.amount !== undefined || conversion.eur === null ? conversion.text : null].filter(Boolean).join(" ") || null;
    }
    if (opened.currency === "EUR") return null;
    const estimated = pending.some((change) => change.id === opened.id && isEstimated(change));
    return estimated ? `Value: about ${value}, estimated by this phone. The PC calculates the final value at the sync.`
      : editDate !== shown?.date ? `Value on the PC: ${value}. The PC can change it at the sync, because the rate of the new day can be different.`
      : `Value on the PC: ${value}. It stays the same when you change only the category or the text.`;
  };
  const note = valueNote();
  const missingRate = newMoney && conversion.eur === null;
  const newMonth = shown && editDate.slice(0, 7) !== shown.date.slice(0, 7);
  const dayNote = newMonth && !managed ? `This ${DATED[kind]} moves from ${monthLabel(shown.date)} to ${monthLabel(editDate)}.${
      kind === "expense" && opened?.recTemplateId ? " It pays a recurring bill, so the bill then counts as paid in the new month." : ""}` : null;
  const amountLabel = kind === "expense" ? `Amount (${editCurrency})` : FORMS[kind].amount;
  const editTitle = kind === "savings" ? "savings move" : kind === "account" ? "term account" : kind;
  const editSheet = (
    <Modal visible={editing !== null} transparent animationType="slide" onRequestClose={close}>
      <KeyboardAvoidingView behavior="padding" style={st.sheetWrap}>
        <SafeAreaView edges={["bottom", "left", "right"]} accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
          {/* The buttons stay visible when the fields need more space than the screen has. */}
          <ScrollView style={st.scroll} contentContainerStyle={st.content} keyboardShouldPersistTaps="handled">
            <View style={st.field}>
              <Text accessibilityRole="header" style={[st.h1, { color: colors.text }]}>{readOnly ? "Income" : `Edit ${editTitle}`}</Text>
            </View>
            {managed && (
              <Text style={{ color: colors.muted }}>
                The PC app made this entry ({managed}). {readOnly ? "You cannot change or delete it on this phone." : "On this phone you can change only its goal name."}
              </Text>
            )}
            {DATED[kind] && editDate !== "" && (
              <View style={st.field}>
                <Text style={[st.label, { color: colors.text }]}>Date</Text>
                {managed ? <Text style={{ color: colors.text }}>{dayLabel(shown?.date ?? editDate)}</Text> : (
                  <DatePicker label={`Edit ${editTitle} date`} value={editDate} month={editDate.slice(0, 7)} today={parseDate("today")}
                              invalid={false} onChange={setEditDate} />
                )}
                {dayNote && <Text style={{ color: colors.muted }}>{dayNote}</Text>}
              </View>
            )}
            {editing?.kind === "holding" ? (
              <Text style={{ color: colors.muted }}>Edit quantity and cost basis on desktop to preserve the original position and currency.</Text>
            ) : editing?.kind === "expense" && opened?.amount == null ? null : (
              <View style={st.field}>
                <Text style={[st.label, { color: colors.text }]}>{amountLabel}</Text>
                {managed ? <Text style={[st.amount, { color: colors.text }]}>{formatAmount(openedAmount, "EUR")}</Text> : <TextInput
                  accessibilityLabel={amountLabel}
                  accessibilityHint={amountError}
                  style={[st.input, st.amount, { borderColor: amountError ? colors.danger : colors.border, color: colors.text, backgroundColor: colors.field }]}
                  // On Android only "numeric" offers the minus key.
                  keyboardType={kind === "savings" ? "numeric" : "decimal-pad"}
                  value={editAmount}
                  onChangeText={(text) => { setEditAmount(text); setAmountError(undefined); }}
                />}
              </View>
            )}
            {editing?.kind === "expense" && opened?.amount != null && (
              <View style={st.field}>
                <Text style={[st.label, { color: colors.text }]}>Currency</Text>
                <CategoryPicker label="Edit expense currency" title="Choose a currency" value={editCurrency}
                                categories={Object.keys(SUPPORTED_CURRENCIES)} onChange={setEditCurrency} />
              </View>
            )}
            {note && <Text style={{ color: missingRate ? colors.danger : colors.muted }}>{note}</Text>}
            <View style={st.field}>
              <Text style={[st.label, { color: colors.text }]}>{readOnly ? labelName.replace(" (optional)", "") : labelName}</Text>
              {editing?.kind === "expense" && categories.length > 0 ? (
                <CategoryPicker label="Edit expense category" value={editLabel} categories={categories}
                                onChange={(category) => { if (category !== editLabel) setEditSubcategory(""); setEditLabel(category); }} />
              ) : readOnly ? <Text style={{ color: colors.text }}>{shown?.label}</Text> : <TextInput
                accessibilityLabel={labelName}
                style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                value={editLabel}
                onChangeText={setEditLabel}
                autoCapitalize="words"
              />}
            </View>
            {editing?.kind === "expense" && opened && (
              <>
                {opened.notes != null && (
                  <SubcategoryPicker label="Edit expense subcategory" value={editSubcategory} choices={bootstrap?.taxonomy.subcategories[editLabel]}
                                     onChange={setEditSubcategory} />
                )}
                <View style={st.field}>
                  <Text style={[st.label, { color: colors.text }]}>Description (optional)</Text>
                  <TextInput
                    accessibilityLabel="Edit expense description"
                    style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                    value={editDescription}
                    onChangeText={setEditDescription}
                    // A longer text from the PC must not be cut.
                    maxLength={Math.max(MAX_TEXT, opened.description.length)}
                  />
                </View>
                {opened.notes == null ? (
                  <Text style={{ color: colors.muted }}>The subcategory and the notes of this expense are not on this phone yet. Sync with the PC to see and change them.</Text>
                ) : (
                  <View style={st.field}>
                    <Text style={[st.label, { color: colors.text }]}>Notes (optional)</Text>
                    <TextInput
                      accessibilityLabel="Edit expense notes"
                      style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                      value={editNotes}
                      onChangeText={setEditNotes}
                      maxLength={Math.max(MAX_TEXT, opened.notes.length)}
                      multiline
                    />
                  </View>
                )}
              </>
            )}
          </ScrollView>
          <View style={[st.footer, { borderTopColor: colors.border }]}>
            {amountError && <Text style={{ color: colors.danger }}>{amountError}</Text>}
            {saveError && <Text style={{ color: colors.danger }}>{saveError}</Text>}
            <View style={st.actions}>
              {!managed && <Button title="Delete" kind="danger" onPress={confirmDelete} />}
              <View style={st.mainActions}>
                <Button title={readOnly ? "Close" : "Cancel"} onPress={close} />
                {!readOnly && <Button kind="primary" title="Save" onPress={saveEdit} />}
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
