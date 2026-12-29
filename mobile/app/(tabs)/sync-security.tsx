import { CameraView, useCameraPermissions } from "expo-camera";
import { useRef, useState } from "react";
import { Modal, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useApp } from "../../src/AppProvider";
import { formatConflictFields } from "../../src/conflictPresentation";
import { useDisplayMoney } from "../../src/CurrencyWarning";
import { useEditSheet } from "../../src/editSheet";
import { parsePairingPayload } from "../../src/pairing";
import { useSyncStatus } from "../../src/SyncStatus";
import { describeChange, syncAction } from "../../src/syncText";
import { useThemeColors } from "../../src/theme";
import { Button } from "../../src/ui";

export default function SyncSecurityScreen() {
  const colors = useThemeColors();
  const {
    account, biometricAvailable, biometricEnabled, bootstrap, conflicts, pair, pending,
    pullInfo, rejected, resolveConflict, setSyncCode, setSyncUrl, sync, syncCode,
    syncBusy, syncError, syncInfo, syncToken, syncUrl, toggleBiometric, ...ledger
  } = useApp();
  const { openEditor, editSheet } = useEditSheet();
  const status = useSyncStatus();
  const shown = useDisplayMoney();
  const { currency, rate, rateDay, warning } = shown;
  const [pairingOpen, setPairingOpen] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [cameraMessage, setCameraMessage] = useState<string | null>(null);
  const waiting = pending.filter((change) => !rejected.some((entry) => entry.table === change.table && entry.id === change.id));
  // The part after "#" is the certificate fingerprint. It is kept, but not shown.
  const [address, ...fingerprint] = syncUrl.split("#");
  const [cameraPermission, requestCameraPermission] = useCameraPermissions();
  const [scannerOpen, setScannerOpen] = useState(false);
  const [localMessage, setLocalMessage] = useState<string | null>(null);
  const [scanned, setScanned] = useState<{ ok: boolean; text: string } | null>(null);
  const scanningRef = useRef(false);
  const cameraRef = useRef<CameraView>(null);
  const card = [styles.card, { backgroundColor: colors.surface, borderColor: colors.border }];
  const input = [styles.input, { backgroundColor: colors.field, borderColor: colors.border, color: colors.text }];

  return (
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <View style={card}>
        <View style={[styles.profile, { borderBottomColor: colors.border }]}>
          <View style={[styles.avatar, { backgroundColor: colors.soft }]} accessible={false} importantForAccessibility="no-hide-descendants">
            <Text style={[styles.initial, { color: colors.primary }]}>{Array.from(account?.name.trim() ?? "")[0]?.toUpperCase()}</Text>
          </View>
          <View style={styles.profileText}>
            <Text accessibilityRole="header" style={[styles.name, { color: colors.text }]}>{account?.name}</Text>
            <Text style={[styles.caption, { color: colors.muted }]}>Local profile</Text>
          </View>
        </View>
        <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>PC sync</Text>
        <View style={styles.state}>
          <View style={[styles.dot, { backgroundColor: status.tone === "muted" ? colors.teal : colors[status.tone] }]} />
          <Text style={[styles.subtitle, { flex: 1, color: status.tone === "muted" ? colors.text : colors[status.tone] }]}>{status.title}</Text>
        </View>
        {status.detail !== "" && (syncToken || status.tone !== "muted") && <Text style={[styles.detail, { color: colors.muted }]}>{status.detail}</Text>}
        {syncError && <Text style={{ color: colors.danger }}>{syncError}</Text>}
        {syncInfo && <Text style={{ color: colors.success }}>{syncInfo}</Text>}
        {pullInfo && <Text style={{ color: colors.muted }}>{pullInfo}</Text>}
        {syncToken && (
          <>
            <Button kind="primary" title={syncBusy ? "Syncing…" : "Sync now"} disabled={syncBusy} onPress={() => { void sync(); }} />
            <Text style={{ color: colors.muted }}>
              {syncAction(pending.length)}{" "}
              {biometricEnabled
                ? "With the biometric lock on, the app syncs only when you tap this button or choose a version."
                : "The app also does this by itself when you come back to it."}
            </Text>
          </>
        )}
        {!syncToken && pending.length > 0 && (
          <Text style={[styles.detail, { color: colors.muted }]}>
            {pending.length} local {pending.length === 1 ? "change" : "changes"} will be sent to your PC on the first sync after pairing.
          </Text>
        )}

        {rejected.length > 0 && (
          <View style={[styles.conflict, { borderColor: colors.danger }]}>
            <Text style={[styles.subtitle, { color: colors.text }]}>Not accepted by the PC</Text>
            <Text style={{ color: colors.muted }}>
              The PC does not have these changes. Correct them, then sync again.
            </Text>
            {rejected.map((entry) => {
              const { text, kind } = describeChange(
                pending.find((change) => change.table === entry.table && change.id === entry.id) ?? { ...entry, fields: {} }, ledger, shown);
              return (
                <View key={`${entry.table}-${entry.id}`} style={styles.entry}>
                  <Text style={{ color: colors.text }}>
                    {text}: <Text style={{ color: colors.danger }}>{entry.error}</Text>
                  </Text>
                  {kind && <Button title="Correct" accessibilityLabel={`Correct ${text}`} onPress={() => openEditor(kind, entry.id)} />}
                </View>
              );
            })}
          </View>
        )}

        {conflicts.map((conflict) => {
          const fields = formatConflictFields(conflict.device_value, conflict.server_value);
          return (
          <View key={String(conflict.id)} style={[styles.conflict, { borderColor: colors.warning }]}>
            <Text style={{ color: colors.text }}>
              {describeChange({ table: conflict.table_name, id: conflict.record_id, fields: conflict.device_value ?? {} }, ledger, shown).text} was changed on the phone and on the PC. Choose the version to keep.
            </Text>
            {fields.map((field, index) => (
              <View key={`${field.key}-${index}`} style={[styles.conflictField, { borderColor: colors.border }]}>
                <Text style={[styles.conflictFieldName, { color: colors.text }]}>{field.key}</Text>
                <Text style={[styles.conflictValue, { color: colors.text }]}>
                  <Text style={{ color: colors.muted }}>Device: </Text>{field.device}
                </Text>
                <Text style={[styles.conflictValue, { color: colors.text }]}>
                  <Text style={{ color: colors.muted }}>PC: </Text>{field.server}
                </Text>
              </View>
            ))}
            {fields.length === 0 && (
              <Text style={{ color: colors.muted }}>No field values available to compare.</Text>
            )}
            <View style={styles.actions}>
              <Button
                title="Keep mine"
                accessibilityLabel="Keep mine (Device value)"
                disabled={syncBusy}
                onPress={() => { void resolveConflict(conflict.id, "device"); }}
              />
              <Button
                title="Keep PC"
                accessibilityLabel="Keep PC value"
                disabled={syncBusy}
                onPress={() => { void resolveConflict(conflict.id, "server"); }}
              />
            </View>
          </View>
          );
        })}

        {syncToken && waiting.length > 0 && (
          <View style={[styles.context, { borderColor: colors.border }]}>
            <Text style={[styles.subtitle, { color: colors.text }]}>Not sent to the PC</Text>
            {waiting.slice(0, 10).map((change) => (
              <Text key={`${change.table}-${change.id}`} style={{ color: colors.text }}>{describeChange(change, ledger, shown).text}</Text>
            ))}
            {waiting.length > 10 && <Text style={{ color: colors.muted }}>and {waiting.length - 10} more</Text>}
          </View>
        )}
      </View>

      <View style={card}>
        <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>Device security</Text>
        <Text style={[styles.detail, { color: colors.muted }]}>
          {biometricEnabled
            ? "Biometric lock is on. You’ll need to unlock the app each time you open it."
            : biometricAvailable
              ? "Require biometrics or your device passcode whenever the app opens."
              : "Enroll biometrics in device settings to enable app locking."}
        </Text>
        {biometricAvailable && (
          <Button
            title={biometricEnabled ? "Turn off biometric lock" : "Turn on biometric lock"}
            onPress={() => {
              setLocalMessage(null);
              void toggleBiometric(!biometricEnabled).then((changed) => {
                setLocalMessage(changed
                  ? `Biometric lock turned ${biometricEnabled ? "off" : "on"}.`
                  : "Security setting was not changed.");
              });
            }}
          />
        )}
        {localMessage && <Text style={{ color: colors.muted }}>{localMessage}</Text>}
      </View>

      <View style={card}>
        <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>{syncToken ? "Connection" : "Pair with the PC"}</Text>
        {syncToken && bootstrap && (
          <View style={[styles.context, { borderColor: colors.border }]}>
            <Text style={[styles.subtitle, { color: colors.text }]}>PC data context</Text>
            <Text style={{ color: colors.muted }}>
              Revision {bootstrap.revision} · {bootstrap.taxonomy.categories.length} categories · {Object.keys(bootstrap.rates).length} exchange rates
            </Text>
            <Text style={{ color: colors.muted }}>
              Default currency {String(bootstrap.settings.default_currency ?? "EUR")} · server {new Date(bootstrap.server_time).toLocaleString()}
            </Text>
            {currency !== "EUR" && (
              <Text style={{ color: colors.muted }}>
                Amounts are shown in {currency}: 1 EUR = {rate} {currency}{rateDay ? `, rate of ${rateDay}` : ""}. You type them in EUR, but an expense can have its own currency.
              </Text>
            )}
            {warning && <Text style={{ color: colors.warning }}>{warning}</Text>}
          </View>
        )}
        {syncToken && (
          <Button title={pairingOpen ? "Hide pairing" : "Pair again"} onPress={() => setPairingOpen(!pairingOpen)} />
        )}
        {(!syncToken || pairingOpen) && (
          <>
            <Text style={[styles.detail, { color: colors.muted }]}>
              Connect both devices to the same Wi-Fi, not mobile data, or to the same Tailscale network. On your PC, open Settings → Phones and sync → Pair a new phone.
            </Text>
            <Text style={[styles.detail, { color: colors.muted }]}>Scan the QR code to get the PC address and its certificate. Pairing is optional.</Text>
            {cameraMessage && <Text accessibilityRole="alert" style={{ color: colors.danger }}>{cameraMessage}</Text>}
            <Button kind="primary" title="Scan PC pairing QR" onPress={() => {
              setCameraMessage(null);
              const open = (granted: boolean) => {
                if (!granted) {
                  setCameraMessage("Camera permission is required to scan the pairing QR code.");
                  return;
                }
                scanningRef.current = false;
                setScanned(null);
                setScannerOpen(true);
              };
              if (cameraPermission?.granted) open(true);
              else void requestCameraPermission().then((permission) => open(permission.granted));
            }} />
            <Button title={manualOpen ? "Hide pairing details" : "Enter pairing details"} selected={manualOpen} onPress={() => setManualOpen(!manualOpen)} />
            {manualOpen && (
              <View style={styles.manual}>
                <TextInput
                  accessibilityLabel="Sync API URL"
                  style={input}
                  placeholder="Address (scan the QR code)"
                  placeholderTextColor={colors.muted}
                  value={address}
                  onChangeText={(text) => setSyncUrl([text, ...fingerprint].join("#"))}
                  autoCapitalize="none"
                  autoCorrect={false}
                />
                <TextInput
                  accessibilityLabel="Pairing code"
                  style={input}
                  placeholder="Pairing code"
                  placeholderTextColor={colors.muted}
                  value={syncCode}
                  onChangeText={setSyncCode}
                  autoCapitalize="characters"
                />
                <Button
                  title={syncBusy ? "Connecting…" : "Pair"}
                  disabled={syncBusy || !syncUrl.trim() || syncCode.trim().length < 4}
                  onPress={() => { void pair(); }}
                />
              </View>
            )}
          </>
        )}
      </View>

      {editSheet}
      <Modal visible={scannerOpen} animationType="slide" onRequestClose={() => setScannerOpen(false)}>
        <SafeAreaView style={[styles.scanner, { backgroundColor: colors.background }]}>
          <Text style={[styles.title, { color: colors.text }]}>Scan the QR code shown on your PC</Text>
          <CameraView
            ref={cameraRef}
            style={[styles.camera, scanned && {
              borderWidth: 6, borderColor: scanned.ok ? colors.success : colors.danger,
            }]}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
            onBarcodeScanned={({ data }) => {
              if (scanningRef.current) return;
              scanningRef.current = true;
              // The picture stops and the screen stays open, so the user sees the result.
              void cameraRef.current?.pausePreview();
              const payload = parsePairingPayload(data);
              if (!payload) {
                setScanned({ ok: false, text: "This is not a pairing code of Expense Tracker." });
                return;
              }
              setSyncUrl(payload.url);
              setSyncCode(payload.code);
              setScanned({ ok: true, text: `QR code read. Your PC: ${payload.url.split("#")[0]}` });
            }}
          />
          {scanned && (
            <Text accessibilityLiveRegion="polite"
                  style={[styles.subtitle, { color: scanned.ok ? colors.success : colors.danger }]}>
              {scanned.text}
            </Text>
          )}
          {scanned?.ok && (
            <Button kind="primary" title="Pair with this PC" onPress={() => { setScannerOpen(false); void pair(); }} />
          )}
          {scanned && (
            <Button title="Scan again" onPress={() => {
              setScanned(null);
              scanningRef.current = false;
              void cameraRef.current?.resumePreview();
            }} />
          )}
          <Button title="Cancel" onPress={() => setScannerOpen(false)} />
        </SafeAreaView>
      </Modal>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flexGrow: 1, padding: 16, gap: 14, paddingTop: 4, paddingBottom: 24 },
  card: { borderRadius: 18, borderWidth: StyleSheet.hairlineWidth, padding: 17, gap: 11 },
  profile: { flexDirection: "row", alignItems: "center", gap: 13, paddingBottom: 16, borderBottomWidth: StyleSheet.hairlineWidth, marginBottom: 3 },
  profileText: { flex: 1, gap: 2 },
  avatar: { width: 48, height: 48, borderRadius: 24, justifyContent: "center", alignItems: "center" },
  initial: { fontSize: 21, fontWeight: "700" },
  name: { fontSize: 21, letterSpacing: -0.55, fontWeight: "700" },
  caption: { fontSize: 13 },
  state: { flexDirection: "row", alignItems: "center", gap: 9 },
  dot: { width: 9, height: 9, borderRadius: 5 },
  detail: { fontSize: 14, lineHeight: 20 },
  manual: { gap: 10 },
  title: { fontSize: 18, letterSpacing: -0.35, fontWeight: "700" },
  subtitle: { fontSize: 15, fontWeight: "600" },
  input: { minHeight: 48, fontSize: 16, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  conflict: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 8 },
  conflictField: { borderWidth: 1, borderRadius: 8, padding: 8, gap: 3 },
  conflictFieldName: { fontWeight: "700" },
  conflictValue: { lineHeight: 20 },
  entry: { gap: 6 },
  context: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 6 },
  scanner: { flex: 1, padding: 16, gap: 12 },
  camera: { flex: 1, borderRadius: 16, overflow: "hidden" },
});
