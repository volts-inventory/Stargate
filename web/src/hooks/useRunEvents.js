import { useEffect, useReducer, useRef } from 'react'

import { runEventsUrl } from '../api.js'

// Live view of one run, assembled from its SSE stream.
//
// The server replays a run's whole history to every new subscriber before
// switching to live events, so this hook can start from an empty state and
// still end up correct — even if the page is opened long after the run began,
// or reopened after a refresh. That is why there is no "fetch the snapshot
// first, then subscribe" step: it would double-count every row.

const MAX_ROWS = 500
const MAX_LOG = 300

const EMPTY = {
  connected: false,
  status: 'starting',
  total: 0,
  done: 0,
  ok: 0,
  failed: 0,
  dryRun: 0,
  rows: [],
  log: [],
  error: '',
  meta: null,
}

function reducer(state, event) {
  switch (event.type) {
    case 'reset':
      return { ...EMPTY }
    case 'connected':
      return { ...state, connected: true }
    case 'disconnected':
      return { ...state, connected: false }
    case 'start':
      // `watch` reruns the pipeline per scan; a fresh start resets the counters
      // for that scan rather than accumulating across scans.
      return {
        ...state,
        status: 'running',
        total: event.data.total || 0,
        done: 0,
        meta: event.data,
      }
    case 'row': {
      const status = event.data.status || ''
      const rows = [event.data, ...state.rows].slice(0, MAX_ROWS)
      return {
        ...state,
        rows,
        done: event.data.done ?? state.done + 1,
        total: Math.max(state.total, event.data.total || 0),
        ok: state.ok + (status.startsWith('error') || status === 'dry-run' ? 0 : 1),
        failed: state.failed + (status.startsWith('error') ? 1 : 0),
        dryRun: state.dryRun + (status === 'dry-run' ? 1 : 0),
      }
    }
    case 'end':
      return { ...state, done: state.total || state.done }
    case 'log':
      return { ...state, log: [...state.log, event.data.line].slice(-MAX_LOG) }
    case 'status':
      return {
        ...state,
        status: event.data.status || state.status,
        error: event.data.error || state.error,
      }
    default:
      return state
  }
}

export default function useRunEvents(runId) {
  const [state, dispatch] = useReducer(reducer, EMPTY)
  const doneRef = useRef(false)

  useEffect(() => {
    if (!runId) return undefined
    dispatch({ type: 'reset' })
    doneRef.current = false

    const source = new EventSource(runEventsUrl(runId))
    const on = (name) => (message) => {
      let data = {}
      try {
        data = JSON.parse(message.data)
      } catch {
        return
      }
      dispatch({ type: name, data })
      if (name === 'status' && ['done', 'failed', 'cancelled'].includes(data.status)) {
        // The server closes the stream after a terminal status. Closing from
        // this side too stops EventSource from auto-reconnecting to a run that
        // will never emit again.
        doneRef.current = true
        source.close()
        dispatch({ type: 'disconnected' })
      }
    }

    source.onopen = () => dispatch({ type: 'connected' })
    source.onerror = () => {
      if (doneRef.current) return
      dispatch({ type: 'disconnected' })
    }
    ;['start', 'row', 'end', 'log', 'status'].forEach((name) =>
      source.addEventListener(name, on(name)),
    )

    return () => source.close()
  }, [runId])

  return state
}
