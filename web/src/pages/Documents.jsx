import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, keepPreviousData } from '@tanstack/react-query'

import { api } from '../api.js'
import { DocLink, Empty, ErrorBox, Spinner, StatusPill, TagList } from '../components/ui.jsx'

const PAGE_SIZE = 50

export default function Documents() {
  // Filters live in the URL so a filtered view is linkable and survives a
  // reload — and so the dashboard can deep-link into a category.
  const [params, setParams] = useSearchParams()
  const [draft, setDraft] = useState(params.get('q') || '')

  const filters = {
    q: params.get('q') || '',
    category: params.get('category') || '',
    status: params.get('status') || '',
    tag: params.get('tag') || '',
    sort: params.get('sort') || 'source',
    order: params.get('order') || 'asc',
    offset: Number(params.get('offset') || 0),
  }

  useEffect(() => {
    setDraft(params.get('q') || '')
  }, [params])

  const update = (changes, { keepOffset = false } = {}) => {
    const next = new URLSearchParams(params)
    Object.entries(changes).forEach(([key, value]) => {
      if (value === '' || value === null || value === undefined) next.delete(key)
      else next.set(key, String(value))
    })
    if (!keepOffset) next.delete('offset')
    setParams(next, { replace: true })
  }

  const { data, isLoading, error, isFetching } = useQuery({
    queryKey: ['documents', filters],
    queryFn: () => api.documents({ ...filters, limit: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  })

  const toggleSort = (column) =>
    update(
      {
        sort: column,
        order: filters.sort === column && filters.order === 'asc' ? 'desc' : 'asc',
      },
      { keepOffset: true },
    )

  const facets = data?.facets || {}
  const total = data?.total || 0

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Documents</h2>
          <p>
            {total} {total === 1 ? 'document' : 'documents'} in the manifest
            {isFetching ? ' · refreshing…' : ''}
          </p>
        </div>
      </div>

      <ErrorBox error={error} />

      <form
        className="toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          update({ q: draft })
        }}
      >
        <div className="field grow">
          <label htmlFor="filter">Filter by name, category, or tag</label>
          <input
            id="filter"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="memo, 1983, scan-448.pdf…"
          />
        </div>
        <Select
          label="Category"
          value={filters.category}
          options={facets.categories}
          onChange={(v) => update({ category: v })}
        />
        <Select
          label="Status"
          value={filters.status}
          options={facets.statuses}
          onChange={(v) => update({ status: v })}
        />
        <Select
          label="Tag"
          value={filters.tag}
          options={facets.tags}
          onChange={(v) => update({ tag: v })}
        />
        <button type="submit" className="primary">
          Apply
        </button>
        <button type="button" onClick={() => setParams(new URLSearchParams(), { replace: true })}>
          Reset
        </button>
      </form>

      {isLoading ? <Spinner /> : null}

      {!isLoading && !data?.items?.length ? (
        <Empty title="Nothing matches">
          {total === 0 && !filters.q
            ? 'The manifest is empty — import a folder to get started.'
            : 'Try a broader filter.'}
        </Empty>
      ) : null}

      {data?.items?.length ? (
        <>
          <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <SortHeader
                      label="Source"
                      column="source"
                      filters={filters}
                      onSort={toggleSort}
                    />
                    <SortHeader
                      label="Renamed"
                      column="renamed"
                      filters={filters}
                      onSort={toggleSort}
                    />
                    <SortHeader
                      label="Category"
                      column="category"
                      filters={filters}
                      onSort={toggleSort}
                    />
                    <th>Tags</th>
                    <SortHeader
                      label="Status"
                      column="status"
                      filters={filters}
                      onSort={toggleSort}
                    />
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((doc) => (
                    <tr key={doc.sha1 || doc.source}>
                      <td className="mono small">{doc.source}</td>
                      <td>
                        <DocLink doc={doc}>{doc.renamed || doc.source}</DocLink>
                      </td>
                      <td className="shrink">{doc.category || <span className="muted">—</span>}</td>
                      <td>
                        <TagList tags={doc.tags} />
                      </td>
                      <td className="shrink">
                        <StatusPill status={doc.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="pager">
            <button
              type="button"
              disabled={filters.offset <= 0}
              onClick={() =>
                update({ offset: Math.max(0, filters.offset - PAGE_SIZE) }, { keepOffset: true })
              }
            >
              ← Previous
            </button>
            <span>
              {filters.offset + 1}–{Math.min(filters.offset + PAGE_SIZE, total)} of {total}
            </span>
            <button
              type="button"
              disabled={filters.offset + PAGE_SIZE >= total}
              onClick={() => update({ offset: filters.offset + PAGE_SIZE }, { keepOffset: true })}
            >
              Next →
            </button>
          </div>
        </>
      ) : null}
    </>
  )
}

function SortHeader({ label, column, filters, onSort }) {
  const active = filters.sort === column
  return (
    <th className="sortable" onClick={() => onSort(column)} aria-sort={active ? filters.order : 'none'}>
      {label}
      {active ? (filters.order === 'asc' ? ' ▲' : ' ▼') : ''}
    </th>
  )
}

function Select({ label, value, options, onChange }) {
  return (
    <div className="field">
      <label>{label}</label>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {(options || []).map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.value} ({opt.count})
          </option>
        ))}
      </select>
    </div>
  )
}
