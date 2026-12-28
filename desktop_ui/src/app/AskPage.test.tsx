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
  ai_local_model: null, ai_local_gpu_layers: null,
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
    expect(await screen.findByText('Total €50.00 [aggregate_spending].')).toBeInTheDocument();
    expect(client.ask).toHaveBeenCalledWith('How much did I spend this month?', 'csrf', []);
    expect(screen.getByRole('table')).toHaveTextContent('Lidl');
    const sources = screen.getByRole('group', { name: /Sources — how this answer was computed/ });
    expect(sources).toBeInTheDocument();
    expect(within(sources).getAllByText(/aggregate_spending/).length).toBeGreaterThanOrEqual(1);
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
    expect(await screen.findByRole('status', {
      name: /This question needs an AI model — configure one in Settings/,
    })).toBeInTheDocument();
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
});
