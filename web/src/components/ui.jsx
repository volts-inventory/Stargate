// Small presentational pieces shared across pages.

import { Link } from 'react-router-dom'

export function Spinner({ label = 'Loading…' }) {
  return (
    <p className="muted small">
      <span className="spinner" /> {label}
    </p>
  )
}

export function ErrorBox({ error }) {
  if (!error) return null
  // A 404 from a fresh install means "no archive yet", not "something broke" —
  // saying so saves the operator a trip to the logs.
  const hint =
    error.status === 404 && /no documents|no search index/i.test(error.message)
      ? ' Run an import first.'
      : ''
  return (
    <div className="alert error">
      {error.message}
      {hint}
    </div>
  )
}

export function Empty({ title, children }) {
  return (
    <div className="card empty">
      <h3>{title}</h3>
      {children ? <div className="small">{children}</div> : null}
    </div>
  )
}

/** Colour-codes a manifest status or a run status onto one pill. */
export function StatusPill({ status }) {
  const value = status || ''
  let tone = 'neutral'
  if (value === 'ok' || value === 'done') tone = 'ok'
  else if (value.startsWith('error') || value === 'failed') tone = 'failed'
  else if (['running', 'starting'].includes(value)) tone = 'running'
  return <span className={`pill ${tone}`}>{value || '—'}</span>
}

export function Stat({ label, value, tone = '' }) {
  return (
    <div className={`card stat ${tone}`}>
      <div className="value">{value}</div>
      <div className="label">{label}</div>
    </div>
  )
}

export function DocLink({ doc, children }) {
  // sha1 is the archive's identity, so it is what the detail route resolves on;
  // the source filename is only a display label.
  const token = doc.sha1 || doc.source
  return <Link to={`/documents/${encodeURIComponent(token)}`}>{children}</Link>
}

export function TagList({ tags, onRemove }) {
  if (!tags?.length) return <span className="muted">—</span>
  return (
    <>
      {tags.map((tag) => (
        <span className="tag" key={tag}>
          {tag}
          {onRemove ? (
            <button
              type="button"
              onClick={() => onRemove(tag)}
              aria-label={`Remove tag ${tag}`}
              title={`Remove tag ${tag}`}
            >
              ×
            </button>
          ) : null}
        </span>
      ))}
    </>
  )
}

export function CountBar({ done, total, tone = '' }) {
  const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
  return (
    <div
      className={`bar ${tone}`}
      role="progressbar"
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <span style={{ width: `${pct}%` }} />
    </div>
  )
}

export function formatTime(seconds) {
  if (!seconds) return '—'
  return new Date(seconds * 1000).toLocaleString()
}

export function formatDuration(from, to) {
  if (!from) return '—'
  const end = to || Date.now() / 1000
  const total = Math.max(0, Math.round(end - from))
  const m = Math.floor(total / 60)
  const s = total % 60
  return m ? `${m}m ${s}s` : `${s}s`
}
