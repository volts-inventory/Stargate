// Thin wrapper over the JSON API exposed by `stargate serve`.
//
// Everything is same-origin: in production the Python server serves this
// bundle, and in dev Vite proxies /api to it. That is deliberate — the server
// refuses cross-origin state changes, so there is never an absolute URL here.

// A `--token` server wants a bearer token on every request. Picking it up from
// the URL once and keeping it in sessionStorage means the operator can paste
// the tokenised URL the CLI prints and then navigate normally.
const TOKEN_KEY = 'stargate.token'

function readToken() {
  const fromUrl = new URLSearchParams(window.location.search).get('token')
  if (fromUrl) {
    sessionStorage.setItem(TOKEN_KEY, fromUrl)
    const url = new URL(window.location.href)
    url.searchParams.delete('token')
    window.history.replaceState({}, '', url)
    return fromUrl
  }
  return sessionStorage.getItem(TOKEN_KEY) || ''
}

let token = readToken()

export function authHeaders() {
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/** Append the token to a URL the browser fetches without our headers (SSE, PDFs). */
export function withToken(path) {
  if (!token) return path
  const sep = path.includes('?') ? '&' : '?'
  return `${path}${sep}token=${encodeURIComponent(token)}`
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      Accept: 'application/json',
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...authHeaders(),
      ...(options.headers || {}),
    },
  })
  const text = await response.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      // A non-JSON body from an API route means something upstream broke;
      // surface the raw text rather than a confusing parse error.
      if (!response.ok) throw new ApiError(text.slice(0, 200), response.status)
    }
  }
  if (!response.ok) {
    throw new ApiError(payload?.error || response.statusText, response.status)
  }
  return payload
}

function query(params) {
  const search = new URLSearchParams()
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, value)
    }
  })
  const qs = search.toString()
  return qs ? `?${qs}` : ''
}

export const api = {
  config: () => request('/api/config'),
  stats: () => request('/api/stats'),
  documents: (params) => request(`/api/documents${query(params)}`),
  document: (token) => request(`/api/documents/${encodeURIComponent(token)}`),
  search: (params) => request(`/api/search${query(params)}`),
  failures: (params) => request(`/api/failures${query(params)}`),
  verify: (params) => request(`/api/verify${query(params)}`),
  folders: (params) => request(`/api/folders${query(params)}`),
  runs: () => request('/api/runs'),
  run: (id) => request(`/api/runs/${encodeURIComponent(id)}`),
  backupMeta: (params) => request(`/api/backup/meta${query(params)}`),

  /** The URL the browser downloads a backup from.
   *
   * Deliberately a link target rather than a fetch: the response is a chunked
   * tarball that can run to gigabytes, and pulling it through fetch would
   * buffer the whole archive in the tab before a byte reached disk. Handing
   * the URL to the browser streams it to a file the way any other download
   * works, with a progress indicator we do not have to build.
   */
  backupUrl: (params) => withToken(`/api/backup${query(params)}`),

  /** Upload a backup, replacing this host's archive.
   *
   * The body is the file itself rather than multipart/form-data: there is
   * exactly one part, and a raw octet-stream keeps the server side a
   * spool-to-disk loop instead of a multipart parser it would have to grow.
   */
  restore: (file, params) =>
    request(`/api/restore${query(params)}`, {
      method: 'POST',
      body: file,
      headers: { 'Content-Type': 'application/gzip' },
    }),

  addTag: (docToken, tag) =>
    request(`/api/documents/${encodeURIComponent(docToken)}/tags`, {
      method: 'POST',
      body: JSON.stringify({ tag }),
    }),
  removeTag: (docToken, tag) =>
    request(
      `/api/documents/${encodeURIComponent(docToken)}/tags/${encodeURIComponent(tag)}`,
      { method: 'DELETE' },
    ),
  startRun: (body) =>
    request('/api/runs', { method: 'POST', body: JSON.stringify(body) }),
  cancelRun: (id) =>
    request(`/api/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),

  // Clears the session cookie. The token, if one was pasted into the URL, is
  // dropped too -- otherwise signing out would leave this tab still authorised.
  logout: async () => {
    try {
      await request('/api/logout', { method: 'POST' })
    } finally {
      sessionStorage.removeItem(TOKEN_KEY)
      token = ''
    }
  },
}

export function fileUrl(path) {
  return withToken(`/api/files/${encodeURI(path)}`)
}

export function runEventsUrl(id) {
  return withToken(`/api/runs/${encodeURIComponent(id)}/events`)
}
