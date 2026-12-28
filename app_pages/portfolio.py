"""
Portfolio page: track stocks/ETF holdings with free market prices
(Yahoo Finance primary, Stooq fallback). Prices refresh on login when
older than a day; last known prices survive network failures.
"""

from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

import queries as q
from db import delete_holding, get_holding_lots, get_portfolio_transactions
from services.portfolio_commands import (
    record_portfolio_buy, sell_holding_units,
)
from services.portfolio_import import commit_portfolio_import, preview_portfolio_csv
from finance import portfolio_metrics
from market_data import refresh_prices_if_due
from utils import (
    SUPPORTED_CURRENCIES, MAX_SAVINGS_TARGET, CHART_COLORS,
    fmt, to_display, get_currency_symbol,
    help_expander,
)
from ui.panel import PanelSpec, page_kpi_band, panel

user_id  = st.session_state.user_id
DC       = st.session_state.dc
rates    = st.session_state.rates
settings = st.session_state.settings
today    = date.today()

st.caption("Track stocks & ETFs — free daily prices, refreshed on login (or manually).")
help_expander("How portfolio tracking works",
              "Add a holding with its symbol, quantity and what you paid. Prices come from "
              "free public market data (Yahoo Finance with a Stooq fallback) once per day "
              "on login. If the network is down, the last known prices are kept. Value "
              "snapshots are stored daily so the value-over-time chart grows by itself.")

if (msg := st.session_state.pop("pf_flash", None)):
    st.success(msg, icon=":material/check_circle:")

# ── Overview ──────────────────────────────────────────────────────────────────
df_hold = q.holdings(user_id)

# Compute the display view once; the portfolio service remains the source of
# truth for gain/loss and all FIFO/import calculations.
rows = []
for _, h in df_hold.iterrows():
    cur = str(h["currency"] or "EUR")
    last_price = float(h["last_price"]) if pd.notna(h["last_price"]) else 0.0
    quantity   = float(h["quantity"]) if pd.notna(h["quantity"]) else 0.0
    cost_eur   = float(h["cost_eur"]) if pd.notna(h["cost_eur"]) else 0.0
    price_eur = last_price
    if cur != "EUR" and price_eur > 0:
        price_eur = price_eur / (rates.get(cur, 1.0) or 1.0)
    rows.append({
        "id": str(h["id"]), "symbol": str(h["symbol"]), "name": str(h.get("name") or ""),
        "quantity": quantity, "currency": cur,
        "last_price": last_price, "price_eur": price_eur,
        "value_eur": quantity * price_eur, "cost_eur": cost_eur,
        "last_price_date": h.get("last_price_date"),
    })
view = pd.DataFrame(rows)
m = portfolio_metrics(view.rename(columns={"price_eur": "last_price_eur"}).to_dict("records"))
if not df_hold.empty:
    page_kpi_band([
        {"label": "Market value", "value": fmt(m["value"], DC, rates)},
        {"label": "Invested", "value": fmt(m["invested"], DC, rates)},
        {"label": "Gain / loss", "value": fmt(m["gain"], DC, rates)},
        {"label": "Holdings", "value": str(len(view))},
    ])
else:
    st.info("No open holdings yet — import a broker CSV or record a buy to get started.")

with st.container(horizontal=True):
    st.caption("Overview")
    if not df_hold.empty:
        last_dates = [d.strftime("%d %b %Y") for d in df_hold["last_price_date"].dropna()] \
            if "last_price_date" in df_hold.columns else []
        st.caption("Prices last updated: " + (", ".join(sorted(set(last_dates))) if last_dates else "never"))
    else:
        st.caption("Add a holding before fetching market prices.")
    if st.button("Refresh prices", icon=":material/refresh:", key="pf_refresh",
                 disabled=df_hold.empty):
        with st.spinner("Fetching prices..."):
            n, ok = refresh_prices_if_due(user_id, force=True, cached=False)
        if ok:
            q.bump_db_version()
            st.success(f"Updated {n} holding(s)", icon=":material/check_circle:")
            st.rerun()
        else:
            st.error("Couldn't fetch prices — keeping the last known values.",
                     icon=":material/error:")

