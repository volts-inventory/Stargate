import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api.js'
import { DocLink, Empty, ErrorBox, Spinner, TagList } from '../components/ui.jsx'

export default function Search() {
  const [params, setParams] = useSearchParams()
  const term = params.get('q') || ''
  const [draft, setDraft] = useState(term)

  const { data, isLoading, error, isFetching } = useQuery({
    queryKey: ['search', term],
    queryFn: () => api.search({ q: term, limit: 50 }),
    enabled: Boolean(term),
  })

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Search</h2>
          <p>Full-text over every page Stargate transcribed — never touches the model.</p>
        </div>
      </div>

      <form
        className="toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          setParams(draft ? { q: draft } : {}, { replace: true })
        }}
      >
        <div className="field grow">
          <label htmlFor="q">Search the archive</label>
          <input
            id="q"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder='remote viewing — or FTS5 syntax like: iran AND contra'
            autoFocus
          />
        </div>
        <button type="submit" className="primary">
          Search
        </button>
      </form>

      <p className="muted small" style={{ marginTop: '-0.5rem' }}>
        Multi-word input matches as a phrase. Use explicit FTS5 operators
        (<code>AND</code>, <code>OR</code>, <code>NOT</code>) for boolean search.
      </p>

      <ErrorBox error={error} />
      {isLoading || isFetching ? <Spinner label="Searching…" /> : null}

      {term && data && !data.hits.length && !isFetching ? (
        <Empty title="No matches">
          Nothing in the index matches <code>{term}</code>.
        </Empty>
      ) : null}

      {data?.hits?.length ? (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Renamed</th>
                  <th className="shrink">Category</th>
                  <th>Tags</th>
                </tr>
              </thead>
              <tbody>
                {data.hits.map((hit) => (
                  <tr key={hit.sha1}>
                    <td>
                      <DocLink doc={hit}>{hit.title || hit.source}</DocLink>
                      <div className="muted small mono">{hit.source}</div>
                    </td>
                    <td className="small">{hit.renamed}</td>
                    <td className="shrink">{hit.category || <span className="muted">—</span>}</td>
                    <td>
                      <TagList tags={hit.tags} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {data?.hits?.length ? (
        <p className="muted small" style={{ marginTop: '0.75rem' }}>
          {data.total} match{data.total === 1 ? '' : 'es'}, ranked by relevance.
        </p>
      ) : null}
    </>
  )
}
