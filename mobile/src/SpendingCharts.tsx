import { useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { monthLabel } from "../core/src/periods";
import { formatEuros } from "./planWealth";
import { spendingScale, type monthlyCashFlow, type SpendingAnalysis, type SpendingCategory } from "./spendingAnalysis";
import { useThemeColors } from "./theme";
import { Panel } from "./ui";

const months = new Intl.DateTimeFormat("en", { month: "short", timeZone: "UTC" });
const compactEuros = new Intl.NumberFormat("en", {
  style: "currency", currency: "EUR", notation: "compact", maximumFractionDigits: 2,
});
const shortMonth = (month: string) => months.format(new Date(`${month}-01T00:00:00Z`));
const plotHeight = 128;
const plotInset = 6;

type Point = { x: number; y: number };

function PlotLine({ points, color }: { points: Point[]; color: string }) {
  return (
    <>
      {points.slice(1).map((to, index) => {
        const from = points[index];
        const length = Math.hypot(to.x - from.x, to.y - from.y);
        const angle = Math.atan2(to.y - from.y, to.x - from.x);
        return <View key={index} style={[styles.segment, {
          backgroundColor: color, width: length + 0.5,
          left: (from.x + to.x - length) / 2, top: (from.y + to.y) / 2 - 1,
          transform: [{ rotate: `${angle}rad` }],
        }]} />;
      })}
      {points.length === 1 && <View style={[styles.plotDot, {
        backgroundColor: color, borderColor: color, left: points[0].x - 4, top: points[0].y - 4,
      }]} />}
    </>
  );
}

function Legend({ data, matched = false }: { data: SpendingAnalysis; matched?: boolean }) {
  const colors = useThemeColors();
  const period = (month: string) => matched
    ? `${shortMonth(month)} ${data.matchedDays === 1 ? "1" : `1–${data.matchedDays}`}`
    : shortMonth(month);
  return (
    <View style={styles.legend}>
      <View style={styles.legendKey}>
        <View style={[styles.swatch, { backgroundColor: colors.primary }]} />
        <Text style={[styles.caption, { color: colors.muted }]}>{period(data.currentMonth)}</Text>
      </View>
      <View style={styles.legendKey}>
        <View style={[styles.swatch, { backgroundColor: colors.teal }]} />
        <Text style={[styles.caption, { color: colors.muted }]}>{period(data.previousMonth)}</Text>
      </View>
    </View>
  );
}

function DayButton({ label, direction, disabled, onPress }: {
  label: string;
  direction: "‹" | "›";
  disabled: boolean;
  onPress: () => void;
}) {
  const colors = useThemeColors();
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled }}
      disabled={disabled} onPress={onPress}
      style={({ pressed }) => [styles.dayButton, {
        backgroundColor: pressed ? colors.soft : colors.surface,
        borderColor: colors.border, opacity: disabled ? 0.46 : 1,
      }]}>
      <Text style={[styles.chevron, { color: colors.text }]}>{direction}</Text>
    </Pressable>
  );
}

