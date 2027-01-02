import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { isEstimated } from "../core/src/conversion";
import { useApp } from "./AppProvider";
import { syncStatus } from "./syncText";
import { useThemeColors } from "./theme";

export function useSyncStatus() {
  const colors = useThemeColors();
  const { conflicts, lastSyncAt, pending, rejected, syncBusy, syncError, syncToken, syncUnreachable } = useApp();
  const status = syncStatus({
    paired: syncToken !== null, busy: syncBusy, pending: pending.length, rejected: rejected.length,
    conflicts: conflicts.length, error: syncError, unreachable: syncUnreachable, lastSyncAt,
  }, Date.now());
  const { tone } = status;
  const calm = tone === "muted" || tone === "neutral";
  return { ...status, titleColor: calm ? colors.text : colors[tone], dotColor: tone === "muted" ? colors.teal : tone === "neutral" ? colors.muted : colors[tone] };
}

/** The state of the sync. A tap opens Settings, where the user can sync and correct entries. */
export function SyncStatus({ onlyIfNeeded = false }: { onlyIfNeeded?: boolean }) {
  const colors = useThemeColors();
  const router = useRouter();
  const { title, detail, tone, titleColor, dotColor } = useSyncStatus();
  const { syncToken } = useApp();
  if (onlyIfNeeded && tone === "muted") return null;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={`${title}. ${detail}`} accessibilityHint="Opens Settings"
               style={({ pressed }) => [st.status, { backgroundColor: pressed ? colors.soft : colors.surface, borderColor: colors.border }]}
               onPress={() => router.push("/(tabs)/sync-security")}>
      <View style={[st.dot, { backgroundColor: dotColor }]} />
      <View style={st.copy}>
        <Text style={[st.title, { color: titleColor }]}>{title}</Text>
        {detail !== "" && (syncToken || tone !== "muted") && <Text style={[st.detail, { color: colors.muted }]}>{detail}</Text>}
      </View>
      <View style={[st.arrow, { borderColor: colors.muted }]} />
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
  status: { minHeight: 48, flexDirection: "row", alignItems: "center", borderRadius: 16, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 15, paddingVertical: 11, gap: 12 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  copy: { flex: 1, gap: 2 },
  title: { fontSize: 15, fontWeight: "600" },
  detail: { fontSize: 13, lineHeight: 18 },
  arrow: { width: 8, height: 8, borderTopWidth: 1.5, borderRightWidth: 1.5, transform: [{ rotate: "45deg" }] },
});
