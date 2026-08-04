import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api.js'
import {
  Empty,
  ErrorBox,
  Spinner,
  StatusPill,
  formatDuration,
  formatTime,
} from '../components/ui.jsx'

export default function Runs() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['runs'],
    queryFn: api.runs,
    refetchInterval: 5_000,
  })

  if (isLoading) return <Spinner />

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Runs</h2>
          <p>Imports started from this server. History resets when the server restarts.</p>
        </div>
        <Link to="/import">
          <button type="button" className="primary">
            New import
          </button>
        </Link>
      </div>

      <ErrorBox error={error} />

      {!data?.items?.length ? (
        <Empty title="No runs yet">
          <Link to="/import">Start an import</Link> and it will appear here.
        </Empty>
      ) : (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Folder</th>
                  <th className="shrink">Progress</th>
                  <th className="shrink">Results</th>
                  <th className="shrink">Status</th>
                  <th className="shrink">Started</th>
                  <th className="shrink">Duration</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((run) => (
                  <tr key={run.id}>
                    <td className="shrink">
                      <Link to={`/runs/${run.id}`}>{run.id}</Link>
                      {run.command !== 'import' ? (
                        <span className="badge" style={{ marginLeft: '0.4rem' }}>
                          {run.command}
                        </span>
                      ) : null}
                    </td>
                    <td className="mono small">{run.input_dir}</td>
                    <td className="shrink">{run.total ? `${run.done}/${run.total}` : '—'}</td>
                    <td className="shrink small">
                      {run.ok ? <span className="pill ok">{run.ok} ok</span> : null}{' '}
                      {run.failed ? <span className="pill failed">{run.failed} failed</span> : null}
                      {!run.ok && !run.failed ? <span className="muted">—</span> : null}
                    </td>
                    <td className="shrink">
                      <StatusPill status={run.status} />
                    </td>
                    <td className="shrink small muted">{formatTime(run.created_at)}</td>
                    <td className="shrink small muted">
                      {formatDuration(run.created_at, run.finished_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  )
}
