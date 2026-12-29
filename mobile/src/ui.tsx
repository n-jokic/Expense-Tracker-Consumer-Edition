import type { ReactNode } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { useThemeColors } from "./theme";

export function BrandMark() {
  return (
    <View style={st.brand} accessible={false} importantForAccessibility="no-hide-descendants">
      {[8, 13, 19].map((height) => <View key={height} style={[st.stroke, { height }]} />)}
    </View>
  );
}

/** The system button prints white text on every color, which is not readable on
 * the light accent of the dark theme. */
export function Button({ title, onPress, disabled = false, kind = "soft", accessibilityLabel, selected }: {
  title: string;
  onPress: () => void;
  disabled?: boolean;
  kind?: "primary" | "soft" | "danger";
  accessibilityLabel?: string;
  selected?: boolean;
}) {
  const colors = useThemeColors();
  const filled = kind === "primary" || selected;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={accessibilityLabel ?? title}
               accessibilityState={{ disabled, selected }} disabled={disabled} onPress={onPress}
               style={({ pressed }) => [st.button, {
                 backgroundColor: filled ? colors.primary : kind === "danger" ? colors.field : colors.soft,
                 opacity: disabled ? 0.5 : pressed ? 0.8 : 1,
               }]}>
      <Text style={[st.buttonText, { color: filled ? colors.onPrimary : kind === "danger" ? colors.danger : colors.primary }]}>{title}</Text>
    </Pressable>
  );
}

export function Panel({ title, children }: { title?: string; children: ReactNode }) {
  const colors = useThemeColors();
  return (
    <View style={[st.panel, { backgroundColor: colors.surface, borderColor: colors.border }]}>
      {title && <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{title}</Text>}
      {children}
    </View>
  );
}

/** One line of a list: a name, a small note below it, and an amount. */
export function Row({ name, note, value, tone, onPress, children }: {
  name: string;
  note?: string;
  value: string;
  tone?: "success" | "danger" | "muted";
  onPress?: () => void;
  children?: ReactNode;
}) {
  const colors = useThemeColors();
  return (
    <Pressable accessibilityRole={onPress ? "button" : undefined} disabled={!onPress} onPress={onPress}
               style={[st.row, { borderTopColor: colors.border }]}>
      <View style={st.rowText}>
        <Text style={[st.name, { color: colors.text }]}>{name}</Text>
        {note ? <Text style={{ color: colors.muted }}>{note}</Text> : null}
        {children}
      </View>
      <Text style={[st.value, { color: tone ? colors[tone] : colors.text }]}>{value}</Text>
    </Pressable>
  );
}

/** `part` is from 0 to 1. The text next to a bar says the same, so it is hidden from screen readers. */
export function Bar({ part, over = false, quiet = false }: { part: number; over?: boolean; quiet?: boolean }) {
  const colors = useThemeColors();
  return (
    <View accessibilityElementsHidden importantForAccessibility="no" style={[st.bar, { backgroundColor: colors.border }]}>
      <View style={[st.bar, {
        width: `${Math.max(0, Math.min(1, part)) * 100}%`, backgroundColor: over ? colors.danger : quiet ? colors.muted : colors.primary,
      }]} />
    </View>
  );
}

const st = StyleSheet.create({
  brand: { width: 32, height: 32, borderRadius: 9, backgroundColor: "#FF9351", flexDirection: "row", gap: 4, alignItems: "flex-end", justifyContent: "center", paddingBottom: 7 },
  stroke: { width: 4, backgroundColor: "#27170D", borderRadius: 3 },
  button: { minHeight: 48, minWidth: 44, borderRadius: 12, paddingVertical: 10, paddingHorizontal: 15, justifyContent: "center", alignItems: "center" },
  buttonText: { fontSize: 15, fontWeight: "600", textAlign: "center" },
  panel: { borderRadius: 18, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 10 },
  title: { fontSize: 18, letterSpacing: -0.35, fontWeight: "700" },
  row: { minHeight: 52, marginBottom: -8, flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 8, borderTopWidth: StyleSheet.hairlineWidth },
  rowText: { flex: 1 },
  name: { fontSize: 15, fontWeight: "500" },
  value: { flexShrink: 1, textAlign: "right", fontSize: 16, fontWeight: "600", fontVariant: ["tabular-nums"] },
  bar: { height: 8, borderRadius: 4 },
});
