import { Tabs, useRouter } from "expo-router";
import { Image, Pressable, StyleSheet, Text, View, type ColorValue } from "react-native";

import { BrandMark } from "../../src/ui";
import { useThemeColors } from "../../src/theme";

// Icons from Lucide (ISC license), the same as in the desktop app.
const icons = {
  home: require("../../assets/icons/home.png"),
  ledger: require("../../assets/icons/activity.png"),
  plan: require("../../assets/icons/plan.png"),
  wealth: require("../../assets/icons/wealth.png"),
  insights: require("../../assets/icons/insights.png"),
};
export default function TabsLayout() {
  const colors = useThemeColors();
  const router = useRouter();
  const iconOf = (name: keyof typeof icons) => ({ color, focused }: { color: ColorValue; focused: boolean }) => (
    <View style={[st.tabIcon, focused && { backgroundColor: colors.soft }]}>
      <Image source={icons[name]} style={st.icon} tintColor={color} />
    </View>
  );
  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: colors.background },
        headerShadowVisible: false,
        headerTintColor: colors.text,
        headerTitleAlign: "left",
        headerTitle: ({ children }) => (
          <View style={st.heading}>
            <BrandMark />
            <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>{children}</Text>
          </View>
        ),
        headerRight: () => (
          <Pressable accessibilityRole="button" accessibilityLabel="Settings, sync and security"
                     style={({ pressed }) => [st.control, { opacity: pressed ? 0.5 : 1 }]} onPress={() => router.push("/(tabs)/sync-security")}>
            <Image source={require("../../assets/icons/settings.png")} style={st.icon} tintColor={colors.text} />
          </Pressable>
        ),
        sceneStyle: { backgroundColor: colors.background },
        tabBarActiveTintColor: colors.primary,
        tabBarInactiveTintColor: colors.muted,
        tabBarHideOnKeyboard: true,
        tabBarLabelStyle: st.tabLabel,
        tabBarStyle: { paddingTop: 3, backgroundColor: colors.surface, borderTopColor: colors.border },
      }}
    >
      <Tabs.Screen name="home" options={{ title: "Home", tabBarIcon: iconOf("home"), tabBarAccessibilityLabel: "Home overview" }} />
      <Tabs.Screen name="ledger" options={{ title: "Activity", tabBarIcon: iconOf("ledger"), tabBarAccessibilityLabel: "Activity, log and edit entries" }} />
      <Tabs.Screen name="plan" options={{ title: "Plan", tabBarIcon: iconOf("plan"), tabBarAccessibilityLabel: "Plan savings and travel" }} />
      <Tabs.Screen name="wealth" options={{ title: "Wealth", tabBarIcon: iconOf("wealth"), tabBarAccessibilityLabel: "Wealth, term funds, assets and debt" }} />
      <Tabs.Screen name="insights" options={{ title: "Insights", tabBarIcon: iconOf("insights"), tabBarAccessibilityLabel: "Financial insights" }} />
      <Tabs.Screen name="sync-security" options={{ title: "Settings", href: null, headerRight: () => (
        <Pressable accessibilityRole="button" style={st.control} onPress={() => router.canGoBack() ? router.back() : router.replace("/(tabs)/home")}>
          <Text style={[st.done, { color: colors.primary }]}>Done</Text>
        </Pressable>
      ) }} />
    </Tabs>
  );
}

const st = StyleSheet.create({
  heading: { flexDirection: "row", gap: 10, alignItems: "center" },
  title: { fontSize: 24, letterSpacing: -0.6, fontWeight: "700" },
  control: { minWidth: 48, minHeight: 48, paddingHorizontal: 12, marginRight: 4, alignItems: "center", justifyContent: "center" },
  done: { fontWeight: "600", fontSize: 16 },
  tabIcon: { borderRadius: 16, width: 52, height: 28, alignItems: "center", justifyContent: "center" },
  icon: { width: 22, height: 22 },
  tabLabel: { fontWeight: "600", fontSize: 11 },
});
