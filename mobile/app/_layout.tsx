import { Slot } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useState } from "react";
import { StyleSheet, Text, TextInput } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { AppProvider, useApp } from "../src/AppProvider";
import { useThemeColors } from "../src/theme";
import { Button } from "../src/ui";

function RootGate() {
  const colors = useThemeColors();
  const {
    account, createAccount, loading, retryUnlock, startupError, unlockState,
  } = useApp();
  const [name, setName] = useState("");
  const gateStyle = [styles.gate, { backgroundColor: colors.background }];

  if (loading || unlockState === "checking") {
    return (
      <SafeAreaView style={gateStyle}>
        <Text style={[styles.title, { color: colors.text }]}>Opening your encrypted ledger…</Text>
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </SafeAreaView>
    );
  }
  if (startupError) {
    return (
      <SafeAreaView style={gateStyle}>
        <Text style={[styles.title, { color: colors.text }]}>Could not open local data</Text>
        <Text style={{ color: colors.danger }}>{startupError}</Text>
        <Text style={{ color: colors.muted }}>Restart the app. Your encrypted database was not deleted.</Text>
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </SafeAreaView>
    );
  }
  if (unlockState === "locked") {
    return (
      <SafeAreaView style={gateStyle}>
        <Text style={[styles.title, { color: colors.text }]}>Expense Tracker is locked</Text>
        <Button kind="primary" title="Unlock" onPress={() => { void retryUnlock(); }} />
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </SafeAreaView>
    );
  }
  if (!account) {
    return (
      <SafeAreaView style={gateStyle}>
        <Text style={[styles.title, { color: colors.text }]}>Expense Tracker</Text>
        <Text style={{ color: colors.muted }}>Create a private profile stored only on this device.</Text>
        <TextInput
          accessibilityLabel="Your name"
          style={[styles.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.surface }]}
          placeholder="Your name"
          placeholderTextColor={colors.muted}
          value={name}
          onChangeText={setName}
          autoCapitalize="words"
        />
        <Button
          kind="primary"
          title="Create local profile"
          disabled={!name.trim()}
          onPress={() => { void createAccount(name); }}
        />
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </SafeAreaView>
    );
  }
  return <Slot />;
}

export default function RootLayout() {
  return <AppProvider><RootGate /></AppProvider>;
}

const styles = StyleSheet.create({
  gate: { flex: 1, justifyContent: "center", padding: 24, gap: 14 },
  title: { fontSize: 24, fontWeight: "600" },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10 },
});
