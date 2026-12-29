import { useRouter } from "expo-router";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { compareMonths, savingsRate, type SpendingChange } from "../../core/src/insights.ts";
import { monthBounds, monthLabel, shiftMonth } from "../../core/src/periods.ts";
import { changeText, expenseCount } from "../../src/comparisonText";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { NO_CATEGORY } from "../../src/expenseHistory";
import { useThemeColors } from "../../src/theme";
import { Bar, Button, Panel } from "../../src/ui";

const SHORT_LIST = 8;

export default function InsightsScreen() {
  const colors = useThemeColors();
  const router = useRouter();
  const { expenses, incomes, lastSyncAt, savings, syncToken } = useApp();
  const { money } = useDisplayMoney();
  const current = monthBounds("current").start.slice(0, 7);
  // null = the current month, also after midnight on its last day.
  const [chosen, setChosen] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const month = chosen ?? current;
  const show = (next: string) => setChosen(next === current ? null : next);
  const first = [...expenses, ...incomes, ...savings].reduce((min, row) => row.createdAt < min ? row.createdAt : min, current).slice(0, 7);

  const comparison = compareMonths(expenses.map((row) => ({
    date: row.createdAt.slice(0, 10), category: row.category, amount_eur: row.amountEur,
  })), month);
  const { categories, currentCount, previousCount, previousMonth } = comparison;
  const total = changeText(comparison, previousMonth, money);
  const rate = savingsRate(incomes, savings, month);
  const rateBefore = savingsRate(incomes, savings, previousMonth);
  const largest = Math.max(...categories.flatMap((row) => [row.currentEur, row.previousEur]), 0);

  const bars = (row: SpendingChange, scale: number, counts: boolean) => ([
    [month, row.currentEur, row.currentCount], [previousMonth, row.previousEur, row.previousCount],
  ] as const).map(([name, eur, count]) => (
    <View key={name} style={styles.bar}>
      <View style={styles.line}>
        <Text style={[styles.label, { color: colors.muted }]}>{monthLabel(name)}{counts ? ` · ${expenseCount(count)}` : ""}</Text>
        <Text style={[styles.amount, { color: colors.text }]}>{money(eur)}</Text>
      </View>
      <Bar part={scale > 0 ? eur / scale : 0} quiet={name === previousMonth} />
    </View>
  ));

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CurrencyWarning />
      <View style={styles.months}>
        <Button title="‹" accessibilityLabel="Previous month" disabled={month <= first} onPress={() => show(shiftMonth(month, -1))} />
        <Text accessibilityLiveRegion="polite" style={[styles.month, { color: colors.text }]}>{monthLabel(month)}</Text>
        <Button title="›" accessibilityLabel="Next month" disabled={month >= current} onPress={() => show(shiftMonth(month, 1))} />
      </View>
      {month !== current && <Button title="Go to current month" onPress={() => setChosen(null)} />}
      {syncToken !== null && !lastSyncAt && (
        <Text style={{ color: colors.warning }}>No sync yet. The numbers have only the entries of this phone.</Text>
      )}
      <Panel title="Spending against the month before">
        {currentCount + previousCount === 0 ? (
          <Text style={{ color: colors.muted }}>There are no expenses in {monthLabel(month)} or {monthLabel(previousMonth)}.</Text>
        ) : (
          <>
            <Text style={[styles.metric, { color: colors.text }]}>{total.main}</Text>
            <Text style={{ color: colors.muted }}>{total.more}</Text>
            {bars(comparison, Math.max(comparison.currentEur, comparison.previousEur), true)}
            {month === current && (
              <Text style={{ color: colors.muted }}>{monthLabel(month)} is not over, so its total can still change.</Text>
            )}
          </>
        )}
      </Panel>
      {categories.length > 0 && (
        <Panel title="Spending by category">
          <Text style={{ color: colors.muted }}>Tap a category to see its expenses in {monthLabel(month)}.</Text>
          {categories.slice(0, showAll ? undefined : SHORT_LIST).map((row) => {
            const name = row.category || NO_CATEGORY;
            const { main, more } = changeText(row, previousMonth, money);
            return (
              <Pressable key={row.category} accessibilityRole="button"
                         accessibilityLabel={`${name}. ${monthLabel(month)} ${money(row.currentEur)}. ${monthLabel(previousMonth)} ${money(row.previousEur)}. ${main}. ${more}`}
                         accessibilityHint={`Shows the expenses of ${monthLabel(month)} in Activity`}
                         style={[styles.category, { borderTopColor: colors.border }]}
                         onPress={() => router.push({ pathname: "/(tabs)/ledger", params: { category: name, month, at: String(Date.now()) } })}>
                <Text style={[styles.name, { color: colors.text }]}>{name} ›</Text>
                <Text style={{ color: colors.text }}>{main}. <Text style={{ color: colors.muted }}>{more}</Text></Text>
                {bars(row, largest, false)}
              </Pressable>
            );
          })}
          {categories.length > SHORT_LIST && (
            <Button title={showAll ? "Show fewer categories" : `Show all ${categories.length} categories`} onPress={() => setShowAll(!showAll)} />
          )}
        </Panel>
      )}
      <Panel title="Savings rate">
        <Text style={[styles.metric, { color: colors.text }]}>{rate.pct === null ? "—" : `${rate.pct.toFixed(1)}%`}</Text>
        <Text style={{ color: colors.muted }}>
          {rate.pct === null
            ? `No rate, because there is no income in ${monthLabel(month)}. Moved to savings: ${money(rate.savedEur)}.`
            : `${money(rate.savedEur)} moved to savings from ${money(rate.incomeEur)} income.`}
        </Text>
        <Text style={{ color: colors.muted }}>
          {monthLabel(previousMonth)}: {rateBefore.pct === null ? "no income, so no rate" : `${rateBefore.pct.toFixed(1)}%`}.
        </Text>
      </Panel>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
  months: { flexDirection: "row", alignItems: "center", gap: 4 },
  month: { flex: 1, fontSize: 16, fontWeight: "600", textAlign: "center" },
  metric: { fontSize: 32, fontWeight: "600" },
  category: { gap: 8, paddingTop: 12, borderTopWidth: StyleSheet.hairlineWidth },
  name: { fontSize: 16, fontWeight: "600" },
  bar: { gap: 4 },
  line: { flexDirection: "row", flexWrap: "wrap", columnGap: 12 },
  label: { flexGrow: 1 },
  amount: { fontVariant: ["tabular-nums"] },
});