import_tab, trade_tab = st.tabs(["Import broker CSV", "Record trade"])

# ── File-first broker import ──────────────────────────────────────────────────
with import_tab:
    st.caption("Preview locally, then commit all valid trades in one transaction. "
               "IBKR imports currently support stock buys/sells from EUR-base exports.")
    fmt_label = st.radio("Format", ["Generic CSV", "IBKR Activity CSV"],
                         horizontal=True, key="portfolio_import_format")
    account_ref = st.text_input("Account label (optional)", key="portfolio_import_account")
    st.download_button(
        "Download generic template",
        data=("external_id,trade_date,side,symbol,name,quantity,price,currency,"
              "fees,tax,fx_rate,account_ref,broker\n"),
        file_name="portfolio-import-template.csv", mime="text/csv")
    upload = st.file_uploader("CSV file", type=["csv"], key="portfolio_import_file")
    if upload is not None:
        preview = preview_portfolio_csv(
            upload.getvalue(),
            format="ibkr" if fmt_label.startswith("IBKR") else "generic",
            account_ref=account_ref)
        with st.container(horizontal=True):
            for label, value in preview.counts.items():
                st.metric(label.title(), value, border=True)
        if preview.accepted:
            accepted = pd.DataFrame([row.data for row in preview.accepted])
            st.dataframe(accepted, hide_index=True)
            cash_impact = sum(
                ((-1 if row.data["side"] == "buy" else 1)
                 * ((row.data["quantity"] * row.data["price"])
                    + (row.data.get("fees") or 0)
                    + (row.data.get("tax") or 0)) / row.data["fx_rate"])
                if row.data["side"] == "buy"
                else ((row.data["quantity"] * row.data["price"])
                      - (row.data.get("fees") or 0)
                      - (row.data.get("tax") or 0)) / row.data["fx_rate"]
                for row in preview.accepted)
            st.caption(f"Expected unallocated-cash change: {fmt(cash_impact, DC, rates)}")
        if preview.rejected:
            with st.expander(f"Rejected rows ({len(preview.rejected)})", expanded=True):
                st.dataframe(pd.DataFrame([
                    {"Row": row.row_number, "Issue": row.error}
                    for row in preview.rejected]), hide_index=True)
        if preview.unsupported:
            with st.expander(f"Ignored unsupported rows ({len(preview.unsupported)})"):
                st.caption("Non-trade IBKR sections are preserved in the preview count and not imported.")
                st.dataframe(pd.DataFrame([
                    {"Row": row.row_number, "Issue": row.error}
                    for row in preview.unsupported]), hide_index=True)
        if preview.duplicates:
            st.info(f"{len(preview.duplicates)} duplicate row(s) in this file will be ignored.")
        if st.button("Import accepted trades", type="primary",
                     disabled=not preview.accepted or bool(preview.rejected),
                     icon=":material/check_circle:", key="portfolio_import_commit"):
            try:
                result = commit_portfolio_import(user_id, preview)
            except Exception as exc:
                st.error(f"Import cancelled; no rows were changed: {exc}")
            else:
                st.session_state["pf_flash"] = (
                    f"Imported {len(result.affected_ids)} trade record(s)."
                    if result.changed else "This file was already imported; nothing changed.")
                st.rerun()

