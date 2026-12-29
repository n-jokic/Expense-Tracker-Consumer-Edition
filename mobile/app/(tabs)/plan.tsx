import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { budgetBoardRows } from "../../core/src/budgets.ts";
import { pyRound } from "../../core/src/money.ts";
import { monthBounds } from "../../core/src/periods.ts";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { useThemeColors } from "../../src/theme";
import { Bar, Panel, Row } from "../../src/ui";

export default function PlanScreen() {
  const colors = useThemeColors();
  const { bootstrap, expenses, savings } = useApp();
  const { money } = useDisplayMoney();
  const goals = new Map<string, number>();
  for (const row of savings) goals.set(row.goalName, (goals.get(row.goalName) ?? 0) + row.amountEur);
  const travelBudget = Number(bootstrap?.settings.travel_budget ?? 0);
  const [year = 0, month = 0] = monthBounds("current").start.split("-").map(Number);
  const budgets = budgetBoardRows(
    expenses.map((row) => ({ date: row.createdAt.slice(0, 10), category: row.category, amount_eur: row.amountEur })),
    (bootstrap?.budgets ?? []).filter((row) => row.year === year && row.month === month), year, month);

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CurrencyWarning />
      <Panel title="Budgets this month">
        {budgets.length === 0 && <Text style={{ color: colors.muted }}>No category budgets for this month. Set them on the PC and sync.</Text>}
        {budgets.map((row) => {
          const left = pyRound(row.budgetEur - row.spentEur, 2);
          return (
            <View key={row.category} style={{ gap: 8 }}>
              <Row name={row.category} tone={left < 0 ? "danger" : undefined}
                   note={`${money(row.spentEur)} of ${money(row.budgetEur)} spent`}
                   value={left < 0 ? `${money(-left)} over` : `${money(left)} left`} />
              <Bar part={row.pct} over={left < 0} />
            </View>
          );
        })}
      </Panel>
      <Panel title="Savings goals">
        {goals.size === 0 && <Text style={{ color: colors.muted }}>No savings moves yet. Add one in Activity.</Text>}
        {[...goals].map(([name, amount]) => <Row key={name} name={name} value={money(amount)} />)}
      </Panel>
      {Number.isFinite(travelBudget) && travelBudget > 0 && (
        <Panel title="Travel">
          <Row name="Annual envelope" value={money(travelBudget)} />
          <Text style={{ color: colors.muted }}>Trip editing and weather remain on the PC until trip rows join Sync v3.</Text>
        </Panel>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
});