export function SpendingPace({ data }: { data: SpendingAnalysis }) {
  const colors = useThemeColors();
  const [width, setWidth] = useState(0);
  const [selectedDay, setSelectedDay] = useState<number | null>(null);
  const day = Math.min(selectedDay ?? data.matchedDays, data.current.length);
  const currentMonth = shortMonth(data.currentMonth);
  const previousMonth = shortMonth(data.previousMonth);
  const selection = day - 1;
  const difference = data.current[data.matchedDays - 1] - data.previous[data.matchedDays - 1];
  const hasBoth = data.hasMatchedEntries.current && data.hasMatchedEntries.previous;
  const differenceText = formatEuros(difference) === formatEuros(0) ? "Same net spending"
    : `${formatEuros(Math.abs(difference))} ${difference > 0 ? "more" : "less"} net spending`;
  const summary = hasBoth ? `${differenceText} through day ${data.matchedDays}.`
    : !data.hasMatchedEntries.previous ? `No expenses recorded through ${previousMonth} ${data.matchedDays}.`
    : `No expenses recorded through ${currentMonth} ${data.matchedDays}.`;
  const scale = spendingScale([...data.current, ...data.previous]);
  const x = (index: number) => plotInset + (Math.max(0, width - plotInset * 2) * index) / Math.max(1, data.current.length - 1);
  const y = (value: number) => plotInset + (scale.ceiling - value) / (scale.ceiling - scale.floor) * (plotHeight - plotInset * 2);
  const points = (series: number[]) => series.map((value, index) => ({ x: x(index), y: y(value) }));
  const series = [
    { id: "previous", values: data.previous, hasEntries: data.hasEntries.previous, color: colors.teal },
    { id: "current", values: data.current, hasEntries: data.hasEntries.current, color: colors.primary },
  ];
  const last = data.current.length;
  const ticks = last < 5 ? [1, last] : [1, Math.ceil(last / 2), last];
  const shortCurrent = `${currentMonth} ${day}`;
  const shortPrevious = day <= data.previous.length ? `${previousMonth} ${day}` : previousMonth;
  const earlier = day > data.previous.length ? "No matching date"
    : data.hasEntries.previous ? formatEuros(data.previous[selection]) : "No entries";
  const current = data.hasEntries.current ? formatEuros(data.current[selection]) : "No entries";

  return (
    <Panel title="Spending pace">
      {!data.hasEntries.current && !data.hasEntries.previous ? (
        <Text style={[styles.empty, { color: colors.muted, backgroundColor: colors.field }]}>
          Log an expense to see how net spending builds through the month.
        </Text>
      ) : (
        <>
          <Text style={[styles.observation, { color: colors.text }]}>{summary}</Text>
          <Legend data={data} />
          <View accessibilityElementsHidden importantForAccessibility="no-hide-descendants" style={styles.chart}>
            <View style={styles.axis}>
              {scale.ticks.map((tick) => (
                <Text key={tick} maxFontSizeMultiplier={1.15}
                  style={[styles.axisLabel, { color: colors.muted, top: y(tick) - 7 }]}>
                  {compactEuros.format(tick)}
                </Text>
              ))}
            </View>
            <View style={styles.plotFrame}>
              <View onLayout={(event) => setWidth(event.nativeEvent.layout.width)} style={styles.plot}>
                {scale.ticks.map((tick) => (
                  <View key={tick} style={[styles.gridline, { top: y(tick), backgroundColor: tick === 0 ? colors.muted : colors.border }]} />
                ))}
                {width > 0 && (
                  <>
                    {series.map((line) => line.hasEntries
                      ? <PlotLine key={line.id} points={points(line.values)} color={line.color} /> : null)}
                    <View style={[styles.cursor, { left: x(selection), backgroundColor: colors.muted }]} />
                    {series.map((line) => line.hasEntries && selection < line.values.length ? (
                      <View key={line.id} style={[styles.plotDot, {
                        backgroundColor: line.color, borderColor: colors.surface,
                        left: x(selection) - 4, top: y(line.values[selection]) - 4,
                      }]} />
                    ) : null)}
                    <Pressable accessible={false} style={StyleSheet.absoluteFill}
                      onPress={(event) => {
                        const fraction = (event.nativeEvent.locationX - plotInset) / Math.max(1, width - plotInset * 2);
                        setSelectedDay(Math.min(last, Math.max(1, Math.round(fraction * (last - 1)) + 1)));
                      }} />
                  </>
                )}
              </View>
              <View style={styles.dayAxis}>
                {Array.from(new Set(ticks)).map((tick) => (
                  <Text key={tick} maxFontSizeMultiplier={1.15}
                    style={[styles.caption, { color: colors.muted }]}>{tick}</Text>
                ))}
              </View>
            </View>
          </View>
          <View style={[styles.inspector, { backgroundColor: colors.field }]}>
            <DayButton label="Inspect previous day" direction="‹" disabled={day <= 1} onPress={() => setSelectedDay(day - 1)} />
            <View accessible accessibilityLiveRegion="polite"
              accessibilityLabel={`${shortCurrent}, ${current}; ${shortPrevious}, ${earlier}`} style={styles.readouts}>
              <View style={styles.readout}>
                <Text style={[styles.caption, { color: colors.primary }]}>{shortCurrent}</Text>
                <Text style={[styles.value, { color: colors.text }]}>{current}</Text>
              </View>
              <View style={styles.readout}>
                <Text style={[styles.caption, { color: colors.teal }]}>{shortPrevious}</Text>
                <Text style={[styles.value, { color: colors.text }]}>{earlier}</Text>
              </View>
            </View>
            <DayButton label="Inspect next day" direction="›" disabled={day >= last} onPress={() => setSelectedDay(day + 1)} />
          </View>
        </>
      )}
    </Panel>
  );
}

function CategoryBar({ value, color, floor, ceiling }: {
  value: number; color: string; floor: number; ceiling: number;
}) {
  const colors = useThemeColors();
  const span = ceiling - floor || 1;
  const origin = -floor / span;
  const end = (value - floor) / span;
  return (
    <View style={styles.categoryMeasure}>
      <View style={[styles.track, { backgroundColor: colors.border }]}>
        <View style={[styles.fill, {
          left: `${Math.min(origin, end) * 100}%`, width: `${Math.abs(end - origin) * 100}%`, backgroundColor: color,
        }]} />
        {floor < 0 && ceiling > 0 && <View style={[styles.origin, { backgroundColor: colors.muted, left: `${origin * 100}%` }]} />}
      </View>
      <Text style={[styles.value, styles.categoryAmount, { color: colors.text }]}>{formatEuros(value)}</Text>
    </View>
  );
}

