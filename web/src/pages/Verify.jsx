import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api.js'
import { ErrorBox, Spinner, Stat } from '../components/ui.jsx'

const SECTIONS = [
  ['source_missing', 'Missing sources', 'The original PDF is no longer in the input folder.'],
  ['output_missing', 'Missing outputs', 'The renamed copy is gone from the output directory.'],
  ['sha_mismatch', 'SHA drift', 'The source file changed since it was imported.'],
  ['cas_mismatch', 'CAS payload drift', 'A content-addressed file no longer hashes to its name.'],
  ['read_error', 'Read errors', 'A file existed but could not be read or hashed.'],
]

export default function Verify() {
  const config = useQuery({ queryKey: ['config'], queryFn: api.config })
  const [inputDir, setInputDir] = useState('')
  const [submitted, setSubmitted] = useState('')

  useEffect(() => {
    const suggestion = config.data?.defaults?.input_dir
    if (suggestion) setInputDir((current) => current || suggestion)
  }, [config.data])

  const { data, isFetching, error } = useQuery({
    queryKey: ['verify', submitted],
    queryFn: () => api.verify({ input_dir: submitted }),
    enabled: Boolean(submitted),
  })

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Verify</h2>
          <p>
            Re-hashes every renamed file against the manifest to prove the archive is
            still intact. Reads only — nothing is repaired or deleted.
          </p>
        </div>
      </div>

      <form
        className="toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          setSubmitted(inputDir)
        }}
      >
        <div className="field grow">
          <label htmlFor="input_dir">Folder the import read from</label>
          <input
            id="input_dir"
            value={inputDir}
            onChange={(e) => setInputDir(e.target.value)}
            placeholder="/home/you/foia-dump"
          />
        </div>
        <button type="submit" className="primary" disabled={!inputDir || isFetching}>
          {isFetching ? 'Verifying…' : 'Verify'}
        </button>
      </form>

      <p className="muted small" style={{ marginTop: '-0.5rem' }}>
        Verify needs the original folder because it re-hashes the sources, not just the
        copies.
      </p>

      <ErrorBox error={error} />
      {isFetching ? <Spinner label="Re-hashing the archive…" /> : null}

      {data && !isFetching ? (
        <>
          {data.clean ? (
            <div className="alert ok">
              Archive is intact: {data.ok} of {data.total} rows verified with no drift.
            </div>
          ) : (
            <div className="alert error">
              {data.drift} problem{data.drift === 1 ? '' : 's'} found across {data.total} rows.
            </div>
          )}

          <div className="grid cols-4">
            <Stat label="Rows checked" value={data.total} />
            <Stat label="Verified ok" value={data.ok} tone="ok" />
            <Stat label="Drift" value={data.drift} tone={data.drift ? 'err' : ''} />
          </div>

          {SECTIONS.map(([key, title, blurb]) => {
            const items = data[key] || []
            if (!items.length) return null
            return (
              <div className="card" key={key} style={{ marginTop: '1rem' }}>
                <h3>
                  {title} <span className="badge">{items.length}</span>
                </h3>
                <p className="muted small" style={{ marginTop: '-0.4rem' }}>
                  {blurb}
                </p>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Source</th>
                        <th>Renamed</th>
                        <th>Recorded sha1</th>
                        {key.includes('mismatch') ? <th>Live sha1</th> : null}
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((entry, i) => (
                        <tr key={`${entry.sha1}-${i}`}>
                          <td className="mono small">{entry.source}</td>
                          <td className="small">{entry.renamed || '—'}</td>
                          <td className="mono small">{entry.sha1?.slice(0, 12)}</td>
                          {key.includes('mismatch') ? (
                            <td className="mono small">{entry.live_sha1?.slice(0, 12)}</td>
                          ) : null}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )
          })}
        </>
      ) : null}
    </>
  )
}
