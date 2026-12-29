import { useState } from "react";
import { Keyboard, Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useThemeColors } from "./theme";
import { Button } from "./ui";

/** The category list of the PC. A name that is not in it would be rejected at the next sync. */
export function CategoryPicker({ label, title = "Choose a category", value, categories, onChange }: {
  label: string; title?: string; value: string; categories: string[]; onChange: (category: string) => void;
}) {
  const colors = useThemeColors();
  const [open, setOpen] = useState(false);
  const known = !value || categories.includes(value);
  return (
    <View>
      <Pressable accessibilityRole="button" accessibilityLabel={`${label}: ${value || "not chosen"}`} accessibilityState={{ expanded: open }}
                 style={({ pressed }) => [st.field, { borderColor: known ? colors.border : colors.danger, backgroundColor: pressed ? colors.soft : colors.field }]}
                 onPress={() => { Keyboard.dismiss(); setOpen(true); }}>
        <Text style={[st.fieldText, { color: value ? colors.text : colors.muted }]}>{value || title}</Text>
        <Text importantForAccessibility="no" style={{ color: colors.muted }}>▾</Text>
      </Pressable>
      <Modal visible={open} animationType="slide" onRequestClose={() => setOpen(false)}>
        <SafeAreaView accessibilityViewIsModal style={[st.page, { backgroundColor: colors.background }]}>
          <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{title}</Text>
          <ScrollView keyboardShouldPersistTaps="handled" style={st.list}>
            <View style={[st.options, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              {categories.map((category, index) => {
                const selected = category === value;
                return (
                  <Pressable key={category} accessibilityRole="button" accessibilityState={{ selected }}
                             style={({ pressed }) => [st.row, {
                               borderTopWidth: index ? StyleSheet.hairlineWidth : 0,
                               borderTopColor: colors.border,
                               backgroundColor: selected || pressed ? colors.soft : colors.surface,
                             }]}
                             onPress={() => { onChange(category); setOpen(false); }}>
                    <Text style={[st.name, { color: selected ? colors.primary : colors.text }]}>{category}</Text>
                    {selected && <Text importantForAccessibility="no" style={{ color: colors.primary }}>✓</Text>}
                  </Pressable>
                );
              })}
            </View>
          </ScrollView>
          <Button title="Cancel" onPress={() => setOpen(false)} />
        </SafeAreaView>
      </Modal>
    </View>
  );
}

const NO_SUBCATEGORY = "No subcategory";

/** The PC's subcategories of one category. It shows nothing when there is nothing to choose. */
export function SubcategoryPicker({ label, value, choices = [], onChange }: {
  label: string; value: string; choices?: string[]; onChange: (subcategory: string) => void;
}) {
  const colors = useThemeColors();
  if (choices.length === 0 && !value) return null;
  return (
    <View style={{ gap: 6 }}>
      <Text style={{ color: colors.text }}>Subcategory (optional)</Text>
      <CategoryPicker label={label} title="Choose a subcategory" value={value || NO_SUBCATEGORY} categories={[NO_SUBCATEGORY, ...choices]}
                      onChange={(choice) => onChange(choice === NO_SUBCATEGORY ? "" : choice)} />
    </View>
  );
}

const st = StyleSheet.create({
  field: { minHeight: 44, flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8 },
  fieldText: { flex: 1, fontSize: 14 },
  page: { flex: 1, padding: 16, gap: 12 },
  title: { fontSize: 22, fontWeight: "700" },
  list: { flex: 1 },
  options: { borderRadius: 12, borderWidth: 1, overflow: "hidden" },
  row: { minHeight: 46, flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 14, paddingVertical: 8 },
  name: { flex: 1, fontSize: 16 },
});
