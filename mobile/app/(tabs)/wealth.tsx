import { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { useEditSheet } from "../../src/editSheet";
import { SyncMark, SyncStatus } from "../../src/SyncStatus";
import { useThemeColors } from "../../src/theme";
import { Panel, Row } from "../../src/ui";
import { closedText, type WealthRecord } from "../../src/wealthDetails";
import { WealthSheet } from "../../src/WealthSheet";

export default function WealthScreen() {
  const colors = useThemeColors();
  const { accounts, holdings, loans } = useApp();
  const { money } = useDisplayMoney();
  const { openEditor, editSheet } = useEditSheet();
  // Only the id is kept, so that the sheet follows a sync that changes or removes the row.
  const [opened, setOpened] = useState<{ table: WealthRecord["table"]; id: string } | null>(null);

  const records: WealthRecord[] = [
    ...accounts.map((row) => ({ table: "savings_accounts" as const, row })),
    ...holdings.map((row) => ({ table: "holdings" as const, row })),
    ...loans.map((row) => ({ table: "loans" as const, row })),
  ];
  const openRecord = records.find(({ table, row }) => table === opened?.table && row.id === opened.id);

  const line = (record: WealthRecord, name: string, eur: number, tone?: "danger") => {
    const { table, row: { id } } = record;
    const closed = closedText(record);
    return (
      <Row key={id} name={name} note={closed ?? undefined} value={money(eur)} tone={closed ? "muted" : tone}
           onPress={() => setOpened({ table, id })}>
        <SyncMark table={table} id={id} correct="Correct it in Settings." />
      </Row>
    );
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={styles.page}>
        <SyncStatus onlyIfNeeded />
        <CurrencyWarning />
        <Panel title="Term deposits, principal">
          {accounts.length === 0 && <Text style={{ color: colors.muted }}>No term accounts.</Text>}
          {accounts.map((row) => line({ table: "savings_accounts", row }, row.goalName, row.amountEur))}
        </Panel>
        <Panel title="Assets, cost basis">
          {holdings.length === 0 && <Text style={{ color: colors.muted }}>No holdings.</Text>}
          {holdings.map((row) => line({ table: "holdings", row }, row.symbol, row.costEur))}
        </Panel>
        <Panel title="Loans, original amount">
          {loans.length === 0 && <Text style={{ color: colors.muted }}>No loans.</Text>}
          {loans.map((row) => line({ table: "loans", row }, row.name, row.principalEur, "danger"))}
        </Panel>
      </ScrollView>
      {opened && (
        <WealthSheet record={openRecord} onClose={() => setOpened(null)}
                     // The editor of a holding changes only its symbol. The PC checks more for a term
                     // deposit (NJO-18, S3), and the loan editor changes the principal.
                     onEdit={opened.table === "holdings" ? () => { setOpened(null); openEditor("holding", opened.id); } : undefined} />
      )}
      {editSheet}
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, paddingTop: 4, gap: 12 },
});
