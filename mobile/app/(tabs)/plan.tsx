import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { budgetBoardRows, type BudgetBoardRow } from "../../core/src/budgets.ts";
import { pyRound } from "../../core/src/money.ts";
import { monthBounds, monthLabel } from "../../core/src/periods.ts";
import { formatEuros, summarizeBudgets, summarizeSavings, type SavingsGoalBalance } from "../../src/planWealth";
import { useThemeColors } from "../../src/theme";
import { Bar, Panel, Row } from "../../src/ui";

export default function PlanScreen() {
  const colors = useThemeColors();
  const { accounts, bootstrap, expenses, savings } = useApp();
  const travelBudget = Number(bootstrap?.settings.travel_budget ?? 0);
  const period = monthBounds("current");
  const [year = 0, month = 0] = period.start.split("-").map(Number);
  const budgets = budgetBoardRows(
    expenses.map((row) => ({ date: row.createdAt.slice(0, 10), category: row.category, amount_eur: row.amountEur })),
    (bootstrap?.budgets ?? []).filter((row) => row.year === year && row.month === month),
    year, month,
  );
  const { budget, spent, remaining, chartMaximum } = summarizeBudgets(budgets);
  const overspent = remaining < 0;
  const savingsSummary = summarizeSavings(savings, accounts);
  const budgetDetails = <BudgetDetails budgets={budgets} hasBudgetData={bootstrap?.budgets !== undefined} />;

  return (
    <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={styles.page}>
      {budgets.length > 0 && (
        <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
          <View style={styles.line}>
            <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>
              {overspent ? "Over budget" : "Budget remaining"}
            </Text>
            <Text style={[styles.caption, { color: colors.muted }]}>{monthLabel(period.start)}</Text>
          </View>
          <Text style={[styles.heroValue, { color: overspent ? colors.danger : colors.text }]}>
            {formatEuros(Math.abs(remaining))}
          </Text>
          <View style={styles.comparison}>
            <BudgetComparisonRow label="Planned" amount={budget} maximum={chartMaximum} tint={colors.teal} />
            <BudgetComparisonRow label="Spent in these categories" amount={spent} maximum={chartMaximum}
                                 tint={overspent ? colors.danger : colors.primary} />
          </View>
        </View>
      )}
      {budgets.length > 0 && budgetDetails}
      <SavingsAllocation summary={savingsSummary} />
      {budgets.length === 0 && budgetDetails}
      {Number.isFinite(travelBudget) && travelBudget > 0 && (
        <Panel title="Travel">
          <Row name="Annual envelope" value={formatEuros(travelBudget)} />
          <Text style={[styles.body, { color: colors.muted }]}>Edit trips and view weather on the PC.</Text>
        </Panel>
      )}
    </ScrollView>
  );
}

function BudgetDetails({ budgets, hasBudgetData }: { budgets: BudgetBoardRow[]; hasBudgetData: boolean }) {
  const colors = useThemeColors();
  return (
    <Panel title="Budgets this month">
      {budgets.length === 0 && (
        <Text style={[styles.body, { color: colors.muted }]}>
          {hasBudgetData
            ? "No category budgets for this month. Set them on the PC and sync."
            : "Category budgets appear here after you sync with the PC."}
        </Text>
      )}
      {budgets.map((row) => {
        const left = pyRound(row.budgetEur - row.spentEur, 2);
        return (
          <View key={row.category} style={styles.budgetRow}>
            <Row name={row.category || "Uncategorized"} tone={left < 0 ? "danger" : undefined}
                 note={`${formatEuros(row.spentEur)} of ${formatEuros(row.budgetEur)} spent`}
                 value={`${formatEuros(Math.abs(left))} ${left < 0 ? "over" : "left"}`} />
            {row.budgetEur > 0 && row.spentEur >= 0 && <Bar part={row.pct} over={left < 0} />}
          </View>
        );
      })}
    </Panel>
  );
}

function SavingsAllocation({ summary }: { summary: ReturnType<typeof summarizeSavings> }) {
  const colors = useThemeColors();
  if (summary.goals.length === 0) {
    return (
      <Panel title="Savings goals">
        <Text style={[styles.body, { color: colors.muted }]}>No savings moves yet. Add one in Activity.</Text>
      </Panel>
    );
  }
  return (
    <>
      <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
        <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Savings goals</Text>
        <Text style={[styles.heroValue, { color: summary.totalSaved < 0 ? colors.danger : colors.text }]}>
          {formatEuros(summary.totalSaved)}
        </Text>
        <View style={[styles.savingsLegend, { borderTopColor: colors.border }]}>
          <SavingsAmount label="Liquid savings" amount={summary.liquidSavings} tint={colors.teal} />
          <SavingsAmount label="Open term principal" amount={summary.openTermPrincipal} tint={colors.orange} />
        </View>
      </View>
      <Panel title="Savings allocation by goal">
        {summary.goals.map((goal) => (
          <GoalAllocation key={goal.name} goal={goal} minimum={summary.chartMinimum} maximum={summary.chartMaximum} />
        ))}
      </Panel>
    </>
  );
}

