import { useEffect, useMemo, useState, type Ref } from "react";
import { AccessibilityInfo, Image, Pressable, StyleSheet, Text, TextInput, View, type ImageSourcePropType } from "react-native";

import { monthLabel } from "../core/src/periods";
import { CategoryPicker } from "./CategoryPicker";
import { useDisplayMoney } from "./CurrencyWarning";
import { ALL_CATEGORIES, categoryNames, expenseNote, findExpenses, inMonth, resultText } from "./expenseHistory";
import type { Expense } from "./store";
import { SyncMark } from "./SyncStatus";
import { useThemeColors } from "./theme";
import { Button, Panel } from "./ui";

const PAGE = 50;
const expenseIcon = require("../assets/icons/activity.png");
const categoryIcons = new Map<string, { image: ImageSourcePropType; tone: "blue" | "teal" | "purple" | "primary" }>([
  ["Housing & Utilities", { image: require("../assets/icons/home.png"), tone: "blue" }],
  ["Groceries", { image: expenseIcon, tone: "teal" }],
  ["Dining Out", { image: expenseIcon, tone: "primary" }],
  ["Transport", { image: expenseIcon, tone: "blue" }],
  ["Travel", { image: require("../assets/icons/plan.png"), tone: "purple" }],
  ["Health", { image: expenseIcon, tone: "teal" }],
  ["Entertainment", { image: expenseIcon, tone: "purple" }],
  ["Shopping", { image: expenseIcon, tone: "primary" }],
  ["Fees & Taxes", { image: require("../assets/icons/wealth.png"), tone: "blue" }],
  ["Loans & Debt", { image: require("../assets/icons/wealth.png"), tone: "blue" }],
]);

function ExpenseRow({ expense, note, amount, onOpen }: { expense: Expense; note: string; amount: string; onOpen: () => void }) {
  const colors = useThemeColors();
  const icon = categoryIcons.get(expense.category);
  const tone = icon ? colors[icon.tone] : colors.muted;
  return (
    <Pressable accessibilityRole="button" accessibilityHint="Opens the expense editor" onPress={onOpen}
               style={({ pressed }) => [st.row, { borderTopColor: colors.border, backgroundColor: pressed ? colors.field : colors.surface }]}>
      <View style={[st.iconBadge, { backgroundColor: `${tone}1A` }]} importantForAccessibility="no-hide-descendants" accessibilityElementsHidden>
        <Image source={icon?.image ?? expenseIcon} tintColor={tone} style={st.expenseIcon} />
      </View>
      <View style={st.rowText}>
        <Text numberOfLines={2} style={[st.rowName, { color: colors.text }]}>{expense.description || expense.category || "Expense"}</Text>
        <Text style={[st.rowNote, { color: colors.muted }]}>{note}</Text>
        <SyncMark table="expenses" id={expense.id} />
      </View>
      <Text style={[st.rowAmount, { color: colors.text }]}>{amount}</Text>
    </Pressable>
  );
}

/** The stored expenses of the shown month or of all months, with a search that needs no network. */
export function ExpenseHistoryPanel({ expenses, month, firstCategory = ALL_CATEGORIES, searchRef, onOpen, onCurrentMonth }: {
  expenses: Expense[];
  /** YYYY-MM */
  month: string;
  /** The category filter at the start. */
  firstCategory?: string;
  searchRef: Ref<TextInput>;
  onOpen: (id: string) => void;
  onCurrentMonth: () => void;
}) {
  const colors = useThemeColors();
  const { currency, expenseMoney } = useDisplayMoney();
  const [text, setText] = useState("");
  const [category, setCategory] = useState(firstCategory);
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
    <Panel>
      <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>Expense history</Text>
      <TextInput
        ref={searchRef}
        accessibilityLabel="Search expenses by description, notes or category"
        style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
        placeholder="Search description, notes, category"
        placeholderTextColor={colors.muted}
        returnKeyType="search"
        autoCorrect={false}
        value={text}
        onChangeText={setText}
      />
      <View style={st.buttons}>
        <View style={st.scope}><Button title={monthLabel(month)} selected={!allMonths} onPress={() => setAllMonths(false)} /></View>
        <View style={st.scope}><Button title="All months" selected={allMonths} onPress={() => setAllMonths(true)} /></View>
        {(filtered || allMonths) && (
          <Button title="Reset" accessibilityLabel="Clear the search and show the current month" onPress={() => {
            setText(""); setCategory(ALL_CATEGORIES); setAllMonths(false); onCurrentMonth();
          }} />
        )}
      </View>
      <CategoryPicker label="Category filter" title="Filter by category" value={category} categories={names} onChange={setCategory} />
      <Text style={[st.result, { color: colors.muted }]}>{result}</Text>
      <View>
        {found.slice(0, limit).map((expense) => (
          <ExpenseRow key={expense.id} expense={expense} note={expenseNote(expense, currency)} amount={expenseMoney(expense)} onOpen={() => onOpen(expense.id)} />
        ))}
      </View>
      {found.length > limit && (
        <Button title={`Show more (${found.length - limit} left)`} onPress={() => setLimit(limit + PAGE)} />
      )}
    </Panel>
  );
}

const st = StyleSheet.create({
  title: { fontSize: 17, fontWeight: "700" },
  input: { width: "100%", minHeight: 44, borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 8 },
  buttons: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  scope: { flexGrow: 1 },
  result: { fontSize: 13 },
  row: { minHeight: 53, flexDirection: "row", alignItems: "center", paddingVertical: 8, gap: 8, borderTopWidth: StyleSheet.hairlineWidth },
  iconBadge: { width: 32, height: 32, borderRadius: 9, alignItems: "center", justifyContent: "center" },
  expenseIcon: { width: 18, height: 18 },
  rowText: { flex: 1, gap: 2 },
  rowName: { fontSize: 15, fontWeight: "600" },
  rowNote: { fontSize: 12 },
  rowAmount: { flexShrink: 1, maxWidth: "40%", textAlign: "right", fontSize: 15, fontWeight: "700", fontVariant: ["tabular-nums"] },
});
