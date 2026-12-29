import { useEffect, useMemo, useState, type Ref } from "react";
import { AccessibilityInfo, StyleSheet, Text, TextInput, View } from "react-native";

import type { RejectedEntry } from "../core/src/sync";
import { monthLabel } from "../core/src/periods";
import { CategoryPicker } from "./CategoryPicker";
import { ALL_CATEGORIES, categoryNames, findExpenses, inMonth, resultText } from "./expenseHistory";
import type { Expense } from "./store";
import { useThemeColors } from "./theme";
import { Button, Panel, Row } from "./ui";

const PAGE = 50;

/** The stored expenses of the shown month or of all months, with a search that needs no network. */
export function ExpenseHistoryPanel({ expenses, rejected, month, searchRef, onOpen, onCurrentMonth }: {
  expenses: Expense[];
  rejected: RejectedEntry[];
  /** YYYY-MM */
  month: string;
  searchRef: Ref<TextInput>;
  onOpen: (id: string) => void;
  onCurrentMonth: () => void;
}) {
  const colors = useThemeColors();
  const [text, setText] = useState("");
  const [category, setCategory] = useState(ALL_CATEGORIES);
  const [allMonths, setAllMonths] = useState(false);
  const [limit, setLimit] = useState(PAGE);

  const names = useMemo(() => categoryNames(expenses, category), [expenses, category]);
  const everywhere = useMemo(() => findExpenses(expenses, text, category), [expenses, text, category]);
  const found = allMonths ? everywhere : inMonth(everywhere, month);
  const filtered = text.trim() !== "" || category !== ALL_CATEGORIES;
  const result = resultText(found.length, everywhere.length - found.length, filtered, allMonths ? null : monthLabel(month));

  useEffect(() => setLimit(PAGE), [text, category, allMonths, month]);
  // Waits for a pause in the typing, so that a screen reader does not read each step.
  useEffect(() => {
    if (!filtered && !allMonths) return;
    const timer = setTimeout(() => AccessibilityInfo.announceForAccessibility(result), 600);
    return () => clearTimeout(timer);
  }, [result, filtered, allMonths]);

  return (
    <Panel title="Expenses">
      <TextInput
        ref={searchRef}
        accessibilityLabel="Search expenses by note or category"
        style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
        placeholder="Search note or category"
        placeholderTextColor={colors.muted}
        returnKeyType="search"
        autoCorrect={false}
        value={text}
        onChangeText={setText}
      />
      <CategoryPicker label="Category filter" value={category} categories={names} onChange={setCategory} />
      <View style={st.buttons}>
        <Button title={monthLabel(month)} selected={!allMonths} onPress={() => setAllMonths(false)} />
        <Button title="All months" selected={allMonths} onPress={() => setAllMonths(true)} />
        {(filtered || allMonths) && (
          <Button title="Reset" accessibilityLabel="Clear the search and show the current month" onPress={() => {
            setText(""); setCategory(ALL_CATEGORIES); setAllMonths(false); onCurrentMonth();
          }} />
        )}
      </View>
      <Text style={{ color: colors.muted }}>{result}</Text>
      {found.slice(0, limit).map((e) => (
        <Row key={e.id} name={e.note || e.category || "Expense"} value={`€${e.amountEur.toFixed(2)}`}
             note={`${e.createdAt.slice(0, 10)}${e.note && e.category ? ` · ${e.category}` : ""}`}
             onPress={() => onOpen(e.id)}>
          {rejected.filter((r) => r.table === "expenses" && r.id === e.id).map((r) => (
            <Text key={r.id} style={{ color: colors.danger }}>Not accepted by the PC: {r.error}. Tap to correct.</Text>
          ))}
        </Row>
      ))}
      {found.length > limit && (
        <Button title={`Show more (${found.length - limit} left)`} onPress={() => setLimit(limit + PAGE)} />
      )}
    </Panel>
  );
}

const st = StyleSheet.create({
  input: { width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 8 },
  buttons: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
});