# ── Add / edit holdings ───────────────────────────────────────────────────────
# Currency outside so Cost label matches immediately.
# Record trade stays as a first-class action beside import instead of being
# buried below the portfolio evidence.
with trade_tab:
    h_cur = st.selectbox("Currency", list(SUPPORTED_CURRENCIES.keys()), key="hold_cur")
    _h_sym = get_currency_symbol(h_cur)
    with st.form(f"hold_form_{h_cur}", clear_on_submit=True):
        st.markdown("**:material/add: Record buy**")
        c1, c2 = st.columns(2)
        with c1:
            h_symbol = st.text_input("Symbol", placeholder="e.g. AAPL, VWCE.DE, MSFT")
            h_name   = st.text_input("Name (optional)", placeholder="e.g. Apple Inc.")
            h_qty    = st.number_input("Quantity", min_value=0.0, step=0.01, format="%.4f")
        with c2:
            h_cost   = st.number_input(f"Total invested ({_h_sym})",
                                       min_value=0.0, max_value=MAX_SAVINGS_TARGET,
                                       step=100.0, format="%.2f")
            h_date = st.date_input("Trade / opening date", value=date.today())
            st.caption("Include fees — this is your cost basis.")
        if st.form_submit_button("Record buy", type="primary", width="stretch", icon=":material/save:"):
            if h_symbol.strip() and h_qty > 0 and h_cost > 0:
                sym = h_symbol.strip().upper()
                try:
                    record_portfolio_buy(
                        user_id, symbol=sym, name=h_name.strip(),
                        quantity=float(h_qty), price=float(h_cost) / float(h_qty),
                        currency=h_cur, fx_rate=float(rates.get(h_cur, 1.0) or 1.0),
                        trade_date=h_date, broker="manual")
                except Exception as e:
                    st.error(f"Couldn't save: {e}")
                else:
                    st.session_state["pf_flash"] = f"**{sym}** buy recorded — refresh for a market quote"
                    st.rerun()
            else:
                st.error("Enter a symbol, quantity, and total invested amount.")

# ── Portfolio view ────────────────────────────────────────────────────────────
transactions = get_portfolio_transactions(user_id)
if not transactions.empty:
    with st.expander("Transaction evidence", icon=":material/receipt_long:"):
        evidence = transactions[[
            "trade_date", "side", "symbol", "quantity", "price", "currency",
            "fees_eur", "tax_eur", "net_cash_eur", "basis_eur", "broker",
            "external_id",
        ]].sort_values("trade_date", ascending=False)
        st.dataframe(evidence, hide_index=True)
        st.caption("Evidence and reconciliation only — not a jurisdiction-specific tax filing.")
if df_hold.empty:
    st.info("No open holdings — record a buy or import a broker CSV above.")
    st.stop()

# Allocation pie
r1, r2 = st.columns(2)
with r1:
    spec = PanelSpec(id="portfolio_allocation", title="Allocation",
                     icon=":material/pie_chart:", collapsible=True,
                     default_expanded=True)
    expanded, container = panel(spec, user_id=user_id, area="portfolio")
    if expanded:
        with container:
            alloc = view[view["value_eur"] > 0]
            if not alloc.empty:
                fig = px.pie(alloc, values="value_eur", names="symbol", hole=0.45,
                             color_discrete_sequence=CHART_COLORS)
                fig.update_traces(textposition="inside", textinfo="percent+label")
                fig.update_layout(showlegend=False, margin=dict(t=0,b=0,l=0,r=0),
                                  plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig, width="stretch")
            else:
                st.caption("No live prices yet — refresh above.")

