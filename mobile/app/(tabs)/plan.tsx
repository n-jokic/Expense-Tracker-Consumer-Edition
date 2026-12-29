import { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { budgetMonth, budgetSource } from "../../core/src/budgets.ts";
import { pyRound } from "../../core/src/money.ts";
import { dayLabel, monthBounds, monthLabel, parseDate, shiftMonth } from "../../core/src/periods.ts";
import { recurringBills } from "../../core/src/recurring.ts";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { budgetsRefreshed } from "../../src/syncText";
import { useThemeColors } from "../../src/theme";
import { Bar, Button, Panel, Row } from "../../src/ui";
import { wealthSource } from "../../src/wealthDetails";

const NO_BUDGETS = {
  unpaired: "Budgets are set on the PC, and this phone is not paired with one. Pair it in Settings to see them here.",
  not_loaded: "This phone has not received the budgets yet. Sync in Settings to get them.",
  old_pc: "The PC app is an older version that does not send category budgets. Update it, then sync.",
};

export default function PlanScreen() {
  const colors = useThemeColors();
  const { bootstrap, expenses, lastSyncAt, recurring, savings, syncToken } = useApp();
  const { expenseMoney, money } = useDisplayMoney();
  const goals = new Map<string, number>();
  for (const row of savings) goals.set(row.goalName, (goals.get(row.goalName) ?? 0) + row.amountEur);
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
        : dueDate === null ? "Due this month, without a due day"
          : dueDate === today ? "Due today"
            : `${state === "overdue" ? "Overdue since" : "Due"} ${dayLabel(dueDate)}`;

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CurrencyWarning />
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
          <View style={{ gap: 8 }}>
            <Row name={total.kind === "overall" ? "Overall budget" : "Category total"} tone={total.leftEur < 0 ? "danger" : undefined}
                 note={`${money(total.spentEur)} of ${money(total.budgetEur)} spent${total.kind === "overall" ? ", in all categories" : ""}`}
                 value={leftText(total.leftEur)} />
            <Bar part={total.budgetEur > 0 ? total.spentEur / total.budgetEur : 0} over={total.leftEur < 0} />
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
      <Panel title="Savings goals">
        {goals.size === 0 && <Text style={{ color: colors.muted }}>No savings moves yet. Add one in Activity.</Text>}
        {[...goals].map(([name, amount]) => <Row key={name} name={name} value={money(amount)} />)}
      </Panel>
      {Number.isFinite(travelBudget) && travelBudget > 0 && (
        <Panel title="Travel">
          <Row name="Annual envelope" value={money(travelBudget)} />
          <Text style={{ color: colors.muted }}>Trips, their spending and the weather are only on the PC, under Plan, Travel.</Text>
        </Panel>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
  months: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { flex: 1, fontSize: 16, fontWeight: "600", textAlign: "center" },
});
