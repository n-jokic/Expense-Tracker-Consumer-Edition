import { useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { dayLabel, monthDays, monthLabel, shiftMonth } from "../core/src/periods";
import { useThemeColors } from "./theme";
import { Button } from "./ui";

/** `value` is a day (YYYY-MM-DD), or undefined if the user must choose one in `month` (YYYY-MM). */
export function DatePicker({ label, value, month, today, invalid, onChange }: {
  label: string; value: string | undefined; month: string; today: string; invalid: boolean; onChange: (day: string) => void;
}) {
  const colors = useThemeColors();
  const [shown, setShown] = useState<string | null>(null); // the open month; null = closed
  const text = value ? `${dayLabel(value)}${value === today ? " (today)" : ""}` : `Choose a day in ${monthLabel(month)}`;
  const days = monthDays(shown ?? month);
  const choose = (day: string) => { onChange(day); setShown(null); };
  return (
    <View style={st.wrap}>
      <Pressable accessibilityRole="button" accessibilityLabel={`${label}: ${text}`}
                 style={[st.field, { borderColor: invalid ? colors.danger : colors.border, backgroundColor: colors.field }]}
                 onPress={() => setShown((value ?? month).slice(0, 7))}>
        <Text style={{ color: value ? colors.text : colors.muted }}>{text} ▾</Text>
      </Pressable>
      {!value && <Button title={`Use today, ${dayLabel(today)}`} onPress={() => onChange(today)} />}
      <Modal visible={shown !== null} animationType="slide" onRequestClose={() => setShown(null)}>
        <SafeAreaView style={[st.page, { backgroundColor: colors.background }]}>
          <ScrollView contentContainerStyle={st.wrap}>
            <View style={st.monthNav}>
              <Button title="‹" accessibilityLabel="Previous month" onPress={() => setShown((m) => m && shiftMonth(m, -1))} />
              <Text accessibilityRole="header" style={[st.month, { color: colors.text }]}>{monthLabel(shown ?? month)}</Text>
              <Button title="›" accessibilityLabel="Next month" onPress={() => setShown((m) => m && shiftMonth(m, 1))} />
            </View>
            <View style={st.grid}>
              {["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map((name) => (
                <Text key={name} accessibilityElementsHidden importantForAccessibility="no" style={[st.cell, st.center, { color: colors.muted }]}>{name}</Text>
              ))}
              {days.map((day, index) => day === null ? <View key={index} style={st.cell} /> : (
                <Pressable key={day} accessibilityRole="button" accessibilityState={{ selected: day === value }}
                           accessibilityLabel={`${dayLabel(day)}${day === today ? ", today" : ""}`}
                           style={[st.cell, st.day, {
                             backgroundColor: day === value ? colors.primary : undefined,
                             borderColor: day === today ? colors.primary : "transparent",
                           }]}
                           onPress={() => choose(day)}>
                  <Text style={[st.center, { color: day === value ? colors.onPrimary : colors.text }]}>{Number(day.slice(8))}</Text>
                </Pressable>
              ))}
            </View>
            <Button title={`Today, ${dayLabel(today)}`} onPress={() => choose(today)} />
            <Button title="Cancel" onPress={() => setShown(null)} />
          </ScrollView>
        </SafeAreaView>
      </Modal>
    </View>
  );
}

const st = StyleSheet.create({
  wrap: { gap: 8 },
  field: { minHeight: 44, borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 12 },
  page: { flex: 1, padding: 16 },
  monthNav: { flexDirection: "row", alignItems: "center", gap: 12 },
  month: { flex: 1, fontSize: 17, fontWeight: "600", textAlign: "center" },
  grid: { flexDirection: "row", flexWrap: "wrap" },
  // A little less than 1/7, so that rounding cannot push Sunday to the next line.
  cell: { width: "14.28%", paddingVertical: 4 },
  day: { minHeight: 44, justifyContent: "center", borderWidth: 1, borderRadius: 8 },
  center: { fontSize: 16, textAlign: "center" },
});