with r2:
    spec = PanelSpec(id="portfolio_value_over_time", title="Value over time",
                     icon=":material/show_chart:", collapsible=True,
                     default_expanded=True)
    expanded, container = panel(spec, user_id=user_id, area="portfolio")
    if expanded:
        with container:
            prices = q.holding_prices(user_id)
            if not prices.empty:
                vhist = []
                estimated = False
                for _, p in prices.iterrows():
                    hrow = view[view["symbol"] == p["symbol"]]
                    if hrow.empty:
                        continue
                    pv = p.get("value_eur")
                    if pv is not None and not pd.isna(pv) and float(pv) > 0:
                        value = float(pv)  # exact snapshot value (qty/rate at the time)
                    else:
                        # Legacy snapshot rows: estimate from today's quantity/rates.
                        cur = str(hrow.iloc[0]["currency"])
                        qty = float(hrow.iloc[0]["quantity"])
                        price_eur = float(p["price"])
                        if cur != "EUR" and price_eur > 0:
                            price_eur = price_eur / (rates.get(cur, 1.0) or 1.0)
                        value = qty * price_eur
                        estimated = True
                    vhist.append({"date": p["date"], "symbol": p["symbol"],
                                  "value_eur": value})
                if vhist:
                    vdf = pd.DataFrame(vhist)
                    vsum = vdf.groupby("date")["value_eur"].sum().reset_index()
                    vsum["d"] = vsum["value_eur"].apply(lambda x: to_display(x, DC, rates))
                    figv = px.area(vsum, x="date", y="d",
                                   labels={"d": f"Value ({get_currency_symbol(DC)})", "date": "Date"},
                                   color_discrete_sequence=CHART_COLORS)
                    figv.update_layout(plot_bgcolor="rgba(0,0,0,0)",
                                       paper_bgcolor="rgba(0,0,0,0)", showlegend=False)
                    st.plotly_chart(figv, width="stretch")
                    if estimated:
                        st.caption("≈ Includes days estimated from today's quantity; "
                                   "new snapshots record exact values.")
                else:
                    st.info("Snapshots start accumulating after the first refresh.")
            else:
                st.info("Snapshots start accumulating after the first refresh.")

# Holdings table
spec = PanelSpec(id="portfolio_holdings", title="Holdings",
                 icon=":material/pie_chart:", collapsible=True,
                 default_expanded=True)
expanded, container = panel(spec, user_id=user_id, area="portfolio")
if expanded:
    with container:
        csym = get_currency_symbol(DC)
        tbl = []
        for _, r in view.iterrows():
            gain = r["value_eur"] - r["cost_eur"]
            gain_pct = (gain / r["cost_eur"]) * 100 if r["cost_eur"] > 0 else None
            tbl.append({
                "Symbol": r["symbol"],
                "Name": r["name"] or r["symbol"],
                "Qty": f"{r['quantity']:,.4f}",
                "Price": r["last_price"] or None,
                "Value": to_display(r["value_eur"], DC, rates),
                "Invested": fmt(r["cost_eur"], DC, rates),
                "Gain": to_display(gain, DC, rates),
                "Gain %": gain_pct,
            })
        st.dataframe(
            pd.DataFrame(tbl),
            column_config={
                "Price": st.column_config.NumberColumn("Price", format="%.2f"),
                "Value": st.column_config.NumberColumn("Value", format=f"{csym}%.2f"),
                "Gain": st.column_config.NumberColumn("Gain", format=f"{csym}%.2f"),
                "Gain %": st.column_config.NumberColumn("Gain %", format="%+.1f%%"),
            },
            hide_index=True,
        )
        selected = st.selectbox("Open-lot detail", list(view["symbol"]),
                                key="portfolio_lot_symbol")
        holding_id = str(view.loc[view["symbol"] == selected, "id"].iloc[0])
        lots = get_holding_lots(user_id, holding_id)
        if not lots.empty:
            st.dataframe(lots[["lot_date", "quantity", "cost_eur", "rate_at_buy"]],
                         hide_index=True)


