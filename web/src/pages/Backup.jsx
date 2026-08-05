import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api.js'
import { ErrorBox, Spinner, Stat } from '../components/ui.jsx'

/** Backup and restore: move a whole archive between machines.
 *
 * The two halves belong on one page because they are two ends of the same
 * operation, and because seeing them together is what makes the direction
 * obvious — you download here and upload there, not both in one place.
 *
 * The page tells you which end this server is. A server started with
 * --allow-restore is the receiving end; one without it can only produce
 * backups, which is the ordinary case and wants saying rather than leaving the
 * upload box greyed out with no explanation.
 */
export default function Backup() {
  const config = useQuery({ queryKey: ['config'], queryFn: api.config })
  const [withAuth, setWithAuth] = useState(false)

  const meta = useQuery({
    queryKey: ['backup-meta', withAuth],
    queryFn: () => api.backupMeta({ auth: withAuth ? '1' : '' }),
    retry: false,
  })

  const allowRestore = Boolean(config.data?.allow_restore)

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Backup</h2>
          <p>
            One file containing everything needed to stand this archive up somewhere
            else — the manifest, the search index, tags, failures, and every renamed
            PDF with its content-addressed store and <code>by-title</code> links.
          </p>
        </div>
      </div>

      <section className="card">
        <h3>Download</h3>
        {meta.isLoading ? <Spinner label="Reading the archive…" /> : null}
        {meta.error ? <ErrorBox error={meta.error} /> : null}
        {meta.data ? (
          <>
            <div className="grid cols-4">
              <Stat label="documents" value={meta.data.documents} />
              <Stat label="format" value={`v${meta.data.format}`} />
              <Stat label="stargate" value={meta.data.stargate_version} />
            </div>
            <p className="muted small">
              The index is the part worth backing up. <code>manifest.csv</code> records
              only paths and hashes; the text of every document lives in the search
              index and nowhere else, so rebuilding it means running the model over
              every PDF again.
            </p>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={withAuth}
                onChange={(e) => setWithAuth(e.target.checked)}
              />
              Include the sign-in (<code>auth.json</code>) — off by default: a
              password hash is not part of an archive, and each deployment usually
              keeps its own
            </label>
            <p>
              <a
                className="primary"
                href={api.backupUrl({ auth: withAuth ? '1' : '' })}
                download
              >
                Download backup
              </a>
            </p>
            <p className="muted small">
              Streamed as it is built, so nothing waits for the whole archive to be
              packed first. Equivalent on the command line:{' '}
              <code>stargate backup -O stargate-backup.tar.gz</code>
            </p>
          </>
        ) : null}
      </section>

      <section className="card">
        <h3>Restore</h3>
        {allowRestore ? (
          <RestoreForm />
        ) : (
          <div className="alert warn">
            <p>
              This server does not accept backups. Restoring <strong>replaces</strong>{' '}
              the whole archive, so it is off unless the server was started with{' '}
              <code>--allow-restore</code>.
            </p>
            <p className="muted small">
              It is deliberately separate from <code>--read-only</code>: a server that
              shows an archive authored on another machine wants to refuse edits — the
              next restore would destroy them anyway — while still accepting the new
              archive from the machine that authors it.
            </p>
          </div>
        )}
      </section>
    </>
  )
}

function RestoreForm() {
  const client = useQueryClient()
  const fileRef = useRef(null)
  const [file, setFile] = useState(null)
  const [confirmed, setConfirmed] = useState(false)
  const [withAuth, setWithAuth] = useState(false)

  const restore = useMutation({
    mutationFn: () => api.restore(file, { auth: withAuth ? '1' : '' }),
    onSuccess: () => {
      // Everything on screen describes an archive that no longer exists.
      client.invalidateQueries()
      setFile(null)
      setConfirmed(false)
      if (fileRef.current) fileRef.current.value = ''
    },
  })

  return (
    <>
      <div className="alert warn">
        Restoring <strong>replaces this archive wholesale</strong>. It is not a merge:
        two archives imported separately have different manifests over
        possibly-overlapping content, and there is no rule that would be right for
        both “the same archive, newer” and “somebody else's archive”.
      </div>

      <input
        ref={fileRef}
        type="file"
        accept=".gz,.tgz,application/gzip"
        onChange={(e) => {
          setFile(e.target.files?.[0] || null)
          setConfirmed(false)
          restore.reset()
        }}
      />

      {file ? (
        <>
          <p className="muted small">
            {file.name} — {(file.size / 1e6).toFixed(1)} MB
          </p>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={withAuth}
              onChange={(e) => setWithAuth(e.target.checked)}
            />
            Also restore the sign-in, if this backup carries one — otherwise the
            account on this server is left alone
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            I understand this replaces the archive currently on this server
          </label>
        </>
      ) : null}

      {restore.error ? <ErrorBox error={restore.error} /> : null}
      {restore.data ? (
        <div className="alert ok">
          Restored {restore.data.backup?.documents ?? 0} document(s) from a backup made{' '}
          {restore.data.backup?.created_at
            ? `at ${new Date(restore.data.backup.created_at * 1000).toLocaleString()}`
            : 'by an earlier version'}
          . Run <strong>Verify</strong> with the source folder left blank to prove every
          file arrived intact.
        </div>
      ) : null}

      <p>
        <button
          className="primary"
          disabled={!file || !confirmed || restore.isPending}
          onClick={() => restore.mutate()}
        >
          {restore.isPending ? 'Restoring…' : 'Replace this archive'}
        </button>
      </p>
      <p className="muted small">
        The upload is written to a temp file beside the archive and unpacked there
        first, so a cut connection or a bad file leaves the current archive untouched.
        Equivalent on the command line:{' '}
        <code>stargate restore stargate-backup.tar.gz --force</code>
      </p>
    </>
  )
}
