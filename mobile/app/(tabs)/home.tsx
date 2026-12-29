import { useRouter } from "expo-router";
import { Image, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { unallocatedBreakdown } from "../../core/src/invariant.ts";
import { expenseSummary } from "../../core/src/summary.ts";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { useEditSheet } from "../../src/editSheet";
import { newestFirst } from "../../src/expenseHistory";
import { SyncMark, SyncStatus } from "../../src/SyncStatus";
import { useThemeColors } from "../../src/theme";
import { Bar, Panel, Row } from "../../src/ui";

const numberSetting = (value: unknown) => Number.isFinite(Number(value)) ? Number(value) : 0;

export default function HomeScreen() {
  const colors = useThemeColors();
  const router = useRouter();
  const { accounts, bootstrap, expenses, holdings, incomes, loans, savings } = useApp();
  const { openEditor, editSheet } = useEditSheet();
  const { money } = useDisplayMoney();
  const settings = bootstrap?.settings ?? {};
  const summary = expenseSummary({
    expenses: expenses.map((row) => ({ date: row.createdAt.slice(0, 10), amount_eur: row.amountEur, category: row.category })),
    income: incomes.map((row) => ({ date: row.createdAt.slice(0, 10), actual_eur: row.amountEur })),
    budgets: bootstrap?.budgets ?? [],
    settings: {
      fun_money: numberSetting(settings.fun_money),
      monthly_budget: numberSetting(settings.monthly_budget),
    },
  }, "current");
  const cash = unallocatedBreakdown({
    income: incomes.map((row) => ({ actual_eur: row.amountEur })),
    expenses: expenses.map((row) => ({ amount_eur: row.amountEur })),
    savings: savings.map((row) => ({ deposited_eur: row.amountEur })),
    accounts: accounts.map((row) => ({ amount_eur: row.amountEur, status: row.status })),
    loans: loans.map((row) => ({ principal_eur: row.principalEur })),
    holdings: holdings.map((row) => ({ cost_eur: row.costEur })),
  });
  const hasBudget = summary.budget_total_eur > 0;
  const left = summary.budget_remaining_eur;
  const now = new Date();
  const daysLeft = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate() - now.getDate() + 1;
  const numbers: Array<[string, number]> = [
    ["Income", summary.income_eur], ["Spending", summary.spent_eur],
    ["Net cash flow", summary.net_eur], ["Unallocated", cash.unallocated_eur],
  ];
  // An entry has only a day. Within one day the last added comes first.
  const recent = newestFirst(expenses).slice(0, 5);

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={styles.page}>
        <SyncStatus />
        <CurrencyWarning />
        <Panel title={!hasBudget ? "Spent this month" : left < 0 ? "Over budget this month" : "Left to spend this month"}>
          <Text style={[styles.hero, { color: hasBudget && left < 0 ? colors.danger : colors.text }]}>
            {money(hasBudget ? Math.abs(left) : summary.spent_eur)}
          </Text>
          {hasBudget ? (
            <>
              <Bar part={summary.budget_spent_eur / summary.budget_total_eur} over={left < 0} />
              <Text style={{ color: colors.muted }}>
                {money(summary.budget_spent_eur)} of {money(summary.budget_total_eur)} spent
                {left > 0 ? ` · ${money(left / daysLeft)} a day` : ""}
              </Text>
            </>
          ) : (
            <Text style={{ color: colors.muted }}>Set a budget on the PC and sync to see what is left to spend.</Text>
          )}
        </Panel>
        <View style={styles.numbers}>
          {numbers.map(([label, value]) => (
            <View key={label} accessible accessibilityLabel={`${label} ${money(value)}`}
                  style={[styles.number, { backgroundColor: colors.surface }]}>
              <Text style={{ color: colors.muted }}>{label}</Text>
              <Text style={[styles.metric, { color: value < 0 ? colors.danger : colors.text }]}>
                {money(value)}
              </Text>
            </View>
          ))}
        </View>
        <Panel title="Recent activity">
          {recent.length === 0 && <Text style={{ color: colors.muted }}>No expenses logged yet.</Text>}
          {recent.map((row) => (
            <Row key={row.id} name={row.description || row.category || "Expense"} value={money(row.amountEur)}
                 note={`${row.createdAt.slice(0, 10)}${row.description && row.category ? ` · ${row.category}` : ""}`}
                 onPress={() => openEditor("expense", row.id)}>
              <SyncMark table="expenses" id={row.id} />
            </Row>
          ))}
        </Panel>
      </ScrollView>
      {editSheet}
      <Pressable accessibilityRole="button" accessibilityLabel="Add an entry"
                 style={[styles.add, { backgroundColor: colors.primary }]} onPress={() => router.push("/(tabs)/ledger")}>
        <Image source={require("../../assets/icons/plus.png")} style={{ width: 24, height: 24 }} tintColor={colors.onPrimary} />
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, paddingBottom: 88, gap: 12 },
  hero: { fontSize: 40, fontWeight: "600", letterSpacing: -0.5, fontVariant: ["tabular-nums"] },
  numbers: { flexDirection: "row", flexWrap: "wrap", gap: 12 },
  // A long amount makes its card wider, up to the whole row, so that the number is not split.
  number: { flexGrow: 1, minWidth: "45%", maxWidth: "100%", borderRadius: 14, padding: 16, gap: 4 },
  metric: { fontSize: 20, fontWeight: "600", fontVariant: ["tabular-nums"] },
  add: { position: "absolute", right: 16, bottom: 16, width: 56, height: 56, borderRadius: 16, alignItems: "center", justifyContent: "center", elevation: 4 },
});
