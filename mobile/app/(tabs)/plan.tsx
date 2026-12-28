import { ScrollView, StyleSheet, Text } from "react-native";

import { useApp } from "../../src/AppProvider";
import { useThemeColors } from "../../src/theme";
import { Panel, Row } from "../../src/ui";

export default function PlanScreen() {
  const colors = useThemeColors();
  const { bootstrap, savings } = useApp();
  const goals = new Map<string, number>();
  for (const row of savings) goals.set(row.goalName, (goals.get(row.goalName) ?? 0) + row.amountEur);
  const travelBudget = Number(bootstrap?.settings.travel_budget ?? 0);

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <Panel title="Savings goals">
        {goals.size === 0 && <Text style={{ color: colors.muted }}>No savings moves yet. Add one in Activity.</Text>}
        {[...goals].map(([name, amount]) => <Row key={name} name={name} value={`€${amount.toFixed(2)}`} />)}
      </Panel>
      {Number.isFinite(travelBudget) && travelBudget > 0 && (
        <Panel title="Travel">
          <Row name="Annual envelope" value={`€${travelBudget.toFixed(2)}`} />
          <Text style={{ color: colors.muted }}>Trip editing and weather remain on the PC until trip rows join Sync v3.</Text>
        </Panel>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
});