@st.dialog("Sell units")
def sell_holding_dialog(uid, holding_id, symbol, held_qty, last_price):
    """FIFO sell with an explicit broker-withholding evidence amount."""
    sc1, sc2 = st.columns(2)
    with sc1:
        s_qty = st.number_input("Quantity", min_value=0.0,
                                max_value=float(held_qty), step=0.0001,
                                format="%.4f", key=f"sell_q_{holding_id}")
    with sc2:
        s_price = st.number_input("Price / unit", min_value=0.0, step=0.01,
                                  format="%.4f",
                                  value=float(last_price or 0.0),
                                  key=f"sell_p_{holding_id}")
    s_date = st.date_input("Sale date", value=date.today(),
                           key=f"sell_d_{holding_id}")
    withheld = st.number_input("Tax withheld (EUR)", min_value=0.0,
                               value=0.0, format="%.2f",
                               key=f"sell_tax_{holding_id}",
                               help="Enter the amount shown by your broker; this app does not calculate tax filings.")
    if s_qty > 0 and s_price > 0:
        st.caption(f"Gross proceeds ≈ {s_qty * s_price:,.2f} "
                   "(holding currency; FX per your stored basis rate)")
    confirmed = False
    if last_price and s_price > 0 and abs(s_price - last_price) / last_price > 0.10:
        confirmed = st.checkbox(
            f"The price is more than 10% away from the last known price "
            f"{last_price:,.4f}. Sell at this price anyway.",
            key=f"sell_ok_{holding_id}")
    hc1, hc2 = st.columns(2)
    with hc1:
        if st.button("Cancel", key=f"sell_cancel_{holding_id}",
                     width="stretch"):
            st.rerun()
    with hc2:
        if st.button("Confirm sale", type="primary",
                     key=f"sell_go_{holding_id}", width="stretch"):
            try:
                sell_holding_units(uid, holding_id, float(s_qty),
                                   float(s_price), sell_date=s_date,
                                   withheld_tax_eur=float(withheld),
                                   confirmed=confirmed)
            except Exception as e:
                st.error(f"Couldn't sell: {e}")
                return
            st.toast(f"Sold {s_qty:,.4f} {symbol} — net proceeds moved to "
                     "unallocated.", icon=":material/check:")
            st.rerun()


@st.dialog("Remove holding?")
def remove_holding_dialog(uid, holding_id, symbol, quantity):
    """Confirm removing a holding (and its saved price history) from the portfolio."""
    st.write(f"Remove **{symbol}** from your holdings?")
    st.caption(f"Quantity: {quantity:,.4f} · This also removes its saved price history.")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Cancel", key=f"hold_cancel_{holding_id}", width="stretch"):
            st.rerun()
    with c2:
        if st.button("Delete holding", key=f"hold_confirm_{holding_id}",
                     type="primary", width="stretch"):
            try:
                delete_holding(uid, holding_id)
            except Exception as e:
                st.error(f"Couldn't save: {e}")
                return
            q.bump_db_version()
            st.toast(f"Holding **{symbol}** removed.", icon=":material/delete:")
            st.rerun()


# Manage holdings
_hold_spec = PanelSpec(id="portfolio_manage_holdings", title="Manage holdings",
                       icon=":material/edit:", default_expanded=True)
_hold_expanded, _hold_container = panel(_hold_spec, user_id=user_id, area="portfolio")
if _hold_expanded:
    with _hold_container:
        st.caption("Quantities come from recorded buys and FIFO sells. Direct edits are disabled so lots cannot drift.")
        for _, r in view.iterrows():
            mc1, mc2 = st.columns([3, 1])
            with mc1:
                st.write(f"**{r['symbol']}** — {r['name'] or ''} · qty {r['quantity']:,.4f} "
                         f"· invested {fmt(r['cost_eur'], DC, rates)}")
            with mc2:
                if st.button("Sell", icon=":material/currency_exchange:",
                             key=f"sell_open_{r['id']}", type="secondary",
                             width="stretch"):
                    sell_holding_dialog(user_id, r["id"], r["symbol"],
                                        float(r["quantity"]),
                                        float(r.get("last_price") or 0.0))
            if st.button("Remove holding", icon=":material/delete:", key=f"hold_d_{r['id']}",
                         type="secondary", width="stretch"):
                remove_holding_dialog(user_id, r["id"], r["symbol"], float(r["quantity"]))
