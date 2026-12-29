import { useEffect } from "react";
import { AccessibilityInfo, Modal, ScrollView, StyleSheet, Text, View } from "react-native";

import { useApp } from "./AppProvider";
import { useDisplayMoney } from "./CurrencyWarning";
import { SyncMark } from "./SyncStatus";
import { useThemeColors } from "./theme";
import { Button } from "./ui";
import { wealthDetails, wealthSource, type WealthRecord } from "./wealthDetails";

const GONE = "This entry is no longer in the list. A sync removed or replaced it.";

/** Read-only details of one Wealth row. `record` is undefined when a sync removed it meanwhile. */
export function WealthSheet({ record, onEdit, onClose }: {
  record: WealthRecord | undefined;
  /** Only for a row with an editor that is safe to use on the phone. */
  onEdit?: () => void;
  onClose: () => void;
}) {
  const colors = useThemeColors();
  const { conflicts, lastSyncAt, pending, syncToken } = useApp();
  const display = useDisplayMoney();
  const gone = !record;
  useEffect(() => { if (gone) AccessibilityInfo.announceForAccessibility(GONE); }, [gone]);
  const details = record && wealthDetails(record, display);
  const facts = details?.facts ?? [];
  // With an open conflict there are two versions, and the line about it says so.
  if (record && !conflicts.some((x) => x.table_name === record.table && x.record_id === record.row.id)) {
    const waiting = pending.some((x) => x.table === record.table && x.id === record.row.id);
    facts.push(["Source", wealthSource(syncToken !== null, waiting, lastSyncAt, Date.now())]);
  }

  return (
    <Modal visible transparent animationType="slide" onRequestClose={onClose}>
      <View style={st.wrap}>
        <View accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
          <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{details?.title ?? "Entry not found"}</Text>
          <ScrollView style={{ flexGrow: 0 }} contentContainerStyle={{ gap: 10 }}>
            {!details && <Text style={{ color: colors.text }}>{GONE}</Text>}
            {facts.map(([label, value]) => (
              <View key={label} accessible accessibilityLabel={`${label}: ${value}`}>
                <Text style={{ color: colors.muted }}>{label}</Text>
                <Text style={[st.value, { color: colors.text }]}>{value}</Text>
              </View>
            ))}
            {record && <SyncMark table={record.table} id={record.row.id} correct="Correct it in Settings." />}
            {details && <Text style={{ color: colors.text }}>{details.meaning}</Text>}
            {details && <Text style={{ color: colors.muted }}>{details.onPc}</Text>}
          </ScrollView>
          <View style={st.actions}>
            {record && onEdit && <Button title="Edit symbol or delete" onPress={onEdit} />}
            <Button title="Close" kind="primary" onPress={onClose} />
          </View>
        </View>
      </View>
    </Modal>
  );
}

const st = StyleSheet.create({
  wrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: { maxHeight: "90%", padding: 20, gap: 12, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
  title: { fontSize: 20, fontWeight: "600" },
  value: { fontSize: 16 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
});
