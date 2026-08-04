import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, fileUrl } from '../api.js'
import { ErrorBox, Spinner, StatusPill, TagList } from '../components/ui.jsx'

export default function DocumentDetail() {
  const { token } = useParams()
  const queryClient = useQueryClient()
  const [newTag, setNewTag] = useState('')

  const config = useQuery({ queryKey: ['config'], queryFn: api.config })
  const { data: doc, isLoading, error } = useQuery({
    queryKey: ['document', token],
    queryFn: () => api.document(token),
  })

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['document', token] })
    queryClient.invalidateQueries({ queryKey: ['documents'] })
    queryClient.invalidateQueries({ queryKey: ['stats'] })
  }
  const addTag = useMutation({
    mutationFn: (tag) => api.addTag(token, tag),
    onSuccess: () => {
      setNewTag('')
      invalidate()
    },
  })
  const removeTag = useMutation({
    mutationFn: (tag) => api.removeTag(token, tag),
    onSuccess: invalidate,
  })

  if (isLoading) return <Spinner />
  if (error) return <ErrorBox error={error} />
  if (!doc) return null

  const readOnly = config.data?.read_only
  const tagError = addTag.error || removeTag.error

  return (
    <>
      <div className="page-head">
        <div>
          <h2>{doc.renamed || doc.source}</h2>
          <p className="mono">{doc.source}</p>
        </div>
        <div className="actions">
          <Link to="/documents">
            <button type="button">← All documents</button>
          </Link>
          {doc.exists ? (
            <a href={fileUrl(doc.renamed)} target="_blank" rel="noreferrer">
              <button type="button" className="primary">
                Open PDF
              </button>
            </a>
          ) : null}
        </div>
      </div>

      <div className="grid cols-2">
        <div>
          <div className="card">
            <h3>Record</h3>
            <dl className="kv">
              <dt>Source</dt>
              <dd className="mono">{doc.source}</dd>
              <dt>Renamed</dt>
              <dd className="mono">{doc.renamed || '—'}</dd>
              <dt>sha1</dt>
              <dd className="mono small">{doc.sha1}</dd>
              <dt>Category</dt>
              <dd>{doc.category || '—'}</dd>
              <dt>Model</dt>
              <dd className="mono">{doc.model || '—'}</dd>
              <dt>Status</dt>
              <dd>
                <StatusPill status={doc.status} />
              </dd>
              <dt>On disk</dt>
              <dd>
                {doc.exists ? (
                  'yes'
                ) : (
                  <span className="pill failed">missing from output dir</span>
                )}
              </dd>
            </dl>
          </div>

          <div className="card">
            <h3>Tags</h3>
            {tagError ? <ErrorBox error={tagError} /> : null}
            <div style={{ marginBottom: '0.6rem' }}>
              <TagList
                tags={doc.tags}
                onRemove={readOnly ? null : (tag) => removeTag.mutate(tag)}
              />
            </div>
            {readOnly ? (
              <p className="muted small">The server is read-only; tags cannot be changed.</p>
            ) : (
              <form
                className="toolbar"
                style={{ margin: 0 }}
                onSubmit={(e) => {
                  e.preventDefault()
                  if (newTag.trim()) addTag.mutate(newTag.trim())
                }}
              >
                <div className="field grow">
                  <input
                    value={newTag}
                    onChange={(e) => setNewTag(e.target.value)}
                    placeholder="add a tag…"
                    aria-label="New tag"
                  />
                </div>
                <button type="submit" className="primary" disabled={addTag.isPending}>
                  Add
                </button>
              </form>
            )}
          </div>

          {doc.sidecar ? (
            <div className="card">
              <h3>Sidecar</h3>
              <dl className="kv">
                {Object.entries(doc.sidecar).map(([key, value]) => (
                  <div key={key} style={{ display: 'contents' }}>
                    <dt>{key}</dt>
                    <dd className={typeof value === 'string' ? '' : 'mono'}>{String(value)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ) : null}
        </div>

        <div className="card">
          <h3>Preview</h3>
          {doc.exists ? (
            <object
              className="preview"
              data={fileUrl(doc.renamed)}
              type="application/pdf"
              aria-label={`Preview of ${doc.renamed}`}
            >
              <p className="muted small">
                Your browser will not display the PDF inline.{' '}
                <a href={fileUrl(doc.renamed)}>Download it instead.</a>
              </p>
            </object>
          ) : (
            <p className="muted small">
              The renamed copy is not in the output directory. Run a verify to see
              whether the archive has drifted.
            </p>
          )}
        </div>
      </div>
    </>
  )
}
