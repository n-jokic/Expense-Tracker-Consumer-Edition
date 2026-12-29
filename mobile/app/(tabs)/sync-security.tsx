import { CameraView, useCameraPermissions } from "expo-camera";
import { useRef, useState } from "react";
import { Modal, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { useApp } from "../../src/AppProvider";
import { formatConflictFields } from "../../src/conflictPresentation";
import { parsePairingPayload } from "../../src/pairing";
import { useThemeColors } from "../../src/theme";
import { Button } from "../../src/ui";

export default function SyncSecurityScreen() {
  const colors = useThemeColors();
  const {
    biometricAvailable, biometricEnabled, bootstrap, conflicts, expenses, lastSyncAt, pair, pendingCount,
    pull, pullInfo, push, rejected, resolveConflict, setSyncCode, setSyncUrl, syncCode,
    syncBusy, syncError, syncInfo, syncToken, syncUrl, toggleBiometric,
  } = useApp();
  const [cameraPermission, requestCameraPermission] = useCameraPermissions();
  const [scannerOpen, setScannerOpen] = useState(false);
  const [localMessage, setLocalMessage] = useState<string | null>(null);
  const [scanned, setScanned] = useState<{ ok: boolean; text: string } | null>(null);
  const scanningRef = useRef(false);
  const cameraRef = useRef<CameraView>(null);
  const card = [styles.card, { backgroundColor: colors.surface }];
  const input = [styles.input, { backgroundColor: colors.field, borderColor: colors.border, color: colors.text }];

  return (
    <ScrollView contentContainerStyle={[styles.page, { backgroundColor: colors.background }]}>
      <View style={card}>
        <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>Device security</Text>
        <Text style={{ color: colors.muted }}>
          {biometricEnabled
            ? "Biometric lock is on. The database key remains separate so enrollment changes cannot strand your data."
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
        <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>PC sync</Text>
        <Text style={{ color: colors.muted }}>
          The phone and the PC must be in the same network: use the same Wi-Fi, not mobile
          data. Away from home, connect both with Tailscale. Scan the QR code: it also
          holds the certificate of your PC. Local logging works without a PC.
        </Text>
        <TextInput
          accessibilityLabel="Sync API URL"
          style={input}
          placeholder="Address (scan the QR code)"
          placeholderTextColor={colors.muted}
          value={syncUrl}
          onChangeText={setSyncUrl}
          autoCapitalize="none"
          autoCorrect={false}
        />
        <Button kind="primary" title="Scan PC pairing QR" onPress={() => {
          setLocalMessage(null);
          const open = (granted: boolean) => {
            if (!granted) {
              setLocalMessage("Camera permission is required to scan the pairing QR code.");
              return;
            }
            scanningRef.current = false;
            setScanned(null);
            setScannerOpen(true);
          };
          if (cameraPermission?.granted) open(true);
          else void requestCameraPermission().then((permission) => open(permission.granted));
        }} />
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
          title={syncBusy ? "Connecting…" : syncToken ? "Pair again" : "Pair"}
          disabled={syncBusy || !syncUrl.trim() || syncCode.trim().length < 4}
          onPress={() => { void pair(); }}
        />
        {syncInfo && <Text style={{ color: colors.success }}>{syncInfo}</Text>}
        {syncToken && (
          <View style={styles.actions}>
            <Button title={syncBusy ? "Syncing…" : "Pull from PC"}
                    disabled={syncBusy} onPress={() => { void pull(); }} />
            <Button
              title={`Push ${pendingCount} pending`}
              disabled={pendingCount === 0 || syncBusy}
              onPress={() => { void push(); }}
            />
          </View>
        )}
        {syncToken && bootstrap && (
          <View style={[styles.context, { borderColor: colors.border }]}>
            <Text style={[styles.subtitle, { color: colors.text }]}>PC data context</Text>
            <Text style={{ color: colors.muted }}>
              Revision {bootstrap.revision} · {bootstrap.taxonomy.categories.length} categories · {Object.keys(bootstrap.rates).length} exchange rates
            </Text>
            <Text style={{ color: colors.muted }}>
              Default currency {String(bootstrap.settings.default_currency ?? "EUR")} · server {new Date(bootstrap.server_time).toLocaleString()}
            </Text>
          </View>
        )}
        {pullInfo && <Text style={{ color: colors.muted }}>{pullInfo}</Text>}
        {lastSyncAt && (
          <Text style={{ color: colors.muted }}>
            Last successful sync {new Date(lastSyncAt).toLocaleString()}. Sync also runs when the app returns to the foreground.
          </Text>
        )}
        {syncError && <Text style={{ color: colors.danger }}>{syncError}</Text>}

        {rejected.length > 0 && (
          <View style={[styles.conflict, { borderColor: colors.danger }]}>
            <Text style={[styles.subtitle, { color: colors.text }]}>Not accepted by the PC</Text>
            <Text style={{ color: colors.muted }}>
              These entries are still only on the phone. Correct them in the Activity tab, then sync again.
            </Text>
            {rejected.map((entry) => {
              const expense = entry.table === "expenses" ? expenses.find((e) => e.id === entry.id) : undefined;
              return (
                <Text key={`${entry.table}-${entry.id}`} style={{ color: colors.text }}>
                  {expense
                    ? `€${expense.amountEur.toFixed(2)} · ${expense.category || "no category"}${expense.note ? ` · ${expense.note}` : ""}`
                    : `${entry.table} · ${entry.id}`}: <Text style={{ color: colors.danger }}>{entry.error}</Text>
                </Text>
              );
            })}
          </View>
        )}

        {conflicts.map((conflict) => {
          const fields = formatConflictFields(conflict.device_value, conflict.server_value);
          return (
          <View key={String(conflict.id)} style={[styles.conflict, { borderColor: colors.warning }]}>
            <Text style={{ color: colors.text }}>
              Conflict on {conflict.table_name} · {conflict.record_id}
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
                onPress={() => { void resolveConflict(conflict.id, "device"); }}
              />
              <Button
                title="Keep PC"
                accessibilityLabel="Keep PC value"
                onPress={() => { void resolveConflict(conflict.id, "server"); }}
              />
            </View>
          </View>
          );
        })}
      </View>

      <Modal visible={scannerOpen} animationType="slide">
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
  page: { flexGrow: 1, padding: 16, gap: 12, paddingTop: 4 },
  card: { borderRadius: 14, padding: 16, gap: 12 },
  title: { fontSize: 16, fontWeight: "600" },
  subtitle: { fontSize: 16, fontWeight: "700" },
  input: { borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  conflict: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 8 },
  conflictField: { borderWidth: 1, borderRadius: 8, padding: 8, gap: 3 },
  conflictFieldName: { fontWeight: "700" },
  conflictValue: { lineHeight: 20 },
  context: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 6 },
  scanner: { flex: 1, padding: 16, gap: 12 },
  camera: { flex: 1, borderRadius: 16, overflow: "hidden" },
});
