import { ScrollView, StyleSheet, Text } from "react-native";

import { useApp } from "../../src/AppProvider";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { useThemeColors } from "../../src/theme";
import { Panel, Row } from "../../src/ui";

export default function WealthScreen() {
  const colors = useThemeColors();
  const { accounts, holdings, loans } = useApp();
  const { money } = useDisplayMoney();

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <CurrencyWarning />
      <Panel title="Term funds">
        {accounts.length === 0 && <Text style={{ color: colors.muted }}>No term accounts.</Text>}
        {accounts.map((row) => <Row key={row.id} name={row.goalName} note={row.status} value={money(row.amountEur)} />)}
      </Panel>
      <Panel title="Assets, cost basis">
        {holdings.length === 0 && <Text style={{ color: colors.muted }}>No holdings.</Text>}
        {holdings.map((row) => <Row key={row.id} name={row.symbol} value={money(row.costEur)} />)}
      </Panel>
      <Panel title="Debt">
        {loans.length === 0 && <Text style={{ color: colors.muted }}>No loans.</Text>}
        {loans.map((row) => <Row key={row.id} name={row.name} value={money(row.principalEur)} tone="danger" />)}
      </Panel>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
});
