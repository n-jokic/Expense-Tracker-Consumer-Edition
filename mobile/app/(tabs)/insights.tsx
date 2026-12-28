import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { monthBounds } from "../../core/src/periods.ts";
import { useThemeColors } from "../../src/theme";

export default function InsightsScreen() {
  const colors = useThemeColors();
  const { expenses, incomes, savings } = useApp();
  const period = monthBounds("current");
  const inPeriod = (value: string) => value.slice(0, 10) >= period.start && value.slice(0, 10) < period.end;
  const categoryTotals = new Map<string, number>();
  for (const row of expenses.filter((item) => inPeriod(item.createdAt))) {
    categoryTotals.set(row.category || "Uncategorized", (categoryTotals.get(row.category || "Uncategorized") ?? 0) + row.amountEur);
  }
  const ranked = [...categoryTotals].sort((a, b) => b[1] - a[1]);
  const income = incomes.filter((row) => inPeriod(row.createdAt)).reduce((sum, row) => sum + row.amountEur, 0);
  const saved = savings.filter((row) => !row.termTransfer && inPeriod(row.createdAt)).reduce((sum, row) => sum + row.amountEur, 0);
  const savingsRate = income > 0 ? saved / income * 100 : null;
  const card = [styles.card, { backgroundColor: colors.surface, borderColor: colors.border }];

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Insights</Text>
      <Text style={{ color: colors.muted }}>Fast offline signals from this device's current-month data.</Text>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Savings rate</Text>
        <Text style={[styles.metric, { color: savingsRate !== null && savingsRate >= 20 ? colors.success : colors.text }]}>
          {savingsRate === null ? "—" : `${savingsRate.toFixed(1)}%`}
        </Text>
        <Text style={{ color: colors.muted }}>€{saved.toFixed(2)} moved to savings from €{income.toFixed(2)} income.</Text>
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Spending by category</Text>
        {ranked.length === 0 && <Text style={{ color: colors.muted }}>Log expenses in Track to see category signals.</Text>}
        {ranked.slice(0, 8).map(([category, amount]) => (
          <Text key={category} style={{ color: colors.text }}>{category} · €{amount.toFixed(2)}</Text>
        ))}
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Model scope</Text>
        <Text style={{ color: colors.muted }}>Deterministic insights work offline. PC-trained anomaly and categorization models will appear here only after their result payload joins Sync v3.</Text>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, gap: 14 },
  heading: { fontSize: 26, fontWeight: "700" },
  subheading: { fontSize: 18, fontWeight: "700" },
  metric: { fontSize: 24, fontWeight: "700" },
  card: { borderWidth: 1, borderRadius: 16, padding: 16, gap: 8 },
});
