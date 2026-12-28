import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient } from '../api/client';
import { CreateAccountPage } from './CreateAccountPage';

afterEach(cleanup);

function open(register: ReturnType<typeof vi.fn>, onLogin = vi.fn().mockResolvedValue(undefined)) {
  render(<CreateAccountPage client={{ register } as unknown as ApiClient} onLogin={onLogin} onSignIn={vi.fn()} />);
  for (const [label, value] of [['Your name', 'Ana'], ['Username', 'ana'],
    ['Email address', 'ana@example.test'], ['Password', 'test1234'], ['Confirm password', 'test1234']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
  return { onLogin, button: screen.getByRole('button', { name: 'Create account' }) };
}

describe('CreateAccountPage', () => {
  it('creates the account and signs in', async () => {
    const register = vi.fn().mockResolvedValue({ created: true });
    const { button, onLogin } = open(register);
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'other' } });
    expect(button).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent("Passwords don't match.");
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'test1234' } });
    fireEvent.click(button);
    await waitFor(() => expect(onLogin).toHaveBeenCalledWith('ana', 'test1234'));
    expect(register).toHaveBeenCalledWith({
      username: 'ana', email: 'ana@example.test', password: 'test1234', display_name: 'Ana',
    }, expect.any(String));
  });

  it('retries with the same key when the answer was lost', async () => {
    const register = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue({ created: true });
    const { button, onLogin } = open(register);
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch');
    expect(onLogin).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(onLogin).toHaveBeenCalled());
    expect(register.mock.calls[1][1]).toBe(register.mock.calls[0][1]);
  });

  it('points to the sign-in page when only the sign-in failed', async () => {
    const { button } = open(vi.fn().mockResolvedValue({ created: true }),
      vi.fn().mockRejectedValue(new Error('no')));
    fireEvent.click(button);
    expect(await screen.findByRole('status')).toHaveTextContent('Your account is ready. Sign in to continue.');
  });
});
