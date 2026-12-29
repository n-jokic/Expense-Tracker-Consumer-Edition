import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { monthBounds } from "../../core/src/periods.ts";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { useThemeColors } from "../../src/theme";
import { Bar, Panel } from "../../src/ui";

export default function InsightsScreen() {
  const colors = useThemeColors();
  const { expenses, incomes, savings } = useApp();
  const { money } = useDisplayMoney();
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

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CurrencyWarning />
      <Panel title="Savings rate">
        <Text style={[styles.metric, { color: savingsRate !== null && savingsRate >= 20 ? colors.success : colors.text }]}>
          {savingsRate === null ? "—" : `${savingsRate.toFixed(1)}%`}
        </Text>
        <Text style={{ color: colors.muted }}>{money(saved)} moved to savings from {money(income)} income.</Text>
      </Panel>
      <Panel title="Spending by category">
        {ranked.length === 0 && <Text style={{ color: colors.muted }}>Log expenses in Activity to see category signals.</Text>}
        {ranked.slice(0, 8).map(([category, amount]) => (
          <View key={category} style={styles.category}>
            <View style={styles.line}>
              <Text style={{ color: colors.text }}>{category}</Text>
              <Text style={{ color: colors.muted }}>{money(amount)}</Text>
            </View>
            <Bar part={ranked[0][1] > 0 ? amount / ranked[0][1] : 0} />
          </View>
        ))}
      </Panel>
      <Panel title="Model scope">
        <Text style={{ color: colors.muted }}>Deterministic insights work offline. PC-trained anomaly and categorization models will appear here only after their result payload joins Sync v3.</Text>
      </Panel>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
  metric: { fontSize: 32, fontWeight: "600" },
  category: { gap: 6 },
  line: { flexDirection: "row", justifyContent: "space-between" },
});
