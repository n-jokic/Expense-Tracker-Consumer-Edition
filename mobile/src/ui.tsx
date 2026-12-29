import type { ReactNode } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { useThemeColors } from "./theme";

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
                 backgroundColor: filled ? colors.primary : colors.soft,
                 opacity: disabled ? 0.5 : pressed ? 0.8 : 1,
               }]}>
      <Text style={[st.buttonText, { color: filled ? colors.onPrimary : kind === "danger" ? colors.danger : colors.text }]}>{title}</Text>
    </Pressable>
  );
}

export function Panel({ title, children }: { title?: string; children: ReactNode }) {
  const colors = useThemeColors();
  return (
    <View style={[st.panel, { backgroundColor: colors.surface }]}>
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
  button: { minHeight: 44, minWidth: 44, borderRadius: 8, paddingHorizontal: 16, justifyContent: "center", alignItems: "center" },
  buttonText: { fontSize: 15, fontWeight: "600" },
  panel: { borderRadius: 14, padding: 16, gap: 10 },
  title: { fontSize: 16, fontWeight: "600" },
  row: { minHeight: 52, marginBottom: -8, flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 8, borderTopWidth: StyleSheet.hairlineWidth },
  rowText: { flex: 1 },
  name: { fontSize: 16 },
  value: { fontSize: 16, fontWeight: "600", fontVariant: ["tabular-nums"] },
  bar: { height: 8, borderRadius: 4 },
});
