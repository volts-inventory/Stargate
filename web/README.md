# Stargate web UI

The browser front end for [Stargate](../README.md), served by `stargate serve`.

Plain Vite + React: React Router for routes, TanStack Query for fetching, one
hand-written stylesheet. No component library, no CSS framework, no state
manager — the app is a handful of pages over a JSON API, and anything heavier
would outweigh it.

## Build

```bash
npm install
npm run build      # -> web/dist, which `stargate serve` serves by default
```

`../install.sh` runs both for you when `npm` is on the PATH.

## Develop

```bash
stargate serve      # terminal 1: the API on 127.0.0.1:8765
npm run dev         # terminal 2: Vite on 127.0.0.1:5173
```

Vite proxies `/api` to the Python server, so the browser only ever makes
same-origin requests — the server rejects cross-origin state changes, so a
direct fetch to `:8765` from `:5173` would be refused. Point the proxy
elsewhere with `STARGATE_API=http://127.0.0.1:9000 npm run dev`.

## Layout

| Path | What lives there |
| --- | --- |
| `src/api.js` | The only place that talks HTTP: one wrapper per API route, plus token handling |
| `src/hooks/useRunEvents.js` | Folds a run's Server-Sent Events into live progress state |
| `src/components/` | `Layout` (nav), `RunProgress` (live run view), `ui.jsx` (small shared pieces) |
| `src/pages/` | One file per route: Dashboard, Documents, DocumentDetail, Search, Import, Runs, RunDetail, Verify |
| `src/styles.css` | Everything visual, with light and dark palettes as CSS variables |

## Notes

- **Run progress replays.** `/api/runs/:id/events` replays a run's whole history
  to every new subscriber before switching to live events, so a page opened late
  — or reloaded mid-run — still renders the complete run. That is why
  `useRunEvents` starts from empty state and never merges in a separate snapshot
  fetch: doing both would double-count every row.
- **Filters live in the URL.** The documents view keeps its query in search
  params, so a filtered view is linkable and survives a reload.
- **`--read-only` is respected in the UI.** `/api/config` reports it, and the
  affected controls disappear rather than failing on submit.
