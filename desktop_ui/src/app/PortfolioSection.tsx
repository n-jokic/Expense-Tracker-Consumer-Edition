import { Fragment, useEffect, useState, type FormEvent } from 'react';
import type {
  ApiClient, Bootstrap, PortfolioHolding, PortfolioImportInput, PortfolioImportPreview, PortfolioResponse,
} from '../api/client';
import { DateLineChart, DonutChart } from '../components/charts';
import { ConfirmState, EmptyState, ErrorState, LoadingState } from '../components/States';
import { todayIso, usePlanActions, withCurrent } from './planActions';
import { fromEur } from './money';

const TEMPLATE = 'external_id,trade_date,side,symbol,name,quantity,price,currency,fees,tax,fx_rate,account_ref,broker\n';

// A zero gain (also -0) has no sign.
const signed = (value: number) => (value > 0 ? `+${fromEur(value)}` : fromEur(value || 0));

export function PortfolioSection({ client, csrfToken, onChanged }: {
  client: ApiClient;
  csrfToken: string | null;
  onChanged: () => Promise<void>;
}) {
  const [portfolio, setPortfolio] = useState<PortfolioResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [buy, setBuy] = useState({ symbol: '', name: '', quantity: '', total: '', currency: 'EUR', date: todayIso() });
  const [open, setOpen] = useState<{ id: string; view: 'sell' | 'remove' | 'lots' } | null>(null);
  const [sale, setSale] = useState({ quantity: '', price: '', date: '', tax: '0' });
  const [format, setFormat] = useState<PortfolioImportInput['format']>('generic');
  const [account, setAccount] = useState('');
  const [file, setFile] = useState<File | null>(null);
  // The preview keeps the input that it was made from, so the import sends the same.
  const [preview, setPreview] = useState<{ input: PortfolioImportInput; result: PortfolioImportPreview } | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  async function reload() {
    try {
      setPortfolio(await client.portfolio());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load the portfolio');
    }
  }

  const { busy, error, message, question, run } = usePlanActions('portfolio', async () => {
    await Promise.all([reload(), onChanged()]);
  });

  useEffect(() => {
    void reload();
    // Without it, only the currency list is missing.
    client.bootstrap().then(setBootstrap).catch(() => undefined);
  }, [client]);

  async function submitBuy(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken) return;
    const result = await run('buy', (key) => client.buyHolding({
      symbol: buy.symbol.trim(), name: buy.name.trim(), quantity: Number(buy.quantity),
      total: Number(buy.total), currency: buy.currency, trade_date: buy.date,
    }, csrfToken, key));
    if (result === 'saved') setBuy({ ...buy, symbol: '', name: '', quantity: '', total: '' });
  }

  async function submitSale(event: FormEvent, holding: PortfolioHolding) {
    event.preventDefault();
    if (!csrfToken) return;
    const result = await run(`sell:${holding.id}`, (key, confirmed) => client.sellHolding(holding.id, {
      quantity: Number(sale.quantity), price: Number(sale.price), sell_date: sale.date,
      withheld_tax_eur: Number(sale.tax),
    }, csrfToken, holding.revision, key, confirmed));
    if (result !== 'failed') setOpen(null);
  }

  async function confirmRemove(holding: PortfolioHolding) {
    if (!csrfToken) return;
    const result = await run(`remove:${holding.id}`,
      (key) => client.removeHolding(holding.id, csrfToken, holding.revision, key));
    if (result !== 'failed') setOpen(null);
  }

  async function submitPreview(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !file) return;
    setPreview(null);
    setPreviewError(null);
    try {
      const input = { content: await file.text(), format, account_ref: account.trim() };
      setPreview({ input, result: await client.previewPortfolioImport(input, csrfToken) });
    } catch (reason) {
      setPreviewError(reason instanceof Error ? reason.message : 'Could not read the file.');
    }
  }

  async function submitImport() {
    if (!csrfToken || !preview) return;
    const result = await run('import', (key) => client.importPortfolio(preview.input, csrfToken, key));
    if (result === 'saved') setPreview(null);
  }

  if (loadError && !portfolio) return <section className="panel"><h2>Portfolio</h2><ErrorState message={loadError} /></section>;
  if (!portfolio) return <LoadingState message="Loading your portfolio…" />;

  const { holdings, trades } = portfolio;
  const value = holdings.reduce((sum, holding) => sum + holding.value_eur, 0);
  const invested = holdings.reduce((sum, holding) => sum + holding.cost_eur, 0);
  const priceDates = [...new Set(holdings.flatMap((holding) => holding.last_price_date ?? []))].sort();
  const priced = holdings.filter((holding) => holding.value_eur > 0)
    .map((holding) => ({ label: holding.symbol, value: holding.value_eur }));
  const currencies = withCurrent(Object.keys(bootstrap?.rates ?? {}).sort(), buy.currency);
  const unpriced = holdings.filter((holding) => holding.last_price <= 0).map((holding) => holding.symbol);
  const noRate = holdings.filter((holding) => holding.no_rate).map((holding) => `${holding.symbol} (${holding.currency})`);
  const history = (
    <section>
      <h3>Value over time</h3>
      {portfolio.value_history.length === 0 ? <EmptyState message="Each price refresh adds one point per day." />
        : <DateLineChart ariaLabel="Value over time" series={[{
          label: 'Portfolio',
          points: portfolio.value_history.map((point) => ({ date: point.date, value: point.value_eur })),
        }]} />}
      {portfolio.history_estimated && <p className="muted">Some days are estimated with the exchange rate of today.</p>}
    </section>
  );
  // A new file, format or account makes the preview out of date.
  const importInput = (change: () => void) => { change(); setPreview(null); setPreviewError(null); };

  return (
    <section className="panel">
      <h2>Portfolio</h2>
      {question && <ConfirmState question={question} />}
      {(error || message) && (error ? <ErrorState message={error} /> : <p className="state-card" role="status">{message}</p>)}
      {holdings.length === 0 ? (
        <>
          <EmptyState message={trades.length > 0 ? 'No open holdings.' : 'No portfolio holdings yet.'} />
          {portfolio.value_history.length > 0 && history}
        </>
      ) : (
        <>
          <div className="kpi-grid">
            <section className="state-card"><p className="muted">Market value</p><strong className="kpi-value">{fromEur(value)}</strong></section>
            <section className="state-card"><p className="muted">Invested</p><strong className="kpi-value">{fromEur(invested)}</strong></section>
            <section className="state-card"><p className="muted">Gain / loss</p><strong className="kpi-value">{signed(value - invested)}</strong></section>
          </div>
          <p>
            <button type="button" disabled={!csrfToken || busy}
                    onClick={() => csrfToken && void run('refresh', (key) => client.refreshPrices(csrfToken, key))}>Refresh prices</button>
            <span className="muted">{` Last price: ${priceDates.join(', ') || 'never'}`}</span>
          </p>
          {unpriced.length > 0 && (
            <p className="muted">
              {`No price yet: ${unpriced.join(', ')}. The totals use the cost. The value over time starts with the first price.`}
            </p>
          )}
          {noRate.length > 0 && (
            <p className="muted">
              {`No exchange rate: ${noRate.join(', ')}. The totals use the cost. You cannot sell these holdings here.`}
            </p>
          )}
          <div className="charts-grid">
            <section>
              <h3>Allocation</h3>
              {priced.length === 0 ? <EmptyState message="No prices yet. Refresh the prices." />
                : <DonutChart slices={priced} ariaLabel={`Allocation: ${priced.map((slice) => `${slice.label} ${((slice.value / value) * 100).toFixed(1)}%`).join(', ')}`} />}
            </section>
            {history}
          </div>
          <div className="table-scroll">
            <table aria-label="Portfolio holdings" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Symbol</th><th scope="col">Name</th><th scope="col">Quantity</th>
                  <th scope="col">Last price</th><th scope="col">Invested</th><th scope="col">Value</th>
                  <th scope="col">Gain</th><th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {holdings.map((holding) => {
                  const gain = holding.value_eur - holding.cost_eur;
                  const view = open?.id === holding.id ? open.view : null;
                  return (
                    <Fragment key={holding.id}>
                      <tr>
                        <td>{holding.symbol}</td>
                        <td>{holding.name}</td>
                        <td>{holding.quantity}</td>
                        <td>{holding.last_price > 0 ? `${holding.last_price} ${holding.currency}` : 'No price'}{holding.last_price_date && <small className="muted">{` · ${holding.last_price_date}`}</small>}</td>
                        <td>{fromEur(holding.cost_eur)}</td>
                        <td>{fromEur(holding.value_eur)}{(holding.no_rate || holding.last_price <= 0) && <small className="muted">{holding.no_rate ? ' no rate, at cost' : ' at cost'}</small>}</td>
                        <td><span>{signed(gain)}</span>{holding.cost_eur > 0 && <small className="muted">{` ${((gain / holding.cost_eur) * 100).toFixed(1)}%`}</small>}</td>
                        <td>
                          <button type="button" disabled={busy || holding.no_rate} aria-label={`Sell ${holding.symbol}`} onClick={() => {
                            setOpen({ id: holding.id, view: 'sell' });
                            setSale({ quantity: '', price: String(holding.last_price || ''), date: todayIso(), tax: '0' });
                          }}>Sell</button>
                          <button type="button" aria-label={`Open lots of ${holding.symbol}`} aria-expanded={view === 'lots'}
                                  onClick={() => setOpen(view === 'lots' ? null : { id: holding.id, view: 'lots' })}>Lots</button>
                          <button type="button" disabled={busy} aria-label={`Remove ${holding.symbol}`}
                                  onClick={() => setOpen({ id: holding.id, view: 'remove' })}>Remove</button>
                        </td>
                      </tr>
                      {view && (
                        <tr>
                          <td colSpan={8}>
                            {view === 'sell' && (
                              <form className="activity-edit-form income-edit-form" aria-label={`Sell ${holding.symbol}`} onSubmit={(event) => void submitSale(event, holding)}>
                                <label>{`Quantity to sell (you have ${holding.quantity})`}
                                  <input type="number" min="0" max={holding.quantity} step="any" required value={sale.quantity}
                                         onChange={(event) => setSale({ ...sale, quantity: event.target.value })} />
                                </label>
                                <label>{`Price per unit (${holding.currency})`}
                                  <input type="number" min="0" step="any" required value={sale.price}
                                         onChange={(event) => setSale({ ...sale, price: event.target.value })} />
                                </label>
                                <label>Sale date
                                  <input type="date" required value={sale.date} onChange={(event) => setSale({ ...sale, date: event.target.value })} />
                                </label>
                                <label>Tax withheld by the broker (€)
                                  <input type="number" min="0" step="0.01" required value={sale.tax}
                                         onChange={(event) => setSale({ ...sale, tax: event.target.value })} />
                                </label>
                                <p className="muted">
                                  Proceeds before tax: about {fromEur((Number(sale.quantity) * Number(sale.price)) / (holding.latest_rate ?? 1))}.
                                  {holding.currency !== 'EUR' && ' This uses the latest exchange rate.'}
                                  {holding.currency !== 'EUR' && sale.date < todayIso() && ' The sale is booked with the rate of the sale date, if the app has one.'}
                                  {' '}The oldest units are sold first.
                                </p>
                                <button type="submit" disabled={!csrfToken || busy}>Confirm sale</button>
                                <button type="button" onClick={() => setOpen(null)}>Cancel</button>
                              </form>
                            )}
                            {view === 'remove' && (
                              <div role="group" aria-label={`Remove ${holding.symbol}?`}>
                                <p>
                                  Remove {holding.quantity} {holding.symbol} and its price history? This is not a sale: no income is recorded,
                                  and the invested {fromEur(holding.cost_eur)} counts as unallocated cash again. You cannot undo this.
                                </p>
                                <button type="button" disabled={!csrfToken || busy} onClick={() => void confirmRemove(holding)}>Remove holding</button>
                                <button type="button" onClick={() => setOpen(null)}>Cancel</button>
                              </div>
                            )}
                            {view === 'lots' && (holding.lots.length === 0 ? <p className="muted">This holding has no separate lots.</p> : (
                              <table aria-label={`Open lots of ${holding.symbol}`} className="import-table">
                                <thead><tr><th scope="col">Bought</th><th scope="col">Quantity</th><th scope="col">Cost</th><th scope="col">Exchange rate</th></tr></thead>
                                <tbody>
                                  {holding.lots.map((lot, index) => (
                                    <tr key={index}><td>{lot.date ?? '—'}</td><td>{lot.quantity}</td><td>{fromEur(lot.cost_eur)}</td><td>{lot.rate}</td></tr>
                                  ))}
                                </tbody>
                              </table>
                            ))}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      <details>
        <summary>Record a buy</summary>
        <form className="activity-form" aria-label="Record a buy" onSubmit={submitBuy}>
          <label htmlFor="buy-symbol">Symbol</label>
          <input id="buy-symbol" value={buy.symbol} maxLength={40} required placeholder="AAPL, VWCE.DE"
                 onChange={(event) => setBuy({ ...buy, symbol: event.target.value })} />
          <label htmlFor="buy-name">Holding name (optional)</label>
          <input id="buy-name" value={buy.name} maxLength={120} onChange={(event) => setBuy({ ...buy, name: event.target.value })} />
          <label htmlFor="buy-quantity">Quantity bought</label>
          <input id="buy-quantity" type="number" min="0" step="any" required value={buy.quantity}
                 onChange={(event) => setBuy({ ...buy, quantity: event.target.value })} />
          <label htmlFor="buy-total">Total paid, with fees</label>
          <input id="buy-total" type="number" min="0.01" step="0.01" required value={buy.total}
                 onChange={(event) => setBuy({ ...buy, total: event.target.value })} />
          <label htmlFor="buy-currency">Buy currency</label>
          <select id="buy-currency" value={buy.currency} onChange={(event) => setBuy({ ...buy, currency: event.target.value })}>
            {currencies.map((currency) => <option key={currency}>{currency}</option>)}
          </select>
          <label htmlFor="buy-date">Trade date</label>
          <input id="buy-date" type="date" required value={buy.date} onChange={(event) => setBuy({ ...buy, date: event.target.value })} />
          <button type="submit" disabled={!csrfToken || busy}>Record buy</button>
        </form>
      </details>

      <details>
        <summary>Import a broker file</summary>
        <form className="activity-form" aria-label="Import a broker file" onSubmit={submitPreview}>
          <label htmlFor="portfolio-format">File format</label>
          <select id="portfolio-format" value={format}
                  onChange={(event) => importInput(() => setFormat(event.target.value as PortfolioImportInput['format']))}>
            <option value="generic">Generic CSV</option>
            <option value="ibkr">IBKR Activity CSV</option>
          </select>
          <p className="muted">
            {format === 'ibkr' ? 'Only stock buys and sells from exports with EUR as base currency are supported.'
              : <a download="portfolio-import-template.csv" href={`data:text/csv;charset=utf-8,${encodeURIComponent(TEMPLATE)}`}>Download the template</a>}
          </p>
          <label htmlFor="portfolio-account">Account label (optional)</label>
          <input id="portfolio-account" value={account} maxLength={120}
                 onChange={(event) => importInput(() => setAccount(event.target.value))} />
          <label htmlFor="portfolio-file">Broker file (.csv)</label>
          <input id="portfolio-file" type="file" accept=".csv"
                 onChange={(event) => importInput(() => setFile(event.target.files?.[0] ?? null))} />
          <button type="submit" disabled={!csrfToken || !file || busy}>Preview trades</button>
        </form>
        {previewError && <ErrorState message={previewError} />}
        {preview && (
          <div role="group" aria-label="Import preview">
            <p>
              {preview.result.accepted.length} accepted · {preview.result.rejected.length} rejected
              {' '}· {preview.result.unsupported.length} not supported · {preview.result.duplicates} duplicates in the file
            </p>
            {preview.result.accepted.length > 0 && (
              <>
                <div className="table-scroll">
                  <table aria-label="Accepted trades" className="import-table">
                    <thead><tr><th scope="col">Row</th><th scope="col">Date</th><th scope="col">Side</th><th scope="col">Symbol</th><th scope="col">Quantity</th><th scope="col">Price</th><th scope="col">Fees</th><th scope="col">Tax</th><th scope="col">Exchange rate</th></tr></thead>
                    <tbody>
                      {preview.result.accepted.map((row) => (
                        <tr key={row.row}><td>{row.row}</td><td>{row.date}</td><td>{row.side}</td><td>{row.symbol}</td><td>{row.quantity}</td><td>{row.price} {row.currency}</td><td>{row.fees}</td><td>{row.tax}</td><td>{row.fx_rate}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p>Expected change of unallocated cash: {signed(preview.result.cash_change_eur)}</p>
              </>
            )}
            {(['rejected', 'unsupported'] as const).map((kind) => preview.result[kind].length > 0 && (
              <details key={kind} open={kind === 'rejected' || preview.result[kind].some((row) => row.issue.startsWith('currency'))}>
                <summary>{kind === 'rejected' ? 'Rejected rows' : 'Rows that are not supported and are skipped'}</summary>
                <ul>{preview.result[kind].map((row) => <li key={row.row}>Row {row.row}: {row.issue}</li>)}</ul>
              </details>
            ))}
            {preview.result.rejected.length > 0 && <p>Correct the rejected rows in the file, then preview it again.</p>}
            <button type="button" onClick={() => void submitImport()}
                    disabled={!csrfToken || busy || preview.result.accepted.length === 0 || preview.result.rejected.length > 0}>Import accepted trades</button>
          </div>
        )}
      </details>

      {trades.length > 0 && (
        <details>
          <summary>Trades ({trades.length})</summary>
          <div className="table-scroll">
            <table aria-label="Trades" className="import-table">
              <thead><tr><th scope="col">Date</th><th scope="col">Side</th><th scope="col">Symbol</th><th scope="col">Quantity</th><th scope="col">Price</th><th scope="col">Fees</th><th scope="col">Tax</th><th scope="col">Net cash</th><th scope="col">Cost basis</th><th scope="col">Broker</th><th scope="col">Broker ID</th></tr></thead>
              <tbody>
                {trades.map((trade) => (
                  <tr key={trade.id}>
                    <td>{trade.date}</td><td>{trade.side}</td><td>{trade.symbol}</td><td>{trade.quantity}</td>
                    <td>{Number(trade.price.toFixed(4))} {trade.currency}</td><td>{fromEur(trade.fees_eur)}</td><td>{fromEur(trade.tax_eur)}</td>
                    <td>{signed(trade.net_cash_eur)}</td><td>{fromEur(trade.basis_eur)}</td><td>{trade.broker}</td><td>{trade.external_id ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted">For your own checks only. This is not a tax report.</p>
        </details>
      )}
    </section>
  );
}