function changeText(category: SpendingCategory) {
  return category.change === 0 ? "Same net spending"
    : `${formatEuros(Math.abs(category.change))} ${category.change > 0 ? "more" : "less"} net spending`;
}

export function CategorySpending({ data }: { data: SpendingAnalysis }) {
  const colors = useThemeColors();
  const [showAll, setShowAll] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const { categories } = data;
  const values = categories.flatMap((category) => [category.current, category.previous]);
  const floor = Math.min(0, ...values);
  const ceiling = Math.max(0, ...values);
  const biggest = categories.reduce<SpendingCategory | null>((best, category) =>
    best === null || Math.abs(category.change) > Math.abs(best.change) ? category : best, null);
  const canCompare = data.hasMatchedEntries.current && data.hasMatchedEntries.previous;
  const showExtra = categories.length > 4;

  return (
    <Panel title="Spending by category">
      {categories.length === 0 ? (
        <Text style={[styles.empty, { color: colors.muted, backgroundColor: colors.field }]}>
          No expenses recorded in either period through day {data.matchedDays}.
        </Text>
      ) : (
        <>
          <Text style={[styles.observation, { color: colors.text }]}>
            {canCompare && biggest?.change
              ? `${biggest.name} changed most · ${changeText(biggest)}`
              : canCompare ? "Category spending was steady." : "One period has no recorded expenses."}
          </Text>
          <Legend data={data} matched />
          {categories.slice(0, showAll ? categories.length : 4).map((category) => {
            const expanded = selected === category.name;
            return (
              <Pressable key={category.name} accessibilityRole="button" accessibilityState={{ expanded }}
                accessibilityLabel={`${category.name}. ${shortMonth(data.currentMonth)}, ${formatEuros(category.current)}. ${shortMonth(data.previousMonth)}, ${formatEuros(category.previous)}.${expanded ? ` ${changeText(category)} through day ${data.matchedDays}.` : ""}`}
                accessibilityHint={expanded ? "Hides the category change" : "Shows the category change"}
                onPress={() => setSelected(expanded ? null : category.name)}
                style={({ pressed }) => [styles.category, {
                  borderTopColor: colors.border, backgroundColor: pressed || expanded ? colors.field : colors.surface,
                }]}>
                <View style={styles.categoryHead}>
                  <Text style={[styles.categoryName, { color: colors.text }]}>{category.name}</Text>
                  <Text style={[styles.caption, { color: colors.muted }]}>{expanded ? "−" : "+"}</Text>
                </View>
                <CategoryBar value={category.current} color={colors.primary} floor={floor} ceiling={ceiling} />
                <CategoryBar value={category.previous} color={colors.teal} floor={floor} ceiling={ceiling} />
                {expanded && (
                  <Text accessibilityLiveRegion="polite" style={[styles.categoryDetail, { color: colors.text }]}>
                    {changeText(category)} through day {data.matchedDays}.
                  </Text>
                )}
              </Pressable>
            );
          })}
          {showExtra && (
            <Pressable accessibilityRole="button" accessibilityState={{ expanded: showAll }}
              onPress={() => { setShowAll(!showAll); setSelected(null); }} style={styles.showAll}>
              <Text style={[styles.action, { color: colors.primary }]}>{showAll ? "Show top categories" : `Show all ${categories.length} categories`}</Text>
            </Pressable>
          )}
        </>
      )}
    </Panel>
  );
}

