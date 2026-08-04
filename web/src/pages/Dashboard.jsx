import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api.js'
import { Empty, ErrorBox, Spinner, Stat, StatusPill, formatTime } from '../components/ui.jsx'

export default function Dashboard() {
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats })
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 5_000 })
  const config = useQuery({ queryKey: ['config'], queryFn: api.config })

  if (stats.isLoading) return <Spinner />

  const report = stats.data || {}
  const byStatus = report.status || {}
  const total = report.total || 0

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Dashboard</h2>
          <p>{config.data?.paths?.cwd}</p>
        </div>
        <div className="actions">
          <Link to="/import">
            <button type="button" className="primary">
              New import
            </button>
          </Link>
        </div>
      </div>

      <ErrorBox error={stats.error} />

      {total === 0 ? (
        <Empty title="No documents yet">
          Point Stargate at a folder of PDFs to build the archive —{' '}
          <Link to="/import">start an import</Link>.
        </Empty>
      ) : (
        <>
          <div className="grid cols-4">
            <Stat label="Documents" value={total} />
            <Stat label="Renamed ok" value={byStatus.ok || 0} tone="ok" />
            <Stat
              label="Failed"
              value={byStatus.failed || 0}
              tone={byStatus.failed ? 'err' : ''}
            />
            <Stat label="Tagged" value={report.tags || 0} />
          </div>

          <div className="grid cols-2" style={{ marginTop: '1rem' }}>
            <Breakdown title="By category" counts={report.category} linkKey="category" />
            <Breakdown title="By model" counts={report.model} />
          </div>

          {Object.keys(report.errors || {}).length ? (
            <div className="card" style={{ marginTop: '1rem' }}>
              <h3>Top errors</h3>
              <CountTable counts={report.errors} />
            </div>
          ) : null}
        </>
      )}

      <div className="card" style={{ marginTop: '1rem' }}>
        <h3>Recent runs</h3>
        {runs.data?.items?.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Folder</th>
                  <th className="shrink">Progress</th>
                  <th className="shrink">Status</th>
                  <th className="shrink">Started</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.items.slice(0, 5).map((run) => (
                  <tr key={run.id}>
                    <td className="shrink">
                      <Link to={`/runs/${run.id}`}>{run.id}</Link>
                    </td>
                    <td className="mono small">{run.input_dir}</td>
                    <td className="shrink">
                      {run.total ? `${run.done}/${run.total}` : '—'}
                    </td>
                    <td className="shrink">
                      <StatusPill status={run.status} />
                    </td>
                    <td className="shrink small muted">{formatTime(run.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted small">No runs started from this server yet.</p>
        )}
      </div>
    </>
  )
}

function Breakdown({ title, counts, linkKey }) {
  const entries = Object.entries(counts || {}).sort((a, b) => b[1] - a[1])
  return (
    <div className="card">
      <h3>{title}</h3>
      {entries.length ? (
        <CountTable counts={counts} linkKey={linkKey} />
      ) : (
        <p className="muted small">Nothing recorded.</p>
      )}
    </div>
  )
}

function CountTable({ counts, linkKey }) {
  const entries = Object.entries(counts || {}).sort((a, b) => b[1] - a[1])
  const max = Math.max(1, ...entries.map(([, n]) => n))
  return (
    <table>
      <tbody>
        {entries.map(([key, count]) => (
          <tr key={key}>
            <td>
              {linkKey && key !== '(none)' ? (
                <Link to={`/documents?${linkKey}=${encodeURIComponent(key)}`}>{key}</Link>
              ) : (
                key
              )}
            </td>
            <td style={{ width: '55%' }}>
              <div className="bar">
                <span style={{ width: `${(count / max) * 100}%` }} />
              </div>
            </td>
            <td className="shrink mono">{count}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
