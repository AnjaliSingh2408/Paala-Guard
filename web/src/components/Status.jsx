// Shared loading and error states (large, for the screen recording).
export function Loading({ text = "Loading…", light = false }) {
  return (
    <div className={`loading${light ? " light" : ""}`} role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" /> {text}
    </div>
  );
}

export function ErrorBox({ title = "Something went wrong", error, onRetry }) {
  if (!error) return null;
  return (
    <div className="error-box" role="alert">
      <b>{title}.</b> {String(error)}
      {onRetry && <button className="ghost-btn" onClick={onRetry}>Try again</button>}
    </div>
  );
}