export function CashFlow({ rows }: { rows: ReturnType<typeof monthlyCashFlow> }) {
  const colors = useThemeColors();
  const [selected, setSelected] = useState<string | null>(null);
  const active = rows.find(row => row.month === selected) ?? rows[rows.length - 1];
  const values = rows.map(row => row.net ?? 0);
  const high = Math.max(0, ...values);
  const low = Math.min(0, ...values);
  const scale = 96 / (high - low || 1);
  const zero = high === low ? 48 : high * scale;
  if (!rows.some(row => row.net !== null)) return null;

  return (
    <Panel title="Net cash flow">
      <Text style={[styles.caption, { color: colors.muted }]}>Income less spending · last six months through today</Text>
      <View style={styles.bars}>
        {rows.map(({ month, net }) => {
          const chosen = month === active.month;
          const tint = net === null ? colors.muted : net < 0 ? colors.danger : colors.teal;
          return (
            <Pressable key={month} accessibilityRole="button" accessibilityState={{ selected: chosen }}
              accessibilityLabel={`${monthLabel(month)}, ${net === null ? "No entries" : formatEuros(net)}`}
              style={({ pressed }) => [styles.column, { backgroundColor: pressed || chosen ? colors.field : colors.surface }]}
              onPress={() => setSelected(month)}>
              <View style={styles.barSpace}>
                <View style={[styles.gridline, { top: zero, backgroundColor: colors.muted }]} />
                {net === null ? (
                  <Text style={[styles.blank, { color: colors.muted }]}>–</Text>
                ) : (
                  <View style={[styles.cashBar, { top: zero - Math.max(net, 0) * scale,
                    height: Math.max(2, Math.abs(net) * scale), backgroundColor: tint }]} />
                )}
              </View>
              <Text style={[styles.caption, { color: chosen ? colors.primary : colors.muted }]}>{shortMonth(month)}</Text>
            </Pressable>
          );
        })}
      </View>
      <View accessibilityLiveRegion="polite" style={[styles.cashDetails, { backgroundColor: colors.field }]}>
        <View style={styles.categoryHead}>
          <Text style={[styles.categoryName, { color: colors.text }]}>{monthLabel(active.month)}</Text>
          <Text style={[styles.value, { color: (active.net ?? 0) < 0 ? colors.danger : colors.text }]}>
            {active.net === null ? "No entries" : formatEuros(active.net)}
          </Text>
        </View>
        {active.net !== null && <Text style={[styles.caption, { color: colors.muted }]}>
          Income {formatEuros(active.income)} · Spending {formatEuros(active.spending)}
        </Text>}
      </View>
    </Panel>
  );
}

const styles = StyleSheet.create({
  bars: { flexDirection: "row" },
  column: { flex: 1, alignItems: "center", borderRadius: 9, gap: 9, paddingVertical: 8 },
  barSpace: { height: 98, width: "100%", alignItems: "center", justifyContent: "center" },
  cashBar: { position: "absolute", width: "46%", borderRadius: 4 },
  cashDetails: { gap: 5, padding: 12, borderRadius: 10 },
  blank: { fontSize: 14 },
  empty: { padding: 12, borderRadius: 10, fontSize: 14, lineHeight: 20 },
  observation: { fontSize: 14, lineHeight: 20, fontWeight: "600" },
  caption: { fontSize: 12, fontWeight: "500", fontVariant: ["tabular-nums"] },
  legend: { flexDirection: "row", flexWrap: "wrap", gap: 14 },
  legendKey: { flexDirection: "row", alignItems: "center", gap: 6 },
  swatch: { width: 12, height: 4, borderRadius: 2 },
  chart: { flexDirection: "row", gap: 6 },
  axis: { width: 54, height: plotHeight, position: "relative" },
  axisLabel: { position: "absolute", right: 0, fontSize: 10, fontVariant: ["tabular-nums"] },
  plotFrame: { flex: 1 },
  plot: { position: "relative", height: plotHeight },
  gridline: { position: "absolute", left: 0, right: 0, height: StyleSheet.hairlineWidth },
  segment: { position: "absolute", height: 2, borderRadius: 1 },
  cursor: { position: "absolute", top: 0, bottom: 0, width: StyleSheet.hairlineWidth },
  plotDot: { position: "absolute", width: 8, height: 8, borderRadius: 4, borderWidth: 1.5 },
  dayAxis: { flexDirection: "row", justifyContent: "space-between", paddingHorizontal: plotInset },
  inspector: { flexDirection: "row", alignItems: "center", borderRadius: 10, gap: 6, padding: 5 },
  dayButton: { width: 44, minHeight: 44, borderRadius: 8, borderWidth: StyleSheet.hairlineWidth, alignItems: "center", justifyContent: "center" },
  chevron: { fontSize: 24, lineHeight: 28, fontWeight: "600" },
  readouts: { flex: 1, flexDirection: "row", flexWrap: "wrap", gap: 5 },
  readout: { flexGrow: 1, flexBasis: 65, alignItems: "center" },
  value: { fontSize: 13, fontWeight: "600", fontVariant: ["tabular-nums"] },
  category: { gap: 3, borderTopWidth: StyleSheet.hairlineWidth, paddingVertical: 6 },
  categoryHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 12 },
  categoryName: { flex: 1, fontSize: 14, fontWeight: "700" },
  categoryMeasure: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 18 },
  track: { flex: 1, height: 5, position: "relative", borderRadius: 3 },
  fill: { position: "absolute", height: 5, borderRadius: 3 },
  origin: { position: "absolute", top: -1, width: 1, height: 7 },
  categoryAmount: { width: "34%", minWidth: 65, textAlign: "right" },
  categoryDetail: { paddingTop: 5, fontSize: 13, lineHeight: 18 },
  showAll: { minHeight: 44, justifyContent: "center" },
  action: { fontSize: 14, fontWeight: "600" },
});