function SavingsAmount({ label, amount, tint }: { label: string; amount: number; tint: string }) {
  const colors = useThemeColors();
  return (
    <View style={styles.savingsAmount}>
      <View style={styles.legendLabel}>
        <View style={[styles.swatch, { backgroundColor: tint }]} />
        <Text style={[styles.caption, { color: colors.muted }]}>{label}</Text>
      </View>
      <Text style={[styles.goalName, { color: amount < 0 ? colors.danger : colors.text }]}>{formatEuros(amount)}</Text>
    </View>
  );
}

function GoalAllocation({ goal, minimum, maximum }: { goal: SavingsGoalBalance; minimum: number; maximum: number }) {
  const colors = useThemeColors();
  const range = maximum - minimum;
  const segments = [
    { key: "liquid", value: goal.liquid, start: Math.min(goal.liquid, 0), tint: colors.teal },
    {
      key: "term", value: goal.term,
      start: goal.term < 0 ? Math.min(goal.liquid, 0) + goal.term : Math.max(goal.liquid, 0),
      tint: colors.orange,
    },
  ];
  return (
    <View style={[styles.goal, { borderTopColor: colors.border }]}>
      <View style={styles.line}>
        <Text style={[styles.goalName, { color: colors.text }]}>{goal.name || "Unnamed goal"}</Text>
        <Text style={[styles.goalName, { color: goal.total < 0 ? colors.danger : colors.text }]}>
          {formatEuros(goal.total)}
        </Text>
      </View>
      {range > 0 && (
        <View accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
              style={[styles.goalTrack, { backgroundColor: colors.field }]}>
          {segments.filter(({ value }) => value !== 0).map(({ key, value, start, tint }) => (
            <View key={key} style={[styles.segment, {
              left: `${(start - minimum) / range * 100}%`,
              width: `${Math.abs(value) / range * 100}%`,
              backgroundColor: tint,
            }]} />
          ))}
          {minimum < 0 && maximum > 0 && (
            <View style={[styles.segment, { left: `${-minimum / range * 100}%`, width: 1, backgroundColor: colors.text }]} />
          )}
        </View>
      )}
      <Text style={[styles.caption, { color: colors.muted }]}>
        Liquid {formatEuros(goal.liquid)} · Term principal {formatEuros(goal.term)}
      </Text>
    </View>
  );
}

function BudgetComparisonRow({ label, amount, maximum, tint }: {
  label: string;
  amount: number;
  maximum: number | null;
  tint: string;
}) {
  const colors = useThemeColors();
  return (
    <View style={styles.comparisonRow}>
      <View style={styles.line}>
        <Text style={[styles.caption, { color: colors.muted }]}>{label}</Text>
        <Text style={[styles.comparisonValue, { color: colors.text }]}>{formatEuros(amount)}</Text>
      </View>
      {maximum !== null && (
        <View accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
              style={[styles.track, { backgroundColor: colors.border }]}>
          <View style={[styles.fill, { width: `${amount / maximum * 100}%`, backgroundColor: tint }]} />
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, width: "100%", maxWidth: 640, alignSelf: "center", padding: 16, paddingTop: 4, paddingBottom: 24, gap: 12 },
  summary: { borderRadius: 18, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 5 },
  line: { flexDirection: "row", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between", gap: 5 },
  heading: { fontSize: 16, fontWeight: "600" },
  heroValue: { fontSize: 34, fontWeight: "700", letterSpacing: -1.3, fontVariant: ["tabular-nums"] },
  caption: { fontSize: 13, fontWeight: "500", flexShrink: 1 },
  body: { fontSize: 14, lineHeight: 20 },
  comparison: { marginTop: 9, gap: 8 },
  comparisonRow: { gap: 4 },
  comparisonValue: { fontSize: 13, fontWeight: "600", fontVariant: ["tabular-nums"] },
  track: { height: 6, borderRadius: 4, overflow: "hidden" },
  fill: { height: "100%", borderRadius: 4 },
  budgetRow: { gap: 10 },
  savingsLegend: {
    flexDirection: "row", flexWrap: "wrap", columnGap: 18, rowGap: 8, borderTopWidth: StyleSheet.hairlineWidth,
    marginTop: 5, paddingTop: 10,
  },
  savingsAmount: { flexGrow: 1, gap: 3 },
  legendLabel: { flexDirection: "row", gap: 6, alignItems: "center" },
  swatch: { width: 8, height: 8, borderRadius: 4 },
  goal: { borderTopWidth: StyleSheet.hairlineWidth, paddingTop: 9, paddingBottom: 3, gap: 6 },
  goalName: { fontSize: 15, fontWeight: "600", fontVariant: ["tabular-nums"], flexShrink: 1 },
  goalTrack: { height: 9, borderRadius: 4, overflow: "hidden" },
  segment: { position: "absolute", top: 0, bottom: 0 },
});
