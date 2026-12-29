import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { EmptyState, ErrorState, LoadingState } from './States';

afterEach(cleanup);

describe('States', () => {
  it('exposes loading, empty and error states with accessible roles', () => {
    render(
      <>
        <LoadingState message="Loading overview…" />
        <EmptyState message="Nothing here yet." />
        <ErrorState message="Request failed" />
      </>,
    );
    expect(screen.getByRole('status', { name: 'Loading overview…' })).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByRole('status', { name: 'Nothing here yet.' })).toBeInTheDocument();
    expect(screen.getByRole('alert', { name: 'Request failed' })).toBeInTheDocument();
  });
});
