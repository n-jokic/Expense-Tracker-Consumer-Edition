import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { AskPage } from './AskPage';
import type { AiSettingsView, AskMessage, AskResponse, ApiClient } from '../api/client';

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
  vi.unstubAllGlobals();
});

// Pinned POST /api/web/v1/ask shape (Wave 8-C): the deterministic answer with
// its tool-call provenance, or a proposal that is NEVER auto-executed, or the
// honest requires_local_model signal with a helpful message.
const deterministicAnswer: AskResponse = {
  answer: 'Total €50.00 [aggregate_spending].',
  tool_calls: [{
    tool: 'aggregate_spending',
    arguments: { year: 2026, month: 10 },
    result: {
      total_eur: 50.0, breakdown: { Groceries: 50.0 },
      expenses: [{ date: '2026-10-02', description: 'Lidl', amount_eur: 50 }],
      _provenance: { calculation: 'aggregate_spending', row_count: 2,
                     period: '2026-10-01..2026-10-31', currency_basis: 'EUR' },
    },
    error: null,
  }],
  proposal: null, error: null, diagnostic: 'deterministic fallback',
  requires_local_model: false,
};

const proposalAnswer: AskResponse = {
  answer: 'Proposed change: set Dining Out budget to €350 — confirm to apply.',
  tool_calls: [],
  proposal: {
    type: 'budget_change', category: 'Dining Out', amount_eur: 350,
    year: 2026, month: 10, proposed: true, requires_confirmation: true,
    message: 'Proposed change: set Dining Out budget to €350 — confirm to apply.',
    current_eur: 200, revision: 'rev-1',
  },
  error: null, requires_local_model: false,
};

const needsModel: AskResponse = {
  answer: null, tool_calls: [], proposal: null, error: null,
  requires_local_model: true,
  message: 'This question needs an AI model — configure one in Settings → AI assistant.',
};

const aiNone: AiSettingsView = {
  ai_provider: 'none', ai_api_kind: null, ai_api_base: null, ai_api_model: null,
  ai_local_model: null, ai_local_gpu_layers: null, ai_local_context: null,
  revision: 'ai-rev', api_key_set: false, ai_local_runtime_ready: null,
  ai_local_runtime_diagnostic: null,
};

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    aiSettings: vi.fn().mockResolvedValue(aiNone),
    ask: vi.fn().mockResolvedValue(deterministicAnswer),
    applyAskProposal: vi.fn().mockResolvedValue({
      applied: true, requires_confirmation: false, revision: 9,
      affected_ids: ['2026-10:Dining Out'],
    }),
    ...overrides,
  } as unknown as ApiClient;
}

// The app shell keeps the chat.
function Page(props: { client: ApiClient; csrfToken: string | null; live: boolean }) {
  const [chat, onChat] = useState<AskMessage[]>([]);
  return <AskPage {...props} chat={chat} onChat={onChat} />;
}

