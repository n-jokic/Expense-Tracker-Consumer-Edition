import { useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useThemeColors } from "./theme";

/** The category list of the PC. A name that is not in it would be rejected at the next sync. */
export function CategoryPicker({ label, title = "Choose a category", value, categories, onChange }: {
  label: string; title?: string; value: string; categories: string[]; onChange: (category: string) => void;
}) {
  const colors = useThemeColors();
  const [open, setOpen] = useState(false);
  const known = !value || categories.includes(value);
  return (
    <View>
      <Pressable accessibilityRole="button" accessibilityLabel={`${label}: ${value || "not chosen"}`}
                 style={[st.field, { borderColor: known ? colors.border : colors.danger, backgroundColor: colors.field }]}
                 onPress={() => setOpen(true)}>
        <Text style={{ color: value ? colors.text : colors.muted }}>{value || title} ▾</Text>
      </Pressable>
      <Modal visible={open} animationType="slide" onRequestClose={() => setOpen(false)}>
        <SafeAreaView style={[st.page, { backgroundColor: colors.background }]}>
          <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{title}</Text>
          <ScrollView>
            {categories.map((category) => (
              <Pressable key={category} accessibilityRole="button" accessibilityState={{ selected: category === value }}
                         style={[st.row, { borderBottomColor: colors.border }]}
                         onPress={() => { onChange(category); setOpen(false); }}>
                <Text style={[st.name, { color: colors.text }]}>{category === value ? "✓ " : ""}{category}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <Text accessibilityRole="button" style={[st.name, st.row, { color: colors.primary }]} onPress={() => setOpen(false)}>Cancel</Text>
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
  field: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 12 },
  page: { flex: 1, padding: 16, gap: 8 },
  title: { fontSize: 22, fontWeight: "700" },
  row: { paddingVertical: 14, borderBottomWidth: StyleSheet.hairlineWidth },
  name: { fontSize: 17 },
});
