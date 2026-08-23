import { Tabs } from "expo-router";

import { useThemeColors } from "../../src/theme";

export default function TabsLayout() {
  const colors = useThemeColors();
  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: colors.surface },
        headerTintColor: colors.text,
        sceneStyle: { backgroundColor: colors.background },
        tabBarActiveTintColor: colors.primary,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: { backgroundColor: colors.surface, borderTopColor: colors.border },
      }}
    >
      <Tabs.Screen name="home" options={{ title: "Home", tabBarAccessibilityLabel: "Home overview" }} />
      <Tabs.Screen name="ledger" options={{ title: "Track", tabBarAccessibilityLabel: "Track transactions" }} />
      <Tabs.Screen name="plan" options={{ title: "Plan", tabBarAccessibilityLabel: "Plan savings, debt, and assets" }} />
      <Tabs.Screen name="insights" options={{ title: "Insights", tabBarAccessibilityLabel: "Financial insights" }} />
      <Tabs.Screen name="sync-security" options={{ title: "Data", tabBarAccessibilityLabel: "Data sync and security" }} />
    </Tabs>
  );
}
