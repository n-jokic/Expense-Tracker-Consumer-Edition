import { useMemo } from "react";
import { ScrollView, StyleSheet, Text } from "react-native";

import { useApp } from "../../src/AppProvider";
import { monthBounds, monthLabel, parseDate } from "../../core/src/periods.ts";
import { formatEuros } from "../../src/planWealth";
import { CashFlow, CategorySpending } from "../../src/SpendingCharts";
import { analyzeSpending, monthlyCashFlow } from "../../src/spendingAnalysis";
import { useThemeColors } from "../../src/theme";
import { Panel } from "../../src/ui";

export default function InsightsScreen() {
  const colors = useThemeColors();
  const { expenses, incomes, savings } = useApp();
  const today = parseDate("today");
  const spending = useMemo(() => analyzeSpending(expenses, today), [expenses, today]);
  const cashFlow = useMemo(() => monthlyCashFlow(incomes, expenses, today), [incomes, expenses, today]);
  const period = monthBounds(spending.currentMonth);
  const inPeriod = (value: string) => value.slice(0, 10) >= period.start && value.slice(0, 10) < period.end;
  const income = incomes.filter((row) => inPeriod(row.createdAt)).reduce((sum, row) => sum + row.amountEur, 0);
  const saved = savings.filter((row) => !row.termTransfer && inPeriod(row.createdAt)).reduce((sum, row) => sum + row.amountEur, 0);
  const savingsRate = income > 0 ? saved / income * 100 : null;

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CategorySpending key={spending.currentMonth} data={spending} />
      <CashFlow key={spending.currentMonth} rows={cashFlow} />
      <Panel title="Savings rate">
        <Text style={[styles.period, { color: colors.muted }]}>{monthLabel(spending.currentMonth)}</Text>
        <Text style={[styles.metric, { color: saved < 0 ? colors.danger : colors.text }]}>
          {savingsRate === null ? "—" : `${savingsRate.toFixed(1)}%`}
        </Text>
        <Text style={{ color: colors.muted }}>{formatEuros(saved)} net moved to savings · {formatEuros(income)} income.</Text>
      </Panel>
      <Text style={[styles.footnote, { color: colors.muted }]}>These charts use the entries on this phone. Open Insights on your PC for forecasts and unusual spending.</Text>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, paddingBottom: 28, gap: 12 },
  footnote: { fontSize: 13, lineHeight: 19, paddingHorizontal: 6 },
  period: { fontSize: 12, fontWeight: "600" },
  metric: { fontSize: 32, fontWeight: "700", letterSpacing: -0.8, fontVariant: ["tabular-nums"] },
});
