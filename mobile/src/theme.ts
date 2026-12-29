import { useColorScheme } from "react-native";

// The same colors as desktop_ui/src/styles.css.
const light = {
  background: "#F5F5F3", surface: "#FFFFFF", field: "#F8F8F6", border: "#DFE3E1",
  text: "#202323", muted: "#606968",
  primary: "#AB410C", soft: "#FEECDF", onPrimary: "#FFFFFF",
  success: "#087555", warning: "#965000", danger: "#B32637",
  orange: "#E46A2E", teal: "#008577", purple: "#8063CB", blue: "#437ABE",
};
const dark: typeof light = {
  background: "#111415", surface: "#1B1F20", field: "#15191A", border: "#343B3C",
  text: "#F3F4EF", muted: "#A1ADAE",
  primary: "#FFAB71", soft: "#432B1F", onPrimary: "#21160E",
  success: "#68D6AD", warning: "#F8BF64", danger: "#FF9188",
  orange: "#FF9351", teal: "#55CEBA", purple: "#AC99F5", blue: "#7DB4FF",
};

export function useThemeColors() {
  const isDark = useColorScheme() === "dark";
  return { ...(isDark ? dark : light), dark: isDark };
}
