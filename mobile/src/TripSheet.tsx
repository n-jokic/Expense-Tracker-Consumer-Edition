import { useEffect } from "react";
import { AccessibilityInfo, Modal, ScrollView, StyleSheet, Text, View } from "react-native";

import type { TripSummary } from "../core/src/travel.ts";
import { useApp } from "./AppProvider";
import { useDisplayMoney } from "./CurrencyWarning";
import { useThemeColors } from "./theme";
import { tripFacts } from "./tripDetails";
import { Button } from "./ui";
import { wealthSource } from "./wealthDetails";

const GONE = "This trip is no longer in the list. It was deleted on the PC. Its expenses are still in Activity.";

/** Read-only details of one trip. `summary` is undefined when a sync removed it meanwhile. */
export function TripSheet({ summary, onClose }: { summary: TripSummary | undefined; onClose: () => void }) {
  const colors = useThemeColors();
  const { lastSyncAt, syncToken } = useApp();
  const display = useDisplayMoney();
  const gone = !summary;
  useEffect(() => { if (gone) AccessibilityInfo.announceForAccessibility(GONE); }, [gone]);
  const checklist = summary?.trip.checklist ?? [];

  return (
    <Modal visible transparent animationType="slide" onRequestClose={onClose}>
      <View style={st.wrap}>
        <View accessibilityViewIsModal style={[st.sheet, { backgroundColor: colors.surface }]}>
          <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{summary ? summary.trip.name || "Trip" : "Trip not found"}</Text>
          <ScrollView style={{ flexGrow: 0 }} contentContainerStyle={{ gap: 10 }}>
            {!summary && <Text style={{ color: colors.text }}>{GONE}</Text>}
            {summary && tripFacts(summary, display).map(([label, value]) => (
              <View key={label} accessible accessibilityLabel={`${label}: ${value}`}>
                <Text style={{ color: colors.muted }}>{label}</Text>
                <Text style={[st.value, { color: colors.text }]}>{value}</Text>
              </View>
            ))}
            {checklist.length > 0 && (
              <View>
                <Text style={{ color: colors.muted }}>Packing checklist, {checklist.filter((item) => item.done).length} of {checklist.length} packed</Text>
                {checklist.map((item, index) => (
                  <Text key={index} accessibilityLabel={`${item.text}, ${item.done ? "packed" : "not packed"}`}
                        style={[st.value, { color: item.done ? colors.muted : colors.text }]}>{item.done ? "✓" : "○"} {item.text}</Text>
                ))}
              </View>
            )}
            {summary && (
              <>
                <Text style={{ color: colors.text }}>Spent has the expenses that are linked to this trip on the PC, and the travel expenses inside its dates, up to today. An expense linked to another trip counts only there.</Text>
                <Text style={{ color: colors.muted }}>To change the trip, or see the weather, use the PC: Plan, then Travel.</Text>
                <Text style={{ color: colors.muted }}>Trip from: {wealthSource(syncToken !== null, false, lastSyncAt, Date.now())}</Text>
              </>
            )}
          </ScrollView>
          <Button title="Close" kind="primary" onPress={onClose} />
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
});
