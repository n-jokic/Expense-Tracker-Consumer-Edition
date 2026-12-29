import { Slot } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useState } from "react";
import { KeyboardAvoidingView, ScrollView, StyleSheet, Text, TextInput } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { AppProvider, useApp } from "../src/AppProvider";
import { useThemeColors } from "../src/theme";
import { BrandMark, Button } from "../src/ui";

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
      <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}>
        <KeyboardAvoidingView style={{ flex: 1 }} behavior="padding">
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.welcome}>
            <BrandMark />
            <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>Expense Tracker</Text>
            <Text style={[styles.intro, { color: colors.muted }]}>Create a private profile on this phone. You can pair a computer later in Settings.</Text>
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
          </ScrollView>
        </KeyboardAvoidingView>
        <StatusBar style={colors.dark ? "light" : "dark"} />
      </SafeAreaView>
    );
  }
  return <><StatusBar style={colors.dark ? "light" : "dark"} /><Slot /></>;
}

export default function RootLayout() {
  return <AppProvider><RootGate /></AppProvider>;
}

const styles = StyleSheet.create({
  gate: { flex: 1, justifyContent: "center", padding: 24, gap: 14 },
  welcome: { flexGrow: 1, justifyContent: "center", padding: 28, gap: 16, width: "100%", maxWidth: 480, alignSelf: "center" },
  intro: { fontSize: 16, lineHeight: 23, marginBottom: 10 },
  title: { fontSize: 26, fontWeight: "700", letterSpacing: -0.65 },
  input: { fontSize: 16, minHeight: 52, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10 },
});
