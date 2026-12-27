import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AskPage } from './AskPage';
import type { AiSettingsView, AskResponse, ApiClient } from '../api/client';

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
  ai_local_model: null, ai_local_gpu_layers: null, ocr_cloud_fallback: false,
  api_key_set: false, ai_local_runtime_ready: null,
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

describe('AskPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { aiSettings: vi.fn(), ask: vi.fn() } as unknown as ApiClient;
    render(<AskPage client={client} csrfToken={null} live={false} />);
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
    render(<AskPage client={client} csrfToken="csrf" live />);
    expect(await screen.findByText(/Provider: API/)).toBeInTheDocument();
    expect(screen.getByText(/sanitized aggregate figures/)).toBeInTheDocument();
    expect(client.aiSettings).toHaveBeenCalledTimes(1);
  });

  it('asks a question, renders the answer and its provenance sources', async () => {
    const client = baseClient();
    render(<AskPage client={client} csrfToken="csrf" live />);
    const input = await screen.findByLabelText('Your question');
    fireEvent.change(input, { target: { value: 'How much did I spend this month?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText('Total €50.00 [aggregate_spending].')).toBeInTheDocument();
    expect(client.ask).toHaveBeenCalledWith('How much did I spend this month?', 'csrf');
    const sources = screen.getByRole('group', { name: /Sources — how this answer was computed/ });
    expect(sources).toBeInTheDocument();
    expect(within(sources).getAllByText(/aggregate_spending/).length).toBeGreaterThanOrEqual(1);
    // read-only ask: no mutation call happened
    expect(client.applyAskProposal).not.toHaveBeenCalled();
  });

  it('renders a proposal card with an explicit per-item Apply button', async () => {
    const client = baseClient({ ask: vi.fn().mockResolvedValue(proposalAnswer) });
    render(<AskPage client={client} csrfToken="csrf" live />);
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
    }, 'csrf', expect.any(String));
    expect(await screen.findByText(/Budget updated/)).toBeInTheDocument();
  });

  it('reports the requires_local_model state honestly with the server message', async () => {
    const client = baseClient({ ask: vi.fn().mockResolvedValue(needsModel) });
    render(<AskPage client={client} csrfToken="csrf" live />);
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
    render(<AskPage client={client} csrfToken="csrf" live />);
    const input = screen.getByLabelText('Your question') as HTMLInputElement;
    expect(input.value).toBe('How much did I spend?');
    // the handoff param is consumed — a reload does not re-ask
    expect(window.location.search).toBe('');  });

  it('fills the input from the legacy starter recipes without asking', async () => {
    const client = baseClient();
    render(<AskPage client={client} csrfToken="csrf" live />);
    fireEvent.click(await screen.findByRole('button', {
      name: 'Show my spending trend chart',
    }));
    const input = screen.getByLabelText('Your question') as HTMLInputElement;
    expect(input.value).toBe('Show my spending trend chart');
    expect(client.ask).not.toHaveBeenCalled();
  });
});
