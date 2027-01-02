import { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { budgetMonth, budgetSource } from "../../core/src/budgets.ts";
import { pyRound } from "../../core/src/money.ts";
import { dayLabel, monthBounds, monthLabel, parseDate, shiftMonth } from "../../core/src/periods.ts";
import { recurringBills } from "../../core/src/recurring.ts";
import { travelPairs, travelSpentInRange, tripBoard } from "../../core/src/travel.ts";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { summarizeSavings, type SavingsGoalBalance } from "../../src/planWealth";
import { budgetsRefreshed } from "../../src/syncText";
import { useThemeColors } from "../../src/theme";
import { tripState, tripValue } from "../../src/tripDetails";
import { TripSheet } from "../../src/TripSheet";
import { Bar, Button, Panel, Row } from "../../src/ui";
import { wealthSource } from "../../src/wealthDetails";

const NO_BUDGETS = {
  unpaired: "Budgets are set on the PC, and this phone is not paired with one. Pair it in Settings to see them here.",
  not_loaded: "This phone has not received the budgets yet. Sync in Settings to get them.",
  old_pc: "The PC app is an older version that does not send category budgets. Update it, then sync.",
};

export default function PlanScreen() {
  const colors = useThemeColors();
  const { accounts, bootstrap, expenses, lastSyncAt, recurring, savings, syncToken, trips } = useApp();
  const { expenseMoney, money } = useDisplayMoney();
  const savingsSummary = summarizeSavings(savings, accounts);
  const travelBudget = Number(bootstrap?.settings.travel_budget ?? 0);
  const current = monthBounds("current").start.slice(0, 7);
  // null = the current month, also after midnight on its last day.
  const [chosen, setChosen] = useState<string | null>(null);
  const source = budgetSource(syncToken !== null, bootstrap);
  const month = (source === "known" && chosen) || current;
  const show = (next: string) => setChosen(next === current ? null : next);
  const { first, last, total, rows } = budgetMonth(bootstrap, expenses.map((row) => ({
    date: row.createdAt.slice(0, 10), category: row.category, subcategory: row.subcategory, amount_eur: row.amountEur,
  })), month, current);
  const refreshed = bootstrap && budgetsRefreshed(bootstrap.server_time, Date.now());
  const leftText = (left: number) => left < 0 ? `${money(-left)} over` : `${money(left)} left`;
  const today = parseDate("today");
  const bills = recurringBills(recurring, expenses.map((row) => ({
    date: row.createdAt.slice(0, 10), rec_template_id: row.recTemplateId, description: row.description,
    amount_eur: row.amountEur, recurring: row.recurring,
  })), today);
  const billNote = ({ state, dueDate, start_month }: typeof bills[number]) =>
    state === "upcoming" ? `Starts in ${monthLabel(start_month!)}`
      : state === "logged" ? "Logged this month"
        : state === "average" ? "Monthly average, nothing to log"
        : dueDate === null ? "Due this month, without a due day"
          : dueDate === today ? "Due today"
            : `${state === "overdue" ? "Overdue since" : "Due"} ${dayLabel(dueDate)}`;

  const travelRows = expenses.map((row) => ({
    date: row.createdAt.slice(0, 10), category: row.category, subcategory: row.subcategory, amount_eur: row.amountEur, trip_id: row.tripId ?? null,
  }));
  const pairs = travelPairs(bootstrap?.settings);
  const board = tripBoard(trips, travelRows, pairs, today);
  const [openTrip, setOpenTrip] = useState<string | null>(null);
  const year = today.slice(0, 4);
  const travelSpent = pyRound(travelSpentInRange(travelRows, pairs, `${year}-01-01`, `${year}-12-31`), 2);
  const hasTravelBudget = Number.isFinite(travelBudget) && travelBudget > 0;

  const savingsPanel = <SavingsAllocation summary={savingsSummary} />;
  const savingsFirst = total === null && rows.length === 0;
  const chartMaximum = total && total.budgetEur > 0 && total.spentEur >= 0
    ? Math.max(total.budgetEur, total.spentEur) : null;

  return (
    <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={styles.page}>
      <CurrencyWarning />
      {savingsFirst && savingsPanel}
      <Panel title="Recurring bills">
        {bills.map((bill) => (
          <Row key={bill.id} name={bill.description || bill.category || "Bill"} note={billNote(bill)} value={expenseMoney({ ...bill, amountEur: bill.amount_eur })}
               tone={bill.state === "overdue" ? "danger" : bill.state === "due" ? undefined : "muted"} />
        ))}
        <Text style={{ color: colors.muted }}>
          {bills.length > 0 ? "To log or change a bill, use the PC: Plan, then Recurring. An expense typed on this phone does not count as a logged bill."
            : syncToken === null ? "Recurring bills are set on the PC, and this phone is not paired with one. Pair it in Settings to see them here."
              : "This phone has no active recurring bills. They are set on the PC, under Plan, then Recurring, and come with the next sync."}
        </Text>
        {bills.length > 0 && <Text style={{ color: colors.muted }}>Source: {wealthSource(syncToken !== null, false, lastSyncAt, Date.now())}</Text>}
      </Panel>
      <Panel title="Budgets">
        {source === "known" && (
          <>
            <View style={styles.months}>
              <Button title="‹" accessibilityLabel="Previous month" disabled={month <= first} onPress={() => show(shiftMonth(month, -1))} />
              <Text accessibilityLiveRegion="polite" style={[styles.month, { color: colors.text }]}>{monthLabel(month)}</Text>
              <Button title="›" accessibilityLabel="Next month" disabled={month >= last} onPress={() => show(shiftMonth(month, 1))} />
            </View>
            {month !== current && <Button title="Go to current month" onPress={() => setChosen(null)} />}
          </>
        )}
        {total && (
          <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
            <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>
              {total.kind === "overall" ? "Overall budget" : "Category total"}
            </Text>
            <Text style={[styles.heroValue, { color: total.leftEur < 0 ? colors.danger : colors.text }]}>
              {leftText(total.leftEur)}
            </Text>
            <View style={styles.comparison}>
              <BudgetComparisonRow label="Planned" amount={total.budgetEur} maximum={chartMaximum} tint={colors.teal} />
              <BudgetComparisonRow label={total.kind === "overall" ? "Spent in all categories" : "Spent in budgeted categories"}
                                   amount={total.spentEur} maximum={chartMaximum}
                                   tint={total.leftEur < 0 ? colors.danger : colors.primary} />
            </View>
          </View>
        )}
        {source !== "known" && <Text style={{ color: colors.muted }}>{NO_BUDGETS[source]}</Text>}
        {source === "known" && rows.length === 0 && (
          <Text style={{ color: colors.muted }}>The PC had no category budgets for {monthLabel(month)} at the last refresh.</Text>
        )}
        {rows.map((row) => {
          const left = pyRound(row.budgetEur - row.spentEur, 2);
          return (
            <View key={row.category} style={{ gap: 8 }}>
              <Row name={row.category} tone={left < 0 ? "danger" : undefined}
                   note={`${money(row.spentEur)} of ${money(row.budgetEur)} spent`}
                   value={leftText(left)} />
              <Bar part={row.pct} over={left < 0} />
              {row.parts.map((part) => (
                <Text key={part.subcategory} style={{ color: colors.muted }}>
                  {part.subcategory}: {part.spentEur === null ? `budget ${money(part.budgetEur)}` : `${money(part.spentEur)} of ${money(part.budgetEur)} spent${part.spentEur > part.budgetEur ? `, ${money(part.spentEur - part.budgetEur)} over` : ""}`}
                </Text>
              ))}
              {row.unusedEur !== null && (
                <Text style={{ color: colors.muted }}>The subcategory budgets replace the budget of {money(row.unusedEur)} for the whole category.</Text>
              )}
            </View>
          );
        })}
        {month !== current && Number(bootstrap?.settings.monthly_budget) > 0 && (
          <Text style={{ color: colors.muted }}>The PC keeps no history of the overall budget, so it is shown only for the current month.</Text>
        )}
        {source !== "unpaired" && !lastSyncAt && <Text style={{ color: colors.warning }}>No sync yet. The spending has only the entries of this phone.</Text>}
        {refreshed && <Text style={{ color: refreshed.old ? colors.warning : colors.muted }}>{refreshed.text}</Text>}
      </Panel>
      {!savingsFirst && savingsPanel}
      <Panel title="Trips">
        {board.trips.length > 1 && (
          <Text style={{ color: colors.text }}>All trips: {money(board.spentEur)} spent of {money(board.envelopeEur)} in envelopes.</Text>
        )}
        {board.countedTwice && <Text style={{ color: colors.muted }}>An expense inside two trips counts in both trips, but once in this total.</Text>}
        {board.trips.map((summary) => (
          <Row key={summary.trip.id} name={summary.trip.name || "Trip"} value={tripValue(summary, { money })} onPress={() => setOpenTrip(summary.trip.id)}
               note={`${tripState(summary)}${summary.trip.envelopeEur > 0 ? ` · ${money(summary.spentEur)} of ${money(summary.trip.envelopeEur)} spent` : ""}`}
               tone={summary.trip.envelopeEur <= 0 || summary.state === "past" && summary.leftEur >= 0 ? "muted" : summary.leftEur < 0 ? "danger" : undefined} />
        ))}
        <Text style={{ color: colors.muted }}>
          {board.trips.length > 0 ? "Tap a trip for its details. Trips are planned on the PC, under Plan, then Travel."
            : syncToken === null ? "Trips are planned on the PC, and this phone is not paired with one. Pair it in Settings to see them here."
              : "This phone has no trips. They are planned on the PC, under Plan, then Travel, and come with the next sync."}
        </Text>
        {board.trips.length > 0 && <Text style={{ color: colors.muted }}>Source: {wealthSource(syncToken !== null, false, lastSyncAt, Date.now())}</Text>}
      </Panel>
      {(hasTravelBudget || travelSpent !== 0) && (
        <Panel title={`All travel in ${year}`}>
          <Row name={hasTravelBudget ? "Annual envelope" : "Spent"} tone={hasTravelBudget && travelSpent > travelBudget ? "danger" : undefined}
               note={hasTravelBudget ? `${money(travelSpent)} of ${money(travelBudget)} spent` : "No annual envelope is set on the PC"}
               value={hasTravelBudget ? leftText(pyRound(travelBudget - travelSpent, 2)) : money(travelSpent)} />
          {hasTravelBudget && <Bar part={travelSpent / travelBudget} over={travelSpent > travelBudget} />}
          <Text style={{ color: colors.muted }}>Counts every expense of the year in a travel category, with or without a trip. An expense in another category that is linked to a trip counts only for the trip.</Text>
        </Panel>
      )}
      {openTrip !== null && <TripSheet summary={board.trips.find(({ trip }) => trip.id === openTrip)} onClose={() => setOpenTrip(null)} />}
    </ScrollView>
  );
}

function SavingsAllocation({ summary }: { summary: ReturnType<typeof summarizeSavings> }) {
  const colors = useThemeColors();
  const { money } = useDisplayMoney();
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
          {money(summary.totalSaved)}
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
  const { money } = useDisplayMoney();
  return (
    <View style={styles.savingsAmount}>
      <View style={styles.legendLabel}>
        <View style={[styles.swatch, { backgroundColor: tint }]} />
        <Text style={[styles.caption, { color: colors.muted }]}>{label}</Text>
      </View>
      <Text style={[styles.goalName, { color: amount < 0 ? colors.danger : colors.text }]}>{money(amount)}</Text>
    </View>
  );
}

function GoalAllocation({ goal, minimum, maximum }: { goal: SavingsGoalBalance; minimum: number; maximum: number }) {
  const colors = useThemeColors();
  const { money } = useDisplayMoney();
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
          {money(goal.total)}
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
        Liquid {money(goal.liquid)} · Term principal {money(goal.term)}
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
  const { money } = useDisplayMoney();
  return (
    <View style={styles.comparisonRow}>
      <View style={styles.line}>
        <Text style={[styles.caption, { color: colors.muted }]}>{label}</Text>
        <Text style={[styles.comparisonValue, { color: colors.text }]}>{money(amount)}</Text>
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
  heroValue: { fontSize: 30, fontWeight: "700", letterSpacing: -1.1, fontVariant: ["tabular-nums"] },
  caption: { fontSize: 13, fontWeight: "500", flexShrink: 1 },
  body: { fontSize: 14, lineHeight: 20 },
  comparison: { marginTop: 9, gap: 8 },
  comparisonRow: { gap: 4 },
  comparisonValue: { fontSize: 13, fontWeight: "600", fontVariant: ["tabular-nums"] },
  track: { height: 6, borderRadius: 4, overflow: "hidden" },
  fill: { height: "100%", borderRadius: 4 },
  months: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { flex: 1, fontSize: 16, fontWeight: "600", textAlign: "center" },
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
