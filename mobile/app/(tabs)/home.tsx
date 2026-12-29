import { useRouter } from "expo-router";
import { useMemo } from "react";
import { Image, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { unallocatedBreakdown } from "../../core/src/invariant.ts";
import { monthLabel, parseDate } from "../../core/src/periods.ts";
import { expenseSummary } from "../../core/src/summary.ts";
import { useEditSheet } from "../../src/editSheet";
import { newestFirst } from "../../src/expenseHistory";
import { formatEuros } from "../../src/planWealth";
import { SpendingPace } from "../../src/SpendingCharts";
import { analyzeSpending } from "../../src/spendingAnalysis";
import { SyncMark, SyncStatus } from "../../src/SyncStatus";
import { useThemeColors } from "../../src/theme";
import { Bar, Panel, Row } from "../../src/ui";

const numberSetting = (value: unknown) => Number.isFinite(Number(value)) ? Number(value) : 0;

export default function HomeScreen() {
  const colors = useThemeColors();
  const router = useRouter();
  const { accounts, bootstrap, expenses, holdings, incomes, loans, savings } = useApp();
  const { openEditor, editSheet } = useEditSheet();
  const today = parseDate("today");
  const spending = useMemo(() => analyzeSpending(expenses, today), [expenses, today]);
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
  const saved = savings.reduce((sum, row) => !row.termTransfer && row.createdAt.slice(0, 7) === summary.month
    ? sum + row.amountEur : sum, 0);
  const numbers: Array<[string, number, string]> = [
    ["Income", summary.income_eur, colors.teal],
    hasBudget ? ["Spending", summary.spent_eur, colors.orange] : ["Net to savings", saved, colors.purple],
    ["Net cash flow", summary.net_eur, colors.blue], ["Unallocated · all time", cash.unallocated_eur, colors.orange],
  ];
  // An entry has only a day. Within one day the last added comes first.
  const recent = newestFirst(expenses).slice(0, 5);

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={styles.page}>
        <SyncStatus />
        <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
          <View style={styles.heroHead}>
            <View style={styles.heading}>
              <Text style={[styles.period, { color: colors.muted }]}>{monthLabel(summary.month)}</Text>
              <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>
                {!hasBudget ? "Spent this month" : left < 0 ? "Over budget this month" : "Left to spend this month"}
              </Text>
            </View>
            <Pressable accessibilityRole="button" accessibilityLabel="Add an entry"
              style={({ pressed }) => [styles.add, { backgroundColor: colors.primary, opacity: pressed ? 0.7 : 1 }]}
              onPress={() => router.push("/(tabs)/ledger")}>
              <Image source={require("../../assets/icons/plus.png")} style={{ width: 24, height: 24 }} tintColor={colors.onPrimary} />
            </Pressable>
          </View>
          <Text style={[styles.hero, { color: hasBudget && left < 0 ? colors.danger : colors.text }]}>
            {formatEuros(hasBudget ? Math.abs(left) : summary.spent_eur)}
          </Text>
          {hasBudget && (
            <>
              <Bar part={summary.budget_spent_eur / summary.budget_total_eur} over={left < 0} />
              <Text style={{ color: colors.muted }}>
                {formatEuros(summary.budget_spent_eur)} of {formatEuros(summary.budget_total_eur)} net spent
                {left > 0 ? ` · ${formatEuros(left / daysLeft)} a day` : ""}
              </Text>
            </>
          )}
        </View>
        <SpendingPace key={spending.currentMonth} data={spending} />
        <View style={styles.numbers}>
          {numbers.map(([label, value, tint]) => (
            <View key={label} accessible accessibilityLabel={`${label} ${formatEuros(value)}`}
                  style={[styles.number, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <View style={styles.metricLabel}>
                <View style={[styles.metricMark, { backgroundColor: tint }]} />
                <Text style={{ color: colors.muted, flexShrink: 1 }}>{label}</Text>
              </View>
              <Text style={[styles.metric, { color: value < 0 ? colors.danger : colors.text }]}>
                {formatEuros(value)}
              </Text>
            </View>
          ))}
        </View>
        <Panel title="Recent activity">
          {recent.length === 0 && <Text style={{ color: colors.muted }}>No expenses logged yet.</Text>}
          {recent.map((row) => (
            <Row key={row.id} name={row.note || row.category || "Expense"} value={formatEuros(row.amountEur)}
                 note={`${row.createdAt.slice(0, 10)}${row.note && row.category ? ` · ${row.category}` : ""}`}
                 onPress={() => openEditor("expense", row.id)}>
              <SyncMark table="expenses" id={row.id} />
            </Row>
          ))}
        </Panel>
      </ScrollView>
      {editSheet}
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, paddingBottom: 24, gap: 12 },
  summary: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 18, padding: 16, gap: 6 },
  heroHead: { flexDirection: "row", alignItems: "center", gap: 12 },
  heading: { flex: 1, gap: 3 },
  title: { fontSize: 18, fontWeight: "700", letterSpacing: -0.35 },
  period: { fontSize: 13, fontWeight: "500" },
  hero: { fontSize: 40, fontWeight: "700", letterSpacing: -1.4, fontVariant: ["tabular-nums"] },
  numbers: { flexDirection: "row", flexWrap: "wrap", gap: 9 },
  number: { flexGrow: 1, flexBasis: "45%", borderRadius: 14, borderWidth: StyleSheet.hairlineWidth, padding: 12, gap: 4 },
  metricLabel: { flexDirection: "row", alignItems: "center", gap: 6 },
  metricMark: { width: 6, height: 6, borderRadius: 3 },
  metric: { fontSize: 20, fontWeight: "600", fontVariant: ["tabular-nums"] },
  add: { width: 48, height: 48, borderRadius: 15, alignItems: "center", justifyContent: "center" },
});
