type StateProps = { message: string };

export function LoadingState({ message }: StateProps) {
  return <div className="state-card" role="status" aria-label={message} aria-busy="true">{message}</div>;
}

export function EmptyState({ message }: StateProps) {
  return <div className="state-card" role="status" aria-label={message}>{message}</div>;
}

export function ErrorState({ message }: StateProps) {
  return <div className="state-card" role="alert" aria-label={message}>{message}</div>;
}

/** Asks before a change that the server allows only after a confirmation. */
export function ConfirmState({ question }: { question: { text: string; answer: (yes: boolean) => void } }) {
  return (
    <div className="state-card" role="alertdialog" aria-label="Confirm the change">
      <p>{question.text} Do you want to continue?</p>
      <button type="button" onClick={() => question.answer(true)}>Continue anyway</button>
      {/* The focus also scrolls the question into view. */}
      <button type="button" autoFocus onClick={() => question.answer(false)}>Do not change it</button>
    </div>
  );
}
