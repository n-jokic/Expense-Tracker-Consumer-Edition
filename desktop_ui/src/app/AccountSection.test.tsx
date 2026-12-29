import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { AccountSection } from './AccountSection';

afterEach(cleanup);

function open(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  const client = {
    changePassword: vi.fn().mockResolvedValue({ message: 'Password changed successfully.' }),
    deleteAccount: vi.fn().mockResolvedValue({ authenticated: false }),
    ...overrides,
  };
  const onDeleted = vi.fn();
  render(<AccountSection client={client as unknown as ApiClient} csrfToken="csrf" onDeleted={onDeleted} />);
  return { client, onDeleted };
}

const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('AccountSection', () => {
  it('sends a password change only when both new passwords match', async () => {
    const { client } = open();
    fill('Current password', 'old-pass-1');
    fill('New password', 'new-pass-1');
    fill('Confirm new password', 'new-pass-2');
    const button = screen.getByRole('button', { name: 'Change password' });
    expect(screen.getByRole('alert')).toHaveTextContent("New passwords don't match.");
    expect(button).toBeDisabled();
    fill('Confirm new password', 'new-pass-1');
    fireEvent.click(button);
    await waitFor(() => expect(client.changePassword).toHaveBeenCalledWith(
      { current_password: 'old-pass-1', new_password: 'new-pass-1' }, 'csrf', expect.any(String)));
    expect(await screen.findByRole('status')).toHaveTextContent('Password changed successfully.');
    expect(screen.getByLabelText('Current password')).toHaveValue('');
  });

  it('deletes the account only with the password and DELETE', async () => {
    const { client, onDeleted } = open();
    const button = screen.getByRole('button', { name: 'Delete account permanently', hidden: true });
    fill('Your password', 'old-pass-1');
    fill('Type DELETE to confirm', 'delete');
    expect(button).toBeDisabled();
    fill('Type DELETE to confirm', 'DELETE');
    fill('Your password', '');
    expect(button).toBeDisabled();
    fill('Your password', 'old-pass-1');
    fireEvent.click(button);
    await waitFor(() => expect(onDeleted).toHaveBeenCalled());
    expect(client.deleteAccount).toHaveBeenCalledWith('old-pass-1', 'csrf');
  });
});
