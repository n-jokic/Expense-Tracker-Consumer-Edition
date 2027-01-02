import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type ApiClient, type Bootstrap, type ImportApplyResponse, type ImportParseResponse,
} from '../api/client';

type ImportRowState = {
  row: ImportParseResponse['rows'][number];
  date: string;
  amount: string;
  currency: string;
  description: string;
  category: string;
  subcategory: string;
  include: boolean;
};

/** For example "90,000 RSD and 12.50 EUR". */
function totalsText(totals: ImportParseResponse['incoming_totals']): string {
  return totals.map(({ currency, amount }) => `${amount.toLocaleString('en-US', {
    minimumFractionDigits: Number.isInteger(amount) ? 0 : 2, maximumFractionDigits: 2,
  })} ${currency}`).join(' and ');
}

const CONFLICT_HINT = 'The operation may have already succeeded — check the Activity list before retrying.';

const PDF_AMOUNT_LIMIT = 1_000_000;

function errorMessage(reason: unknown, fallback: string): string {
  const message = reason instanceof Error ? reason.message : fallback;
  if ((reason as { status?: number }).status === 409) return `${message} ${CONFLICT_HINT}`;
  return message;
}

export function ImportPage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [statementCurrency, setStatementCurrency] = useState('');
  const [invertSign, setInvertSign] = useState(false);
  const [preview, setPreview] = useState<ImportParseResponse | null>(null);
  const [rows, setRows] = useState<ImportRowState[]>([]);
  const [summary, setSummary] = useState<ImportApplyResponse | null>(null);
  const [confirmedCurrency, setConfirmedCurrency] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [parsing, setParsing] = useState(false);
  const [applying, setApplying] = useState(false);
  const operationKeys = useMemo(() => createOperationKeys('import'), []);

  useEffect(() => {
    if (!live) return;
    let active = true;
    client.bootstrap().then((data) => {
      if (active) setBootstrap(data);
    }).catch((reason) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load import settings');
    });
    return () => { active = false; };
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><h1>Import</h1><EmptyState message="Import is ready for the native session." /></main>;
  if (error && !bootstrap && !preview) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!bootstrap) return <main className="page" id="main-content"><LoadingState message="Loading import settings…" /></main>;

  const includedRows = rows.filter((row) => row.include);
  const incomplete = includedRows.some((row) => row.date < '1900' || !Number(row.amount));
  // The file does not name its currency: the user has to confirm it first.
  const unknownCurrency = preview?.currency_source === 'unknown';
  const currencies = Object.keys(bootstrap.rates).sort();
  const latestRateRows = rows.filter((row) => row.row.latest_rate).length;
  const aboveAmountLimit = preview?.counts.above_amount_limit ?? 0;
  const exceedsPdfAmountLimit = (row: ImportRowState) =>
    preview?.format === 'pdf' && Number(row.amount) > PDF_AMOUNT_LIMIT;
  const hasOversizedEdit = includedRows.some(exceedsPdfAmountLimit);

  function categoryOptions(current: string): string[] {
    const categories = bootstrap?.taxonomy.categories ?? [];
    return !current || categories.includes(current) ? categories : [...categories, current];
  }

  function subcategoryOptions(category: string, current: string): string[] {
    const subcategories = bootstrap?.taxonomy.subcategories[category] ?? [];
    return !current || subcategories.includes(current) ? subcategories : [...subcategories, current];
  }

  async function parseStatement(event: FormEvent, currency = statementCurrency) {
    event.preventDefault();
    if (!file) return;
    setParsing(true);
    setError(null);
    setSummary(null);
    try {
      const result = await client.parseImport(file, currency || undefined, invertSign, csrfToken ?? undefined);
      setPreview(result);
      setConfirmedCurrency(result.statement_currency);
      setRows(result.rows.map((row) => ({
        row,
        date: row.date,
        amount: String(row.amount),
        currency: row.currency,
        description: row.description,
        category: row.category,
        subcategory: row.subcategory,
        include: !row.duplicate,
      })));
    } catch (reason) {
      setPreview(null);
      setRows([]);
      setError(errorMessage(reason, 'Could not parse the statement file.'));
    } finally {
      setParsing(false);
    }
  }

  function setRow(index: number, patch: Partial<ImportRowState>) {
    setRows((current) => current.map((row, position) => (position === index ? { ...row, ...patch } : row)));
  }

  function taxonomySubcategories(category: string): string[] {
    return bootstrap?.taxonomy.subcategories[category] ?? [];
  }

  function changeRowCategory(index: number, category: string) {
    const current = rows[index];
    const keptSubcategory = taxonomySubcategories(category).includes(current.subcategory)
      ? current.subcategory
      : '';
    setRow(index, { category, subcategory: keptSubcategory });
  }

  async function applyStatement(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || includedRows.length === 0 || hasOversizedEdit || unknownCurrency) return;
    setApplying(true);
    setError(null);
    const scope = 'import-apply';
    try {
      const result = await withOperationKey(operationKeys, scope, () => client.applyImport({
        rows: includedRows.map(({ date, amount, currency, description, category, subcategory }) => ({
          date,
          description,
          amount: Number(amount),
          currency: currency || null,
          category: category || null,
          subcategory: subcategory || null,
        })),
        statement_currency: preview?.statement_currency || statementCurrency || null,
        // Without these the server cannot tell a second equal purchase from the tracked one.
        skipped_duplicates: rows.filter((row) => row.row.duplicate && !row.include)
          .map(({ row: { date, description, amount, currency } }) => ({ date, description, amount, currency })),
      }, csrfToken, operationKeys.key(scope)));
      setSummary(result);
    } catch (reason) {
      setError(errorMessage(reason, 'Could not import the selected rows.'));
    } finally {
      setApplying(false);
    }
  }

  return (
    <main className="page" id="main-content">
      <h1>Import</h1>
      <p className="muted">Review a bank statement before anything is written to your tracker.</p>
      <form className="state-card activity-form" aria-label="Import statement" onSubmit={parseStatement}>
        <h2>Statement file</h2>
        <label htmlFor="import-file">Statement file (.csv or .pdf)</label>
        <input id="import-file" type="file" accept=".csv,.pdf" onChange={(event) => {
          setFile(event.target.files?.[0] ?? null);
          setPreview(null);
          setRows([]);
          setSummary(null);
        }} />
        <label htmlFor="import-statement-currency">Statement currency</label>
        <select id="import-statement-currency" value={statementCurrency} onChange={(event) => setStatementCurrency(event.target.value)}>
          <option value="">Detect from statement</option>
          {currencies.map((currency) => <option key={currency} value={currency}>{currency}</option>)}
        </select>
        <label htmlFor="import-invert-sign">
          <input id="import-invert-sign" type="checkbox" checked={invertSign} onChange={(event) => setInvertSign(event.target.checked)} />
          {' '}Invert amounts (statement signs are flipped)
        </label>
        <button type="submit" disabled={!file || parsing}>{parsing ? 'Parsing…' : 'Parse file'}</button>
      </form>
      <details>
        <summary>Supported formats and how to export</summary>
        <ul>
          <li>Revolut: App → Accounts → Statement → CSV</li>
          <li>N26: App → My Account → Download statements → CSV</li>
          <li>Wise: website → Statement → CSV</li>
          <li>Any other bank: a CSV with the columns Date, Description and Amount, or a PDF statement</li>
        </ul>
        <p className="muted">Only expenses are imported, credits are skipped. If your bank writes expenses as positive amounts next to negative credits, select Invert amounts. Amounts are converted to EUR with the exchange rate of their day when you import.</p>
      </details>
      {error && <ErrorState message={error} />}
      {summary && (
        <section className="state-card" role="status" aria-label="Import summary">
          <strong>Import finished.</strong>
          <p>
            {`Imported ${summary.summary.imported} · Duplicates skipped ${summary.summary.skipped_duplicate}`
              + ` · Invalid skipped ${summary.summary.skipped_invalid} · Failed ${summary.summary.failed}`}
          </p>
          {summary.message && <p className="muted">{summary.message}</p>}
          <Link to="/activity">Back to Activity</Link>
        </section>
      )}
      {preview && (
        <section className="panel" aria-label="Statement review">
          <h2>Review {preview.counts.total} parsed row(s)</h2>
          <p className="muted">
            {preview.counts.importable} importable · {preview.counts.duplicate} duplicate · {preview.counts.invalid} invalid
          </p>
          {preview.counts.incoming > 0 && (
            <p>{preview.counts.incoming === 1 ? '1 incoming payment' : `${preview.counts.incoming} incoming payments`}{unknownCurrency ? '' : ` (${totalsText(preview.incoming_totals)})`} {preview.counts.incoming === 1 ? 'is' : 'are'} not imported.</p>
          )}
          {latestRateRows > 0 && (
            <p className="muted">{latestRateRows === 1 ? '1 row has' : `${latestRateRows} rows have`} no exchange rate for the day of the expense. The latest rate is used.</p>
          )}
          {preview.counts.unreadable > 0 && (
            <ErrorState message={`${preview.counts.unreadable === 1
              ? '1 row of the file is not in this list, because its'
              : `${preview.counts.unreadable} rows of the file are not in this list, because their`
            } date or amount could not be read. Check the file and add missing expenses by hand.`} />
          )}
          {aboveAmountLimit > 0 && (
            <ErrorState message={(
              aboveAmountLimit === 1 ? '1 row was' : `${aboveAmountLimit} rows were`
            ) + ' left out because the amount limit is 1,000,000 in the statement currency.'} />
          )}
          {preview.unknown_currencies.length > 0 && (
            <ErrorState message={`Unknown currency: ${preview.unknown_currencies.join(', ')}. Those rows have no euro value yet — check them before importing.`} />
          )}
          {rows.length === 0 ? (
            <EmptyState message={preview.counts.incoming > 0
              ? 'This file has no expenses to import. If these payments are expenses, change Invert amounts and parse the file again.'
              : 'This file has no expenses to import.'} />
          ) : (<>
          {unknownCurrency && (
            <form className="inline-form" aria-label="Confirm currency" onSubmit={(event) => parseStatement(event, confirmedCurrency)}>
              <p role="status">The file does not say clearly which currency it uses. Confirm the currency before you import.</p>
              <label htmlFor="import-confirm-currency">Currency of this file</label>
              <select id="import-confirm-currency" value={confirmedCurrency} disabled={parsing}
                      onChange={(event) => setConfirmedCurrency(event.target.value)}>
                {currencies.map((currency) => <option key={currency} value={currency}>{currency}</option>)}
              </select>
              <button type="submit" disabled={parsing}>{parsing ? 'Parsing…' : `Use ${confirmedCurrency}`}</button>
            </form>
          )}
          <fieldset className="import-rows" disabled={unknownCurrency}>
          <div className="table-scroll">
            <table aria-label="Import preview" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Include</th>
                  <th scope="col">Date</th>
                  <th scope="col">Description</th>
                  <th scope="col">Category</th>
                  <th scope="col">Subcategory</th>
                  <th scope="col">Amount</th>
                  <th scope="col">In EUR</th>
                  <th scope="col">Checks</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, index) => {
                  // The server checked the values from the file, not the edited ones.
                  const edited = row.date !== row.row.date || row.currency !== row.row.currency
                    || Number(row.amount) !== row.row.amount;
                  return (
                  <tr key={`${row.row.date}-${row.row.description}-${index}`}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Import row ${index + 1}`}
                        checked={row.include}
                        onChange={(event) => setRow(index, { include: event.target.checked })}
                      />
                    </td>
                    <td>
                      <input type="date" aria-label={`Date for row ${index + 1}`} value={row.date}
                             onChange={(event) => setRow(index, { date: event.target.value })} />
                    </td>
                    <td>
                      <input
                        aria-label={`Description for row ${index + 1}`}
                        value={row.description}
                        maxLength={240}
                        onChange={(event) => setRow(index, { description: event.target.value })}
                      />
                    </td>
                    <td>
                      <select
                        aria-label={`Category for row ${index + 1}`}
                        value={row.category}
                        onChange={(event) => changeRowCategory(index, event.target.value)}
                      >
                        {categoryOptions(row.category).map((category) => <option key={category} value={category}>{category}</option>)}
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label={`Subcategory for row ${index + 1}`}
                        value={row.subcategory}
                        onChange={(event) => setRow(index, { subcategory: event.target.value })}
                      >
                        <option value="">—</option>
                        {subcategoryOptions(row.category, row.subcategory).map((subcategory) => <option key={subcategory} value={subcategory}>{subcategory}</option>)}
                      </select>
                    </td>
                    <td>
                      <input type="number" step="0.01" aria-label={`Amount for row ${index + 1}`} value={row.amount}
                             max={preview.format === 'pdf' ? PDF_AMOUNT_LIMIT : undefined}
                             onChange={(event) => setRow(index, { amount: event.target.value })} />
                      <select aria-label={`Currency for row ${index + 1}`} value={row.currency}
                              onChange={(event) => setRow(index, { currency: event.target.value })}>
                        {(currencies.includes(row.currency) ? currencies : [row.currency, ...currencies]).map((currency) => <option key={currency} value={currency}>{currency}</option>)}
                      </select>
                    </td>
                    <td>{edited ? 'on import' : unknownCurrency || row.row.amount_eur === null ? '—' : `€${row.row.amount_eur.toFixed(2)}`}</td>
                    <td>
                      {exceedsPdfAmountLimit(row)
                        ? <span>Amount exceeds the 1,000,000 limit.</span>
                        : edited && <span className="muted">Checked again on import</span>}
                      {!edited && row.row.latest_rate && <span className="muted">Latest exchange rate</span>}
                      {!edited && row.row.duplicate && <span className="duplicate-badge">Duplicate</span>}
                      {!edited && row.row.issues.length > 0 && (
                        <ul className="import-issues">
                          {row.row.issues.map((issue) => <li key={issue}>{issue}</li>)}
                        </ul>
                      )}
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </fieldset>
          <form className="inline-form" aria-label="Apply import" onSubmit={applyStatement}>
            <button type="submit" disabled={!csrfToken || applying || includedRows.length === 0 || incomplete || hasOversizedEdit || unknownCurrency}>
              {applying ? 'Importing…' : `Import ${includedRows.length} selected row${includedRows.length === 1 ? '' : 's'}`}
            </button>
            {incomplete && <p className="muted">Every selected row needs a date (1900 or later) and an amount.</p>}
          </form>
          </>)}
        </section>
      )}
    </main>
  );
}
