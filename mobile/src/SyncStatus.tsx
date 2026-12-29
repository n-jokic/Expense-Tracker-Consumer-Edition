import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text } from "react-native";

import { isEstimated } from "../core/src/conversion";
import { useApp } from "./AppProvider";
import { syncStatus } from "./syncText";
import { useThemeColors } from "./theme";

export function useSyncStatus() {
  const { conflicts, lastSyncAt, pending, rejected, syncBusy, syncError, syncToken } = useApp();
  return syncStatus({
    paired: syncToken !== null, busy: syncBusy, pending: pending.length, rejected: rejected.length,
    conflicts: conflicts.length, error: syncError, lastSyncAt,
  }, Date.now());
}

/** The state of the sync. A tap opens Settings, where the user can sync and correct entries. */
export function SyncStatus({ onlyIfNeeded = false }: { onlyIfNeeded?: boolean }) {
  const colors = useThemeColors();
  const router = useRouter();
  const { title, detail, tone } = useSyncStatus();
  if (onlyIfNeeded && tone === "muted") return null;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={`${title}. ${detail}`} accessibilityHint="Opens Settings"
               style={[st.status, { backgroundColor: colors.surface, borderLeftColor: tone === "muted" ? colors.border : colors[tone] }]}
               onPress={() => router.push("/(tabs)/sync-security")}>
      <Text style={[st.title, { color: tone === "muted" ? colors.text : colors[tone] }]}>{title}</Text>
      {detail !== "" && <Text style={{ color: colors.muted }}>{detail}</Text>}
    </Pressable>
  );
}

/** One line in the row of a record that the PC does not have as it is here. */
export function SyncMark({ table, id, correct = "Tap to correct." }: { table: string; id: string; correct?: string }) {
  const colors = useThemeColors();
  const { conflicts, pending, rejected, syncToken } = useApp();
  const refused = rejected.find((entry) => entry.table === table && entry.id === id);
  if (refused) return <Text style={{ color: colors.danger }}>Not accepted by the PC: {refused.error}. {correct}</Text>;
  if (conflicts.some((conflict) => conflict.table_name === table && conflict.record_id === id)) {
    return <Text style={{ color: colors.warning }}>Also changed on the PC. Choose a version in Settings.</Text>;
  }
  // Before pairing, every entry is only on the phone.
  const change = syncToken && pending.find((entry) => entry.table === table && entry.id === id);
  if (!change) return null;
  return <Text style={{ color: colors.warning }}>Not sent to the PC{isEstimated(change) ? ". The EUR value is an estimate." : ""}</Text>;
}

const st = StyleSheet.create({
  status: { minHeight: 44, justifyContent: "center", borderRadius: 14, borderLeftWidth: 4, paddingHorizontal: 16, paddingVertical: 10, gap: 2 },
  title: { fontSize: 15, fontWeight: "600" },
});
