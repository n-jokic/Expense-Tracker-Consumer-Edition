import { Tabs, useRouter } from "expo-router";
import { Image, Pressable, type ColorValue } from "react-native";

import { useThemeColors } from "../../src/theme";

// Icons from Lucide (ISC license), the same as in the desktop app.
const icons = {
  home: require("../../assets/icons/home.png"),
  ledger: require("../../assets/icons/activity.png"),
  plan: require("../../assets/icons/plan.png"),
  wealth: require("../../assets/icons/wealth.png"),
  insights: require("../../assets/icons/insights.png"),
};
const iconOf = (name: keyof typeof icons) => ({ color }: { color: ColorValue }) => (
  <Image source={icons[name]} style={{ width: 24, height: 24 }} tintColor={color} />
);

export default function TabsLayout() {
  const colors = useThemeColors();
  const router = useRouter();
  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: colors.background },
        headerShadowVisible: false,
        headerTintColor: colors.text,
        headerRight: () => (
          <Pressable accessibilityRole="button" accessibilityLabel="Settings, sync and security"
                     style={{ padding: 12, marginRight: 4 }} onPress={() => router.push("/(tabs)/sync-security")}>
            <Image source={require("../../assets/icons/settings.png")} style={{ width: 24, height: 24 }} tintColor={colors.muted} />
          </Pressable>
        ),
        sceneStyle: { backgroundColor: colors.background },
        tabBarActiveTintColor: colors.primary,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: { backgroundColor: colors.surface, borderTopColor: colors.border },
      }}
    >
      <Tabs.Screen name="home" options={{ title: "Home", tabBarIcon: iconOf("home"), tabBarAccessibilityLabel: "Home overview" }} />
      <Tabs.Screen name="ledger" options={{ title: "Activity", tabBarIcon: iconOf("ledger"), tabBarAccessibilityLabel: "Activity, log and edit entries" }} />
      <Tabs.Screen name="plan" options={{ title: "Plan", tabBarIcon: iconOf("plan"), tabBarAccessibilityLabel: "Plan savings and travel" }} />
      <Tabs.Screen name="wealth" options={{ title: "Wealth", tabBarIcon: iconOf("wealth"), tabBarAccessibilityLabel: "Wealth, term funds, assets and debt" }} />
      <Tabs.Screen name="insights" options={{ title: "Insights", tabBarIcon: iconOf("insights"), tabBarAccessibilityLabel: "Financial insights" }} />
      <Tabs.Screen name="sync-security" options={{ title: "Settings", href: null, headerRight: undefined }} />
    </Tabs>
  );
}
