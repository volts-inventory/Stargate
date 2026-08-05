import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api.js'
import { ErrorBox, StatusPill } from '../components/ui.jsx'
import RunProgress from '../components/RunProgress.jsx'
import useRunEvents from '../hooks/useRunEvents.js'

const DEFAULTS = {
  output_dir: '',
  provider: '',
  model: '',
  naming_style: 'default',
  template: '',
  include: '*.pdf',
  exclude: '',
  workers: '',
  max_pages: '',
  limit: '',
  max_file_size: '',
  categorize: false,
  dry_run: false,
  sidecars: false,
  cas: false,
  resume: true,
  retry_failed: false,
}

export default function Import() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const config = useQuery({ queryKey: ['config'], queryFn: api.config })
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs, refetchInterval: 5_000 })

  const [inputDir, setInputDir] = useState('')
  const [options, setOptions] = useState(DEFAULTS)
  const [startedId, setStartedId] = useState(null)
  const [showAdvanced, setShowAdvanced] = useState(false)

  // Seed the form from the server's own defaults once they arrive, so the UI
  // opens on exactly the settings the CLI would have used.
  useEffect(() => {
    const defaults = config.data?.defaults
    if (!defaults) return
    setInputDir((current) => current || defaults.input_dir || config.data.paths.cwd || '')
    setOptions((current) => ({
      ...current,
      output_dir: current.output_dir || defaults.output_dir || '',
      provider: current.provider || defaults.provider || '',
      model: current.model || defaults.model || '',
    }))
  }, [config.data])

  const start = useMutation({
    mutationFn: () => api.startRun({ input_dir: inputDir, options: cleanOptions(options) }),
    onSuccess: (run) => {
      setStartedId(run.id)
      queryClient.invalidateQueries({ queryKey: ['runs'] })
    },
  })

  const active = (runs.data?.items || []).find(
    (r) => !['done', 'failed', 'cancelled'].includes(r.status),
  )
  const readOnly = config.data?.read_only
  // Narrower than read-only: this box has no model to run, but the rest of
  // the app -- tagging included -- is untouched.
  const noImports = config.data?.imports_enabled === false

  if (startedId) {
    return <StartedRun runId={startedId} onDismiss={() => setStartedId(null)} readOnly={readOnly} />
  }

  const set = (key) => (e) => {
    const value = e.target.type === 'checkbox' ? e.target.checked : e.target.value
    setOptions((prev) => ({ ...prev, [key]: value }))
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Import</h2>
          <p>
            Reads PDFs from a folder and writes <em>renamed copies</em> to the output
            directory. Your originals are never moved or modified.
          </p>
        </div>
      </div>

      {readOnly ? (
        <div className="alert warn">
          This server was started with <code>--read-only</code>, so it will not start runs.
        </div>
      ) : null}

      {!readOnly && noImports ? (
        <div className="alert warn">
          Imports are off on this server (<code>--no-imports</code>): it has no model to
          run them with. Import on a machine that does, then bring the archive over from
          the <a href="/backup">Backup</a> page. Everything else here — search, reading,
          tagging — works normally.
        </div>
      ) : null}

      {active ? (
        <div className="alert warn">
          <StatusPill status={active.status} /> Run <Link to={`/runs/${active.id}`}>{active.id}</Link>{' '}
          is still going. Only one import runs at a time, so the manifest never gets
          interleaved writes.
        </div>
      ) : null}

      <ErrorBox error={start.error} />

      <form
        onSubmit={(e) => {
          e.preventDefault()
          start.mutate()
        }}
      >
        <div className="card">
          <h3>Source folder</h3>
          <FolderPicker value={inputDir} onChange={setInputDir} />
        </div>

        <div className="card">
          <h3>Output</h3>
          <div className="field-row">
            <div className="field">
              <label htmlFor="output_dir">Output directory</label>
              <input id="output_dir" value={options.output_dir} onChange={set('output_dir')} />
            </div>
            <div className="field">
              <label htmlFor="naming_style">Naming style</label>
              <select id="naming_style" value={options.naming_style} onChange={set('naming_style')}>
                {(config.data?.choices?.naming_styles || ['default']).map((style) => (
                  <option key={style} value={style}>
                    {style}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="template">Filename template</label>
              <input
                id="template"
                value={options.template}
                onChange={set('template')}
                placeholder="{title}"
              />
            </div>
          </div>
          <label className="checkbox">
            <input type="checkbox" checked={options.categorize} onChange={set('categorize')} />
            Sort into subfolders by detected document type
          </label>
          <label className="checkbox">
            <input type="checkbox" checked={options.dry_run} onChange={set('dry_run')} />
            Dry run — show the proposed names, copy nothing
          </label>
        </div>

        <div className="card">
          <h3>Model</h3>
          <div className="field-row">
            <div className="field">
              <label htmlFor="provider">Provider</label>
              <select
                id="provider"
                value={options.provider}
                onChange={(e) => {
                  const provider = e.target.value
                  setOptions((prev) => ({
                    ...prev,
                    provider,
                    model: config.data?.choices?.provider_models?.[provider] || prev.model,
                  }))
                }}
              >
                {(config.data?.choices?.providers || []).map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="model">Model</label>
              <input id="model" value={options.model} onChange={set('model')} />
            </div>
            <div className="field">
              <label htmlFor="workers">Workers (blank = auto)</label>
              <input
                id="workers"
                type="number"
                min="0"
                value={options.workers}
                onChange={set('workers')}
              />
            </div>
          </div>
        </div>

        <div className="card">
          <h3>
            <button type="button" className="link" onClick={() => setShowAdvanced((v) => !v)}>
              {showAdvanced ? 'Hide' : 'Show'} advanced options
            </button>
          </h3>
          {showAdvanced ? (
            <>
              <div className="field-row">
                <div className="field">
                  <label htmlFor="include">Include glob</label>
                  <input id="include" value={options.include} onChange={set('include')} />
                </div>
                <div className="field">
                  <label htmlFor="exclude">Exclude glob</label>
                  <input
                    id="exclude"
                    value={options.exclude}
                    onChange={set('exclude')}
                    placeholder="draft-*.pdf"
                  />
                </div>
                <div className="field">
                  <label htmlFor="max_pages">Pages sent to the model</label>
                  <input
                    id="max_pages"
                    type="number"
                    min="1"
                    value={options.max_pages}
                    onChange={set('max_pages')}
                    placeholder="6"
                  />
                </div>
              </div>
              <div className="field-row">
                <div className="field">
                  <label htmlFor="limit">Cap this run at N files</label>
                  <input
                    id="limit"
                    type="number"
                    min="0"
                    value={options.limit}
                    onChange={set('limit')}
                    placeholder="0 = no cap"
                  />
                </div>
                <div className="field">
                  <label htmlFor="max_file_size">Skip PDFs larger than (bytes)</label>
                  <input
                    id="max_file_size"
                    type="number"
                    min="0"
                    value={options.max_file_size}
                    onChange={set('max_file_size')}
                    placeholder="0 = no cap"
                  />
                </div>
              </div>
              <label className="checkbox">
                <input type="checkbox" checked={options.sidecars} onChange={set('sidecars')} />
                Write a JSON metadata sidecar next to each renamed PDF
              </label>
              <label className="checkbox">
                <input type="checkbox" checked={options.cas} onChange={set('cas')} />
                Content-addressed storage ({'{sha}'}.pdf plus a by-title symlink)
              </label>
              <label className="checkbox">
                <input type="checkbox" checked={options.resume} onChange={set('resume')} />
                Resume — skip files already recorded as ok
              </label>
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={options.retry_failed}
                  onChange={set('retry_failed')}
                />
                Retry only the rows in failures.csv
              </label>
            </>
          ) : null}
        </div>

        <div className="actions">
          <button
            type="submit"
            className="primary"
            disabled={!inputDir || start.isPending || Boolean(active) || readOnly || noImports}
          >
            {start.isPending ? 'Starting…' : 'Start import'}
          </button>
          <button type="button" onClick={() => navigate('/runs')}>
            View runs
          </button>
        </div>
      </form>
    </>
  )
}

/** Drop blanks so the server keeps the CLI default for anything untouched. */
function cleanOptions(options) {
  const out = {}
  Object.entries(options).forEach(([key, value]) => {
    if (typeof value === 'boolean') {
      out[key] = value
    } else if (String(value).trim() !== '') {
      out[key] = /^\d+$/.test(String(value).trim()) ? Number(value) : value
    }
  })
  return out
}

function StartedRun({ runId, onDismiss, readOnly }) {
  const queryClient = useQueryClient()
  const live = useRunEvents(runId)
  const cancel = useMutation({
    mutationFn: () => api.cancelRun(runId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['runs'] }),
  })

  const finished = ['done', 'failed', 'cancelled'].includes(live.status)
  useEffect(() => {
    if (finished) {
      // The archive changed underneath every other view.
      queryClient.invalidateQueries({ queryKey: ['stats'] })
      queryClient.invalidateQueries({ queryKey: ['documents'] })
      queryClient.invalidateQueries({ queryKey: ['runs'] })
    }
  }, [finished, queryClient])

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Importing</h2>
          <p className="mono">{runId}</p>
        </div>
        <div className="actions">
          <Link to={`/runs/${runId}`}>
            <button type="button">Run details</button>
          </Link>
          {finished ? (
            <button type="button" className="primary" onClick={onDismiss}>
              Start another
            </button>
          ) : null}
        </div>
      </div>

      <ErrorBox error={cancel.error} />

      <div className="card">
        <RunProgress
          run={live}
          onCancel={() => cancel.mutate()}
          cancelling={cancel.isPending}
          readOnly={readOnly}
        />
      </div>
    </>
  )
}

function FolderPicker({ value, onChange }) {
  const [browsing, setBrowsing] = useState(false)
  const [path, setPath] = useState(value)

  useEffect(() => {
    if (browsing) setPath(value)
  }, [browsing, value])

  const { data, error, isFetching } = useQuery({
    queryKey: ['folders', path],
    queryFn: () => api.folders({ path }),
    enabled: browsing && Boolean(path),
  })

  return (
    <>
      <div className="toolbar" style={{ marginBottom: browsing ? '0.75rem' : 0 }}>
        <div className="field grow">
          <label htmlFor="input_dir">Folder of PDFs to import</label>
          <input
            id="input_dir"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="/home/you/foia-dump"
          />
        </div>
        <button type="button" onClick={() => setBrowsing((v) => !v)}>
          {browsing ? 'Close browser' : 'Browse…'}
        </button>
      </div>

      {browsing ? (
        <div className="card" style={{ background: 'var(--panel-alt)' }}>
          <ErrorBox error={error} />
          <p className="mono small" style={{ marginTop: 0 }}>
            {data?.path || path} {isFetching ? <span className="spinner" /> : null}
          </p>
          <p className="small muted">
            {data ? `${data.pdf_count} PDF${data.pdf_count === 1 ? '' : 's'} here` : ''}
          </p>
          <div className="actions">
            {data?.parent ? (
              <button type="button" onClick={() => setPath(data.parent)}>
                ↑ Parent
              </button>
            ) : null}
            {(data?.dirs || []).map((dir) => (
              <button
                key={dir}
                type="button"
                onClick={() => setPath(`${data.path.replace(/\/$/, '')}/${dir}`)}
              >
                📁 {dir}
              </button>
            ))}
          </div>
          <div className="actions" style={{ marginTop: '0.9rem' }}>
            <button
              type="button"
              className="primary"
              onClick={() => {
                onChange(data?.path || path)
                setBrowsing(false)
              }}
            >
              Use this folder
            </button>
          </div>
        </div>
      ) : null}
    </>
  )
}