describe('AskPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { aiSettings: vi.fn(), ask: vi.fn() } as unknown as ApiClient;
    render(<Page client={client} csrfToken={null} live={false} />);
    expect(screen.getByRole('heading', { name: 'Ask' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Ask is ready for the next feature slice.' })).toBeInTheDocument();
    expect(client.aiSettings).not.toHaveBeenCalled();
  });

  it('shows the provider banner for a configured API provider with the disclosure copy', async () => {
    const client = baseClient({
      aiSettings: vi.fn().mockResolvedValue({
        ...aiNone, ai_provider: 'api', ai_api_model: 'stub-model',
        api_key_set: true,
      }),
    });
    render(<Page client={client} csrfToken="csrf" live />);
    expect(await screen.findByText(/Provider: API/)).toBeInTheDocument();
    expect(screen.getByText(/can include transaction descriptions, dates and amounts/)).toBeInTheDocument();
    expect(client.aiSettings).toHaveBeenCalledTimes(1);
  });

  it('asks a question, renders the answer and its provenance sources', async () => {
    const client = baseClient();
    render(<Page client={client} csrfToken="csrf" live />);
    const input = await screen.findByLabelText('Your question');
    fireEvent.change(input, { target: { value: 'How much did I spend this month?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText('Total €50.00 [Monthly spending].')).toBeInTheDocument();
    expect(client.ask).toHaveBeenCalledWith('How much did I spend this month?', 'csrf', []);
    expect(screen.getByRole('table')).toHaveTextContent('Lidl');
    const sources = screen.getByRole('group', { name: /Sources — how this answer was computed/ });
    expect(sources).toBeInTheDocument();
    expect(within(sources).getByText('Monthly spending')).toBeInTheDocument();
    expect(sources).toHaveTextContent('Calculation: aggregate_spending · Rows: 2 · Period: 2026-10-01..2026-10-31 · Basis: EUR');
    // read-only ask: no mutation call happened
    expect(client.applyAskProposal).not.toHaveBeenCalled();
  });

  it('renders a proposal card with an explicit per-item Apply button', async () => {
    const client = baseClient({ ask: vi.fn().mockResolvedValue(proposalAnswer) });
    render(<Page client={client} csrfToken="csrf" live />);
    const input = await screen.findByLabelText('Your question');
    fireEvent.change(input, { target: { value: 'Set my Dining Out budget to 350' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    // The proposal message renders as the answer AND the card heading.
    const proposalText = await screen.findAllByText(/set Dining Out budget to €350/);
    expect(proposalText.length).toBeGreaterThanOrEqual(1);
    // Ask itself never mutates.
    expect(client.applyAskProposal).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    await waitFor(() => expect(client.applyAskProposal).toHaveBeenCalledTimes(1));
    expect(client.applyAskProposal).toHaveBeenCalledWith({
      type: 'budget_change', category: 'Dining Out', amount_eur: 350,
      year: 2026, month: 10, confirmed: true,
    }, 'csrf', 'rev-1', expect.any(String));
    expect(await screen.findByText(/Budget updated/)).toBeInTheDocument();
  });

  async function openProposal(client: ApiClient) {
    const view = render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.change(await screen.findByLabelText('Your question'),
                     { target: { value: 'Set my Dining Out budget to 350' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    await screen.findByRole('button', { name: 'Apply change' });
    return view;
  }

  it('shows the category, amount, period and current budget of a proposal', async () => {
    await openProposal(baseClient({ ask: vi.fn().mockResolvedValue(proposalAnswer) }));
    expect(screen.getByText('Category: Dining Out · New budget: €350.00 · Period: October 2026')).toBeInTheDocument();
    expect(screen.getByText('Replaces the current budget of €200.00.')).toBeInTheDocument();
  });

  it('offers no Apply button when the proposal has no category', async () => {
    const proposal = { ...proposalAnswer.proposal!, category: null, revision: undefined };
    const client = baseClient({ ask: vi.fn().mockResolvedValue({ ...proposalAnswer, proposal }) });
    render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Set my budget to 350' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText(/No budget category was found/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Apply change' })).toBeNull();
  });

  it('sends one request on a double-click and removes the button after success', async () => {
    const client = baseClient({ ask: vi.fn().mockResolvedValue(proposalAnswer) });
    await openProposal(client);
    const button = screen.getByRole('button', { name: 'Apply change' });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(await screen.findByText(/Budget updated/)).toBeInTheDocument();
    expect(client.applyAskProposal).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: 'Apply change' })).toBeNull();
  });

  it('reuses the key after a lost response and a rerender', async () => {
    const applyAskProposal = vi.fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ applied: true, requires_confirmation: false, revision: 9 });
    const client = baseClient({ ask: vi.fn().mockResolvedValue(proposalAnswer), applyAskProposal });
    const view = await openProposal(client);
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('never applied twice');
    view.rerender(<Page client={client} csrfToken="csrf" live />);
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    expect(await screen.findByText(/Budget updated/)).toBeInTheDocument();
    const [first, retry] = applyAskProposal.mock.calls;
    expect(retry).toEqual(first);
  });

  it('uses another key for another proposal after a lost response', async () => {
    const other = { ...proposalAnswer, proposal: { ...proposalAnswer.proposal!, amount_eur: 400 } };
    const applyAskProposal = vi.fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ applied: true, requires_confirmation: false, revision: 9 });
    const client = baseClient({
      ask: vi.fn().mockResolvedValueOnce(proposalAnswer).mockResolvedValueOnce(other), applyAskProposal,
    });
    await openProposal(client);
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    await screen.findByText(/New budget: €400.00/);
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    await screen.findByText(/Budget updated/);
    const [first, second] = applyAskProposal.mock.calls;
    expect(second[3]).not.toBe(first[3]);
  });

  it('drops a stale proposal and asks for a new one', async () => {
    const conflict = Object.assign(new Error('This budget was changed after the proposal was made.'),
                                   { status: 409, code: 'PROPOSAL_REVISION_CONFLICT' });
    await openProposal(baseClient({
      ask: vi.fn().mockResolvedValue(proposalAnswer),
      applyAskProposal: vi.fn().mockRejectedValue(conflict),
    }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply change' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('changed after the proposal');
    expect(screen.queryByRole('button', { name: 'Apply change' })).toBeNull();
  });

  it('reports the requires_local_model state honestly with the server message', async () => {
    const client = baseClient({ ask: vi.fn().mockResolvedValue(needsModel) });
    render(<Page client={client} csrfToken="csrf" live />);
    const input = await screen.findByLabelText('Your question');
    fireEvent.change(input, { target: { value: 'What mindset should I have about money?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const message = await screen.findByText(/This question needs an AI model — configure one in Settings/);
    expect(screen.getByRole('status')).toContainElement(message);
  });

  it('prefills the question from a dashboard ?ask= handoff once', () => {
    window.history.replaceState(null, '', '/?ask=How%20much%20did%20I%20spend%3F');
    const client = baseClient();
    render(<Page client={client} csrfToken="csrf" live />);
    const input = screen.getByLabelText('Your question') as HTMLInputElement;
    expect(input.value).toBe('How much did I spend?');
    // the handoff param is consumed — a reload does not re-ask
    expect(window.location.search).toBe('');
  });

  it('fills the input from the legacy starter recipes without asking', async () => {
    const client = baseClient();
    render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.click(await screen.findByRole('button', {
      name: 'Show my spending trend chart',
    }));
    const input = screen.getByLabelText('Your question') as HTMLInputElement;
    expect(input.value).toBe('Show my spending trend chart');
    expect(client.ask).not.toHaveBeenCalled();
  });

  it('keeps the chat, sends its last messages, and clears it', async () => {
    const answers = ['One.', 'Two.', 'Three.', 'Four.'];
    const client = baseClient({ ask: vi.fn(async () => ({ ...deterministicAnswer, answer: answers.shift() ?? null })) });
    render(<Page client={client} csrfToken="csrf" live />);
    for (const [question, answer] of [['Q1', 'One.'], ['Q2', 'Two.'], ['Q3', 'Three.'], ['Q4', 'Four.']]) {
      fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: question } });
      fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
      await screen.findByText(answer);
    }
    expect(client.ask).toHaveBeenNthCalledWith(1, 'Q1', 'csrf', []);
    expect(client.ask).toHaveBeenNthCalledWith(4, 'Q4', 'csrf', [
      { role: 'user', content: 'Q2' }, { role: 'assistant', content: 'Two.' },
      { role: 'user', content: 'Q3' }, { role: 'assistant', content: 'Three.' }]);
    const earlier = screen.getByRole('region', { name: 'Earlier in this chat' });
    expect(earlier).toHaveTextContent('Q1');
    expect(earlier).toHaveTextContent('Three.');
    expect(earlier).not.toHaveTextContent('Four.');
    fireEvent.click(screen.getByRole('button', { name: 'Clear chat' }));
    expect(screen.queryByText('Four.')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Earlier in this chat' })).toBeNull();
  });

  it('puts each answer after the question, says it once, and keeps a new draft', async () => {
    let reply: (answer: AskResponse) => void = () => {};
    const client = baseClient({ ask: vi.fn(() => new Promise<AskResponse>((resolve) => { reply = resolve; })) });
    render(<Page client={client} csrfToken="csrf" live />);
    const input = await screen.findByLabelText('Your question') as HTMLInputElement;
    const live = screen.getByRole('status');
    const suggestions = screen.getByText('Suggestions').closest('details')!;
    expect(live).toBeEmptyDOMElement();
    expect(suggestions.open).toBe(true);
    for (const text of ['First answer.', 'Second answer.']) {
      fireEvent.change(input, { target: { value: 'A question' } });
      fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
      expect(live).toHaveTextContent(/^Thinking…$/);
      input.focus();
      fireEvent.change(input, { target: { value: 'My next question' } });
      reply({ ...deterministicAnswer, answer: text });
      await screen.findByText(text);
      // The same live element gets the text, and it holds nothing else.
      expect(screen.getAllByRole('status')).toEqual([live]);
      expect(live.textContent).toBe(text);
      expect(live.closest('section')!.previousElementSibling).toBe(screen.getByRole('form', { name: 'Ask your data' }));
      expect(input.value).toBe('My next question');
      expect(input).toHaveFocus();
      expect(suggestions.open).toBe(false);
    }
    const earlier = screen.getByText('Earlier in this chat').closest('details')!;
    expect(earlier.open).toBe(false);
    expect(earlier).toHaveTextContent('First answer.');
  });

  it('shows an error next to the question, and the same question can be sent again', async () => {
    const client = baseClient({ ask: vi.fn().mockRejectedValueOnce(new Error('Server is not available.')).mockResolvedValue(deterministicAnswer) });
    render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Q1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Server is not available.');
    expect(alert.previousElementSibling).toBe(screen.getByRole('form', { name: 'Ask your data' }));
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText('Total €50.00 [Monthly spending].')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(client.ask).toHaveBeenNthCalledWith(2, 'Q1', 'csrf', []);
  });

  it('gives a plain name only to a source that ran, and sends the original text', async () => {
    const answer = 'Total €50.00 [aggregate_spending]. aggregate_spending [forecast] [other]';
    const client = baseClient({ ask: vi.fn().mockResolvedValue({ ...deterministicAnswer, answer }) });
    render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Q1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const shown = 'Total €50.00 [Monthly spending]. aggregate_spending [forecast] [other]';
    await screen.findByText(shown);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    await waitFor(() => expect(screen.getByRole('region', { name: 'Earlier in this chat' })).toHaveTextContent(shown));
    expect(client.ask).toHaveBeenNthCalledWith(2, 'Q1', 'csrf', [
      { role: 'user', content: 'Q1' }, { role: 'assistant', content: answer }]);
  });

  it('draws a chart from the tool rows and saves it to Home', async () => {
    const chart = { type: 'pie' as const, title: 'Spending by category', rows: [{ label: 'Groceries', amount_eur: 50 }], recipe: 'category_spending', limit: 10 };
    const addHomePanel = vi.fn().mockResolvedValue({ changed: true, message: 'Chart saved to Home.' });
    const client = baseClient({
      addHomePanel,
      ask: vi.fn().mockResolvedValue({
        ...deterministicAnswer,
        tool_calls: [{ ...deterministicAnswer.tool_calls[0], chart }, { ...deterministicAnswer.tool_calls[0], chart: { ...chart, title: 'Other', recipe: null, limit: null } }],
      }),
    });
    render(<Page client={client} csrfToken="csrf" live />);
    fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Show my category breakdown chart' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByRole('img', { name: 'Spending by category: Groceries €50.00' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Other: Groceries €50.00' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save chart to Home' }));
    await waitFor(() => expect(addHomePanel).toHaveBeenCalledWith(
      { title: 'Spending by category', recipe: 'category_spending', visualization: 'pie', limit: 10 }, 'csrf', expect.any(String)));
    expect(await screen.findByText('Chart saved to Home.')).toBeInTheDocument();
  });

  describe('a change that the model offers', () => {
    const edit: AskResponse = {
      answer: 'Change an expense: Amount 15.00 EUR. Nothing is saved until you confirm it.',
      tool_calls: [], proposal: null, error: null, requires_local_model: false,
      change: {
        action: 'update_expense', title: 'Change an expense', note: null, id: 'e1', revision: 'rev-1',
        fields: [{ label: 'Description', value: 'Lunch', was: null }, { label: 'Amount', value: '15.00 EUR', was: '12.00 EUR' }],
        body: { amount: 15 },
      },
    };
    const saved = { changed: true, revision: 3, affected_ids: ['e1'], undo_token: 'undo-1', message: 'Expense updated.' };

    async function offer(overrides: Partial<Record<keyof ApiClient, unknown>>, answer = edit) {
      const client = baseClient({ ask: vi.fn().mockResolvedValue(answer), ...overrides });
      render(<Page client={client} csrfToken="csrf" live />);
      fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Change my lunch to 15' } });
      fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
      return { client, card: await screen.findByRole('group', { name: 'Offered change' }) };
    }

    it('is saved only by Confirm, once, and can be undone', async () => {
      const updateExpense = vi.fn().mockResolvedValue(saved);
      const undoExpense = vi.fn().mockResolvedValue({ ...saved, undo_token: null, message: null });
      const { card } = await offer({ updateExpense, undoExpense });
      expect(card).toHaveTextContent('Amount: 12.00 EUR → 15.00 EUR');
      expect(updateExpense).not.toHaveBeenCalled();
      fireEvent.click(within(card).getByRole('button', { name: 'Confirm' }));
      expect(await within(card).findByText('Expense updated.')).toBeInTheDocument();
      expect(updateExpense.mock.calls).toEqual([['e1', { amount: 15 }, 'csrf', 'rev-1', expect.any(String)]]);
      expect(within(card).queryByRole('button', { name: 'Confirm' })).toBeNull();
      fireEvent.click(within(card).getByRole('button', { name: 'Undo' }));
      expect(await within(card).findByText('Change undone.')).toBeInTheDocument();
      expect(undoExpense).toHaveBeenCalledWith('undo-1', 'csrf', expect.any(String));
      expect(within(card).queryByRole('button', { name: 'Undo' })).toBeNull();
    });

    it('sends nothing after Dismiss', async () => {
      const updateExpense = vi.fn();
      const { card } = await offer({ updateExpense });
      fireEvent.click(within(card).getByRole('button', { name: 'Dismiss' }));
      expect(within(card).queryByRole('button', { name: 'Confirm' })).toBeNull();
      expect(updateExpense).not.toHaveBeenCalled();
    });

    it('closes after a conflict', async () => {
      const conflict = Object.assign(new Error('This was changed elsewhere.'), { status: 409 });
      const { card } = await offer({ updateExpense: vi.fn().mockRejectedValue(conflict) });
      fireEvent.click(within(card).getByRole('button', { name: 'Confirm' }));
      expect(await within(card).findByText('This was changed elsewhere.')).toBeInTheDocument();
      expect(within(card).queryByRole('button', { name: 'Confirm' })).toBeNull();
    });

    it('repeats a lost request with the same key', async () => {
      const updateExpense = vi.fn().mockRejectedValueOnce(new Error('Failed to fetch')).mockResolvedValue(saved);
      const { card } = await offer({ updateExpense });
      fireEvent.click(within(card).getByRole('button', { name: 'Confirm' }));
      await within(card).findByText('Failed to fetch');
      fireEvent.click(within(card).getByRole('button', { name: 'Confirm' }));
      await within(card).findByText('Expense updated.');
      expect(updateExpense.mock.calls[1][4]).toBe(updateExpense.mock.calls[0][4]);
    });

    it.each([
      ['add_expense', 'createExpense', [{ amount: 1 }, 'csrf']],
      ['delete_expense', 'deleteExpense', ['e1', 'csrf', 'rev-1']],
      ['add_income', 'logIncome', [{ amount: 1 }, 'csrf']],
      ['add_recurring_template', 'createRecurring', [{ amount: 1 }, 'csrf']],
      ['update_recurring_template', 'updateRecurring', ['e1', { amount: 1 }, 'csrf', 'rev-1']],
      ['delete_recurring_template', 'removeRecurring', ['e1', 'csrf', 'rev-1']],
    ])('%s uses the request of the normal form', async (action, method, args) => {
      const request = vi.fn().mockResolvedValue({ ...saved, undo_token: null });
      const change = { ...edit.change, action, body: { amount: 1 } } as AskResponse['change'];
      const { card } = await offer({ [method]: request }, { ...edit, change });
      fireEvent.click(within(card).getByRole('button', { name: 'Confirm' }));
      await waitFor(() => expect(request).toHaveBeenCalledWith(...args, expect.any(String)));
    });
  });
});
