import { NavLink, Outlet } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { api } from '../api.js'

const LINKS = [
  { to: '/', label: 'Dashboard', end: true },
  { to: '/documents', label: 'Documents' },
  { to: '/search', label: 'Search' },
  { to: '/import', label: 'Import' },
  { to: '/runs', label: 'Runs' },
  { to: '/verify', label: 'Verify' },
  { to: '/backup', label: 'Backup' },
]

export default function Layout() {
  // Polled rather than pushed: the sidebar only needs to know *that* a run is
  // active (to show the dot), and a live SSE subscription for that is overkill.
  const { data: config } = useQuery({
    queryKey: ['config'],
    queryFn: api.config,
    refetchInterval: 15_000,
  })
  const { data: runs } = useQuery({
    queryKey: ['runs'],
    queryFn: api.runs,
    refetchInterval: 5_000,
  })
  const active = (runs?.items || []).filter(
    (r) => !['done', 'failed', 'cancelled'].includes(r.status),
  ).length

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <h1>Stargate</h1>
          <span>{config?.version ? `v${config.version}` : ''}</span>
        </div>

        <nav className="nav">
          {LINKS.map((link) => (
            <NavLink key={link.to} to={link.to} end={link.end}>
              {link.label}
              {link.to === '/runs' && active > 0 ? (
                <span className="badge">{active} live</span>
              ) : null}
            </NavLink>
          ))}
        </nav>

        {config?.auth ? (
          // In the nav block rather than the footer: the footer is hidden on
          // narrow screens, which is exactly where a home-screen shortcut runs.
          <button
            type="button"
            className="link"
            style={{ alignSelf: 'flex-start', padding: '0 0.6rem' }}
            onClick={async () => {
              await api.logout()
              window.location.href = '/'
            }}
          >
            Sign out
          </button>
        ) : null}

        <div className="sidebar-foot">
          {config?.read_only ? (
            <p className="pill neutral" style={{ marginBottom: '0.75rem' }}>
              read-only
            </p>
          ) : null}
          <dl>
            <dt>manifest</dt>
            <dd>{config?.paths?.manifest || '—'}</dd>
            <dt>output</dt>
            <dd>{config?.paths?.output_dir || '—'}</dd>
          </dl>
        </div>
      </aside>

      <main className="main">
        <Outlet />
      </main>
    </div>
  )
}
