import { useRouter } from "expo-router";
import { Button, ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { unallocatedBreakdown } from "../../core/src/invariant.ts";
import { expenseSummary } from "../../core/src/summary.ts";
import { useThemeColors } from "../../src/theme";

const numberSetting = (value: unknown) => Number.isFinite(Number(value)) ? Number(value) : 0;

export default function HomeScreen() {
  const colors = useThemeColors();
  const router = useRouter();
  const { account, accounts, bootstrap, expenses, holdings, incomes, loans, savings } = useApp();
  const settings = bootstrap?.settings ?? {};
  const summary = expenseSummary({
    expenses: expenses.map((row) => ({ date: row.createdAt.slice(0, 10), amount_eur: row.amountEur, category: row.category })),
    income: incomes.map((row) => ({ date: row.createdAt.slice(0, 10), actual_eur: row.amountEur })),
    budgets: [],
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
  const card = [styles.card, { backgroundColor: colors.surface, borderColor: colors.border }];

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Hi, {account?.name ?? "there"}</Text>
      <Text style={{ color: colors.muted }}>Your private, encrypted overview for this month.</Text>
      <View style={styles.metrics}>
        <View style={card} accessible accessibilityLabel={`Spent this month €${summary.spent_eur.toFixed(2)}`}>
          <Text style={{ color: colors.muted }}>Spent</Text>
          <Text style={[styles.metric, { color: colors.text }]}>€{summary.spent_eur.toFixed(2)}</Text>
        </View>
        <View style={card} accessible accessibilityLabel={`Net cash flow €${summary.net_eur.toFixed(2)}`}>
          <Text style={{ color: colors.muted }}>Net cash flow</Text>
          <Text style={[styles.metric, { color: summary.net_eur >= 0 ? colors.success : colors.danger }]}>€{summary.net_eur.toFixed(2)}</Text>
        </View>
        <View style={card} accessible accessibilityLabel={`Unallocated funds €${cash.unallocated_eur.toFixed(2)}`}>
          <Text style={{ color: colors.muted }}>Unallocated</Text>
          <Text style={[styles.metric, { color: cash.unallocated_eur >= 0 ? colors.text : colors.danger }]}>€{cash.unallocated_eur.toFixed(2)}</Text>
        </View>
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>This month</Text>
        <Text style={{ color: colors.muted }}>Income €{summary.income_eur.toFixed(2)}</Text>
        <Text style={{ color: colors.muted }}>
          {summary.top_category
            ? `Top category ${summary.top_category.category} · €${summary.top_category.amount_eur.toFixed(2)}`
            : "No expenses logged yet."}
        </Text>
        <Button title="Track a transaction" onPress={() => router.push("/(tabs)/ledger")} />
      </View>
      {!bootstrap && (
        <View style={card}>
          <Text style={[styles.subheading, { color: colors.text }]}>Local mode</Text>
          <Text style={{ color: colors.muted }}>Everything works offline. Pair with the PC from Data when you want settings, taxonomy, rates, and sync.</Text>
        </View>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, gap: 14 },
  heading: { fontSize: 26, fontWeight: "700" },
  subheading: { fontSize: 18, fontWeight: "700" },
  metrics: { gap: 10 },
  metric: { fontSize: 22, fontWeight: "700" },
  card: { borderWidth: 1, borderRadius: 16, padding: 16, gap: 8 },
});
