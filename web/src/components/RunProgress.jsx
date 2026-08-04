import { useEffect, useRef } from 'react'

import { CountBar, StatusPill } from './ui.jsx'

const TERMINAL = ['done', 'failed', 'cancelled']

/** Live progress, counters, and log for one run. */
export default function RunProgress({ run, onCancel, cancelling, readOnly }) {
  const finished = TERMINAL.includes(run.status)
  const tone = run.status === 'failed' ? 'failed' : finished ? 'done' : ''

  return (
    <>
      <div className="page-head" style={{ marginBottom: '0.75rem' }}>
        <div className="actions">
          <StatusPill status={run.status} />
          {!finished && !run.connected ? (
            <span className="muted small">
              <span className="spinner" /> reconnecting…
            </span>
          ) : null}
        </div>
        {!finished && !readOnly ? (
          <button
            type="button"
            className="danger"
            onClick={onCancel}
            disabled={cancelling}
          >
            {cancelling ? 'Cancelling…' : 'Cancel run'}
          </button>
        ) : null}
      </div>

      {run.error ? <div className="alert error">{run.error}</div> : null}

      <CountBar done={run.done} total={run.total} tone={tone} />
      <p className="small muted" style={{ marginTop: '0.4rem' }}>
        {run.total
          ? `${run.done} of ${run.total} files`
          : finished
            ? 'nothing to do — every file was already imported'
            : 'scanning folder…'}
        {run.ok ? ` · ${run.ok} ok` : ''}
        {run.failed ? ` · ${run.failed} failed` : ''}
        {run.dryRun ? ` · ${run.dryRun} dry-run` : ''}
      </p>

      {run.rows.length ? (
        <div className="table-wrap" style={{ marginTop: '1rem' }}>
          <table>
            <thead>
              <tr>
                <th>Source</th>
                <th>Renamed</th>
                <th className="shrink">Status</th>
              </tr>
            </thead>
            <tbody>
              {run.rows.map((row, i) => (
                <tr key={`${row.sha1 || row.source}-${i}`}>
                  <td className="mono">{row.source}</td>
                  <td>{row.renamed || <span className="muted">—</span>}</td>
                  <td className="shrink">
                    <StatusPill status={row.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {run.log.length ? <LogPane lines={run.log} follow={!finished} /> : null}
    </>
  )
}

function LogPane({ lines, follow }) {
  const ref = useRef(null)
  useEffect(() => {
    // Only auto-scroll while the run is live; yanking the view to the bottom
    // of a finished log fights anyone reading back through it.
    if (follow && ref.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [lines, follow])

  return (
    <>
      <h3 style={{ margin: '1.25rem 0 0.5rem', fontSize: '0.95rem' }}>Log</h3>
      <div className="log" ref={ref}>
        {lines.join('\n')}
      </div>
    </>
  )
}
