import { useColorScheme } from "react-native";

// The same colors as desktop_ui/src/styles.css.
const light = {
  background: "#F1F4F9", surface: "#FFFFFF", field: "#F6F8FC", border: "#DBE2ED",
  text: "#172033", muted: "#586579",
  primary: "#24509E", soft: "#E4ECFA", onPrimary: "#FFFFFF",
  success: "#147D4B", warning: "#A85B00", danger: "#B4233C",
};
const dark: typeof light = {
  background: "#0E1526", surface: "#16203A", field: "#0E1526", border: "#2D3A55",
  text: "#E8EDF5", muted: "#AAB7CC",
  primary: "#7EA8FF", soft: "#22315A", onPrimary: "#0E1526",
  success: "#64D69B", warning: "#FFB86C", danger: "#FF8FA0",
};

export function useThemeColors() {
  const isDark = useColorScheme() === "dark";
  return { ...(isDark ? dark : light), dark: isDark };
}
