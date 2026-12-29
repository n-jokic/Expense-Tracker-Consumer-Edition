import { useRouter } from "expo-router";
import { useState } from "react";
import { KeyboardAvoidingView, Modal, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useApp } from "./AppProvider";
import { askResult, SUGGESTIONS, type AskResult } from "./askText";
import { useDisplayMoney } from "./CurrencyWarning";
import { askQuestion } from "./syncClient";
import { useThemeColors } from "./theme";
import { Button, Panel } from "./ui";

/** Read-only questions to the paired PC. The last result stays until the next question or the lock screen,
 *  and is never stored. */
export function AskSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const colors = useThemeColors();
  const router = useRouter();
  const { pending, syncToken, syncUrl } = useApp();
  const { currency } = useDisplayMoney();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState<AskResult & { question: string; at: string; unsent: number } | null>(null);

  const ask = async (text: string) => {
    const asked = text.trim();
    if (!syncToken || !asked || busy) return;
    setQuestion(asked); setBusy(true); setError(null); setShown(null);
    try {
      const result = askResult(await askQuestion(syncUrl, syncToken, asked));
      setShown({ ...result, question: asked, at: new Date().toLocaleString(), unsent: pending.length });
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const openSettings = () => { onClose(); router.push("/(tabs)/sync-security"); };

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <SafeAreaView accessibilityViewIsModal style={{ flex: 1, backgroundColor: colors.background }}>
        <KeyboardAvoidingView behavior="padding" style={{ flex: 1 }}>
          {/* The question is above the result, so that the keyboard does not cover the result. */}
          <View style={st.top}>
            <View style={st.line}>
              <Text accessibilityRole="header" style={[st.title, { color: colors.text }]}>Ask the PC</Text>
              <Button title="Close" onPress={onClose} />
            </View>
            {syncToken && (
              <View style={st.line}>
                <TextInput
                  accessibilityLabel="Your question"
                  style={[st.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.field }]}
                  placeholder="Your question"
                  placeholderTextColor={colors.muted}
                  value={question}
                  onChangeText={setQuestion}
                  onSubmitEditing={() => { void ask(question); }}
                  submitBehavior="submit"
                  returnKeyType="send"
                  // The PC reads no more than this.
                  maxLength={500}
                />
                <Button kind="primary" title="Ask" disabled={busy || !question.trim()} onPress={() => { void ask(question); }} />
              </View>
            )}
          </View>
          <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={st.page}>
            <View accessibilityLiveRegion="polite">
              {busy && <Text style={{ color: colors.muted }}>Waiting for the PC…</Text>}
              {error && (
                <Panel title="No answer">
                  <Text style={{ color: colors.danger }}>{error}</Text>
                  <Button title="Open Settings" onPress={openSettings} />
                </Panel>
              )}
              {shown && (
                <Panel title={shown.title}>
                  <Text selectable style={[st.answer, { color: colors.text }]}>{shown.text}</Text>
                  {shown.sources.length > 0 && (
                    <>
                      <Text style={{ color: colors.text }}>Source: {shown.sources.join("; ")}</Text>
                      <Text style={{ color: colors.text }}>Currency: EUR{currency === "EUR" ? "" : `, not ${currency}. The PC answers in euros.`}</Text>
                      {shown.unsent > 0 && (
                        <Text style={{ color: colors.warning }}>
                          Without {shown.unsent} {shown.unsent === 1 ? "change" : "changes"} of this phone that the PC does not have yet.
                        </Text>
                      )}
                    </>
                  )}
                  <Text style={{ color: colors.muted }}>“{shown.question}” · from the PC, {shown.at}</Text>
                </Panel>
              )}
            </View>
            {syncToken ? (
              <>
                <Text style={{ color: colors.muted }}>
                  The PC app must be running, in the same network. It answers these and similar questions from its own data, without an AI model. Nothing can be changed here.
                </Text>
                {SUGGESTIONS.map((text) => <Button key={text} title={text} disabled={busy} onPress={() => { void ask(text); }} />)}
              </>
            ) : (
              <>
                <Text style={{ color: colors.text }}>The PC answers the questions, so pair this phone with the PC first.</Text>
                <Button kind="primary" title="Open Settings" onPress={openSettings} />
              </>
            )}
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>
    </Modal>
  );
}

const st = StyleSheet.create({
  top: { paddingHorizontal: 16, paddingVertical: 8, gap: 8 },
  line: { flexDirection: "row", alignItems: "center", gap: 8 },
  title: { flex: 1, fontSize: 21, fontWeight: "700" },
  input: { flex: 1, minWidth: 0, minHeight: 48, fontSize: 16, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 8 },
  page: { padding: 16, paddingTop: 4, gap: 12 },
  answer: { fontSize: 16, lineHeight: 23 },
});
