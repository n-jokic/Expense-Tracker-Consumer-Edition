import { StyleSheet, Text } from "react-native";

import { displayMoney } from "../core/src/displayMoney";
import { parseDate } from "../core/src/periods";
import { useApp } from "./AppProvider";
import { useThemeColors } from "./theme";

export function useDisplayMoney() {
  return displayMoney(useApp().bootstrap, parseDate("today"));
}

/** Says when the shown amounts use an old rate, or are in EUR because there is no rate. */
export function CurrencyWarning() {
  const colors = useThemeColors();
  const { warning } = useDisplayMoney();
  return warning ? <Text style={[st.warning, { color: colors.warning }]}>{warning}</Text> : null;
}

const st = StyleSheet.create({ warning: { paddingHorizontal: 4 } });
