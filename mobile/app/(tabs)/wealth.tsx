import { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { CurrencyWarning, useDisplayMoney } from "../../src/CurrencyWarning";
import { formatShare, summarizeWealth } from "../../src/planWealth";
import { useEditSheet } from "../../src/editSheet";
import { SyncMark, SyncStatus } from "../../src/SyncStatus";
import { useThemeColors } from "../../src/theme";
import { Panel, Row } from "../../src/ui";
import { closedText, type WealthRecord } from "../../src/wealthDetails";
import { WealthSheet } from "../../src/WealthSheet";

export default function WealthScreen() {
  const colors = useThemeColors();
  const { accounts, holdings, loans, savings } = useApp();
  const { money } = useDisplayMoney();
  const { openEditor, editSheet } = useEditSheet();
  const { liquidSavings, openTermPrincipal, investmentCost, recordedAssets, loanPrincipal, hasAssetShares } =
    summarizeWealth(savings, accounts, holdings, loans);
  const hasRecords = savings.length > 0 || accounts.length > 0 || holdings.length > 0 || loans.length > 0;
  const mix = [
    { label: "Liquid savings", amount: liquidSavings, color: colors.teal },
    { label: "Open term principal", amount: openTermPrincipal, color: colors.orange },
    { label: "Investment cost", amount: investmentCost, color: colors.blue },
  ].map((item) => ({ ...item, share: hasAssetShares ? item.amount / recordedAssets : null }));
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
        {hasRecords && (
          <>
            <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
              <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Recorded assets</Text>
              <Text style={[styles.heroValue, { color: recordedAssets < 0 ? colors.danger : colors.text }]}>
                {money(recordedAssets)}
              </Text>
              <Text style={[styles.body, { color: colors.muted }]}>
                Liquid savings, open term principal and investment cost.
              </Text>
              <View style={[styles.debtLine, { borderTopColor: colors.border }]}>
                <Text style={[styles.body, { color: colors.text }]}>Original loan principal</Text>
                <Text style={[styles.amount, { color: colors.text }]}>{money(loanPrincipal)}</Text>
              </View>
            </View>
            <Panel title="Asset mix">
              {hasAssetShares ? (
                <View accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
                      style={[styles.mixBar, { backgroundColor: colors.border }]}>
                  {mix.map(({ label, share, color }) => share !== null && share > 0 && (
                    <View key={label} style={{ flex: share, backgroundColor: color }} />
                  ))}
                </View>
              ) : (
                <Text style={[styles.body, { color: colors.muted }]}>
                  {mix.some(({ amount }) => amount < 0)
                    ? "Asset shares are unavailable while a balance is negative."
                    : "No asset amounts to break down yet."}
                </Text>
              )}
              {mix.map(({ label, amount, share, color }) => {
                const amountLabel = money(amount);
                const shareLabel = share === null ? null : formatShare(share);
                return (
                  <View key={label} accessible
                        accessibilityLabel={`${label}, ${amountLabel}${shareLabel === null ? "" : `, ${shareLabel} of recorded assets`}`}
                        style={[styles.mixRow, { borderTopColor: colors.border }]}>
                    <View style={styles.mixLabel}>
                      <View style={[styles.key, { backgroundColor: color }]} />
                      <Text style={[styles.body, { color: colors.text }]}>{label}</Text>
                    </View>
                    <View style={styles.mixValue}>
                      <Text style={[styles.amount, { color: amount < 0 ? colors.danger : colors.text }]}>
                        {amountLabel}
                      </Text>
                      {shareLabel !== null && <Text style={[styles.share, { color: colors.muted }]}>{shareLabel}</Text>}
                    </View>
                  </View>
                );
              })}
            </Panel>
          </>
        )}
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
  page: { flexGrow: 1, width: "100%", maxWidth: 640, alignSelf: "center", padding: 16, paddingTop: 4, paddingBottom: 24, gap: 12 },
  summary: { borderRadius: 18, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 5 },
  heading: { fontSize: 16, fontWeight: "600" },
  heroValue: { fontSize: 34, fontWeight: "700", letterSpacing: -1.3, fontVariant: ["tabular-nums"] },
  body: { fontSize: 14, lineHeight: 20, flexShrink: 1 },
  debtLine: {
    flexDirection: "row", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between",
    gap: 5, marginTop: 7, paddingTop: 10, borderTopWidth: StyleSheet.hairlineWidth,
  },
  amount: { fontSize: 14, fontWeight: "600", fontVariant: ["tabular-nums"] },
  mixBar: { marginTop: 2, height: 12, borderRadius: 5, flexDirection: "row", overflow: "hidden" },
  mixRow: {
    paddingTop: 8, borderTopWidth: StyleSheet.hairlineWidth, gap: 6,
    flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between",
  },
  mixLabel: { flexDirection: "row", alignItems: "center", gap: 8, flexShrink: 1 },
  key: { width: 8, height: 8, borderRadius: 4 },
  mixValue: { flexDirection: "row", alignItems: "baseline", gap: 8 },
  share: { minWidth: 43, textAlign: "right", fontVariant: ["tabular-nums"], fontSize: 12 },
});
