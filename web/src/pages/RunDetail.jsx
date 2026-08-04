import { useEffect } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api.js'
import { ErrorBox, Spinner, formatDuration, formatTime } from '../components/ui.jsx'
import RunProgress from '../components/RunProgress.jsx'
import useRunEvents from '../hooks/useRunEvents.js'

const TERMINAL = ['done', 'failed', 'cancelled']

export default function RunDetail() {
  const { id } = useParams()
  const queryClient = useQueryClient()
  const config = useQuery({ queryKey: ['config'], queryFn: api.config })

  // The snapshot supplies the run's identity and settings; the SSE stream
  // supplies its progress. The stream replays from the beginning, so a run that
  // finished before this page opened still renders completely.
  const snapshot = useQuery({ queryKey: ['run', id], queryFn: () => api.run(id) })
  const live = useRunEvents(id)

  const cancel = useMutation({
    mutationFn: () => api.cancelRun(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['runs'] }),
  })

  const finished = TERMINAL.includes(live.status)
  useEffect(() => {
    if (finished) {
      queryClient.invalidateQueries({ queryKey: ['run', id] })
      queryClient.invalidateQueries({ queryKey: ['runs'] })
      queryClient.invalidateQueries({ queryKey: ['stats'] })
      queryClient.invalidateQueries({ queryKey: ['documents'] })
    }
  }, [finished, id, queryClient])

  if (snapshot.isLoading) return <Spinner />
  if (snapshot.error) return <ErrorBox error={snapshot.error} />

  const run = snapshot.data
  const options = Object.entries(run?.options || {}).filter(([, v]) => v !== '' && v !== null)

  return (
    <>
      <div className="page-head">
        <div>
          <h2>{run.id}</h2>
          <p className="mono">{run.input_dir}</p>
        </div>
        <Link to="/runs">
          <button type="button">← All runs</button>
        </Link>
      </div>

      <ErrorBox error={cancel.error} />

      <div className="card">
        <RunProgress
          run={live}
          onCancel={() => cancel.mutate()}
          cancelling={cancel.isPending}
          readOnly={config.data?.read_only}
        />
      </div>

      <div className="grid cols-2">
        <div className="card">
          <h3>Run</h3>
          <dl className="kv">
            <dt>Command</dt>
            <dd className="mono">{run.command}</dd>
            <dt>Started</dt>
            <dd>{formatTime(run.created_at)}</dd>
            <dt>Duration</dt>
            <dd>{formatDuration(run.created_at, run.finished_at)}</dd>
            <dt>Exit code</dt>
            <dd className="mono">{run.returncode ?? '—'}</dd>
          </dl>
          {run.events_dropped ? (
            <p className="muted small">
              This run was long enough that {run.events_dropped} early events were dropped
              from the replay buffer. The manifest still has every row.
            </p>
          ) : null}
        </div>

        <div className="card">
          <h3>Options</h3>
          {options.length ? (
            <dl className="kv">
              {options.map(([key, value]) => (
                <div key={key} style={{ display: 'contents' }}>
                  <dt>{key}</dt>
                  <dd className="mono">{String(value)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="muted small">Everything left at its default.</p>
          )}
        </div>
      </div>
    </>
  )
}
