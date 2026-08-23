import { useColorScheme } from "react-native";

const accent = {
  primary: "#0F3460",
  danger: "#E94560",
  success: "#00B050",
  warning: "#F4A261",
  blue: "#457B9D",
  teal: "#2A9D8F",
};

export function useThemeColors() {
  const dark = useColorScheme() === "dark";
  return {
    ...accent,
    dark,
    background: dark ? "#0D1520" : "#F5F7FA",
    surface: dark ? "#172333" : "#FFFFFF",
    text: dark ? "#F6F8FA" : "#172033",
    muted: dark ? "#A8B3C2" : "#667085",
    border: dark ? "#334155" : "#D7DEE8",
  };
}
