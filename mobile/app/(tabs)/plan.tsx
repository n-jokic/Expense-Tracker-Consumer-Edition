import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { useThemeColors } from "../../src/theme";

export default function PlanScreen() {
  const colors = useThemeColors();
  const { accounts, bootstrap, holdings, loans, savings } = useApp();
  const goals = new Map<string, number>();
  for (const row of savings) goals.set(row.goalName, (goals.get(row.goalName) ?? 0) + row.amountEur);
  const card = [styles.card, { backgroundColor: colors.surface, borderColor: colors.border }];
  const travelBudget = Number(bootstrap?.settings.travel_budget ?? 0);

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Plan</Text>
      <Text style={{ color: colors.muted }}>Savings, locked funds, debt, and asset cost basis.</Text>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Savings goals</Text>
        {goals.size === 0 && <Text style={{ color: colors.muted }}>No savings moves yet. Add one from Track.</Text>}
        {[...goals].map(([name, amount]) => (
          <Text key={name} style={{ color: colors.text }}>{name} · €{amount.toFixed(2)}</Text>
        ))}
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Term funds</Text>
        {accounts.length === 0 && <Text style={{ color: colors.muted }}>No term accounts.</Text>}
        {accounts.map((row) => <Text key={row.id} style={{ color: colors.text }}>{row.goalName} · €{row.amountEur.toFixed(2)} · {row.status}</Text>)}
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Debt</Text>
        {loans.length === 0 && <Text style={{ color: colors.muted }}>No loans.</Text>}
        {loans.map((row) => <Text key={row.id} style={{ color: colors.danger }}>{row.name} · €{row.principalEur.toFixed(2)}</Text>)}
      </View>
      <View style={card}>
        <Text style={[styles.subheading, { color: colors.text }]}>Assets</Text>
        {holdings.length === 0 && <Text style={{ color: colors.muted }}>No holdings.</Text>}
        {holdings.map((row) => <Text key={row.id} style={{ color: colors.text }}>{row.symbol} · cost €{row.costEur.toFixed(2)}</Text>)}
      </View>
      {Number.isFinite(travelBudget) && travelBudget > 0 && (
        <View style={card}>
          <Text style={[styles.subheading, { color: colors.text }]}>Travel</Text>
          <Text style={{ color: colors.text }}>Annual envelope · €{travelBudget.toFixed(2)}</Text>
          <Text style={{ color: colors.muted }}>Trip editing and weather remain on the PC until trip rows join Sync v3.</Text>
        </View>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, gap: 14 },
  heading: { fontSize: 26, fontWeight: "700" },
  subheading: { fontSize: 18, fontWeight: "700" },
  card: { borderWidth: 1, borderRadius: 16, padding: 16, gap: 8 },
});
