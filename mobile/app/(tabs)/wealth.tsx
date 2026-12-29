import { ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "../../src/AppProvider";
import { formatEuros, formatShare, summarizeWealth } from "../../src/planWealth";
import { useThemeColors } from "../../src/theme";
import { Panel, Row } from "../../src/ui";

export default function WealthScreen() {
  const colors = useThemeColors();
  const { accounts, holdings, loans, savings } = useApp();
  const { liquidSavings, openTermPrincipal, investmentCost, recordedAssets, loanPrincipal, hasAssetShares } =
    summarizeWealth(savings, accounts, holdings, loans);
  const hasRecords = savings.length > 0 || accounts.length > 0 || holdings.length > 0 || loans.length > 0;
  const mix = [
    { label: "Liquid savings", amount: liquidSavings, color: colors.teal },
    { label: "Open term principal", amount: openTermPrincipal, color: colors.orange },
    { label: "Investment cost", amount: investmentCost, color: colors.blue },
  ].map((item) => ({ ...item, share: hasAssetShares ? item.amount / recordedAssets : null }));

  return (
    <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={styles.page}>
      {hasRecords && (
        <>
          <View style={[styles.summary, { backgroundColor: colors.soft, borderColor: colors.border }]}>
            <Text accessibilityRole="header" style={[styles.heading, { color: colors.text }]}>Recorded assets</Text>
            <Text style={[styles.heroValue, { color: recordedAssets < 0 ? colors.danger : colors.text }]}>
              {formatEuros(recordedAssets)}
            </Text>
            <Text style={[styles.body, { color: colors.muted }]}>
              Liquid savings, open term principal and investment cost.
            </Text>
            <View style={[styles.debtLine, { borderTopColor: colors.border }]}>
              <Text style={[styles.body, { color: colors.text }]}>Original loan principal</Text>
              <Text style={[styles.amount, { color: colors.text }]}>{formatEuros(loanPrincipal)}</Text>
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
              const amountLabel = formatEuros(amount);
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
      <Panel title="Term funds">
        {accounts.length === 0 ? (
          <Text style={[styles.body, { color: colors.muted }]}>No term accounts.</Text>
        ) : (
          accounts.map((row) => (
            <Row key={row.id} name={row.goalName || "Term account"} note={row.status === "closed" ? "Closed" : "Active"}
                 value={formatEuros(row.amountEur)} />
          ))
        )}
      </Panel>
      <Panel title="Assets, cost basis">
        {holdings.length === 0 && <Text style={[styles.body, { color: colors.muted }]}>No holdings.</Text>}
        {holdings.map((row) => <Row key={row.id} name={row.symbol || "Holding"} value={formatEuros(row.costEur)} />)}
      </Panel>
      <Panel title="Debt">
        {loans.length === 0 && <Text style={[styles.body, { color: colors.muted }]}>No loans.</Text>}
        {loans.map((row) => (
          <Row key={row.id} name={row.name || "Loan"} note="Original principal"
               value={formatEuros(row.principalEur)} tone="danger" />
        ))}
      </Panel>
    </ScrollView>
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
