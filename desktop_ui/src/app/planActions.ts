import { useMemo, useState } from 'react';
import { createOperationKeys, withOperationKey } from '../api/client';

export function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

// The select must keep a stored value that is no longer in the list.
export function withCurrent(options: string[], current: string): string[] {
  return current && !options.includes(current) ? [current, ...options] : options;
}

/** Runs one Plan write at a time, then reloads the list. The result is 'stale'
 * after a 409 or 404: the item on screen was out of date, so its form must
 * close. After any other failure the form stays open for a retry.
 * If the server asks for a confirmation, `question` is set until its `answer`
 * is called. After a yes, the same request runs again with confirmed = true. */
export function usePlanActions(prefix: string, reload: () => Promise<void>) {
  const operationKeys = useMemo(() => createOperationKeys(prefix), [prefix]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [question, setQuestion] = useState<{ text: string; answer: (yes: boolean) => void } | null>(null);

  async function run(
    scope: string,
    request: (key: string, confirmed: boolean) => Promise<{ message: string | null }>,
  ): Promise<'saved' | 'stale' | 'failed'> {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const send = (confirmed: boolean) => withOperationKey(operationKeys, scope,
        () => request(operationKeys.key(scope), confirmed));
      const result = await send(false).catch(async (reason) => {
        if ((reason as { code?: string }).code !== 'CONFIRMATION_REQUIRED') throw reason;
        const yes = await new Promise<boolean>((resolve) => {
          setQuestion({ text: (reason as Error).message, answer: resolve });
        });
        setQuestion(null);
        return yes ? send(true) : null;
      });
      if (!result) return 'failed';
      setMessage(result.message);
      return 'saved';
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save the change.');
      const status = (reason as { status?: number }).status;
      return status === 409 || status === 404 ? 'stale' : 'failed';
    } finally {
      await reload();
      setBusy(false);
    }
  }

  return { busy, error, message, question, run };
}

/** The sentence in the notes of a bill whose amount is the average per month of
 * another payment. By it, Plan, Home and the emails know that there is nothing
 * to log for the bill (NJO-178, the same as domain/periods.AVERAGE_NOTE). */
export const AVERAGE_NOTE = /Average of \d+\.\d\d [A-Z]{3} (?:each week|every 3 months|each year)\./;
