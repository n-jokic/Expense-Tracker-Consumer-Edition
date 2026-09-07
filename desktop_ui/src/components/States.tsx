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
