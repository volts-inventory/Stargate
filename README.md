<div align="center">

# Stargate

**Turn a pile of nameless PDFs into a searchable, well-named archive — entirely on your own machine.**

[Install](#install) • [How it works](#how-it-works) • [Subcommands](#subcommands) • [Configuration](#configuration) • [FAQ](#faq)

![version](https://img.shields.io/badge/version-0.2.0-58839b?style=flat-square)
![Supports macOS & Linux](https://img.shields.io/badge/Supports-macOS_%26_Linux-blueviolet?style=flat-square)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue?style=flat-square&logo=python&logoColor=white)
![AI: 100% local](https://img.shields.io/badge/AI-100%25_local-success?style=flat-square)
![No API keys](https://img.shields.io/badge/API_keys-0-lightgrey?style=flat-square)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)

</div>

> *“`doc_00001.pdf`, `scan-448.pdf`, `0000123.pdf` … which one was the remote-viewing report again?”*

Stargate reads each PDF in a folder with a **local** vision-language model, gives it a
descriptive title (`Remote-Viewing-Session-Report.pdf`), copies it into a clean output
folder under that name, and indexes the full text so you can search the whole pile later.
No API keys, no cloud round-trip, no documents leaving the building. It grew out of work
renaming the CIA's declassified *Project Stargate* archive, so it is built to scale to
thousands of files — parallel workers, a resumable manifest, content-hash dedupe, a daemon
mode for inboxes that never stop filling up, an undo button, and a verify pass for when you
need to prove the archive is still intact.

```console
$ stargate import ~/foia-dump --summary --progress
[3/3] ok=3 failed=0   0.4/s eta 00:00
doc_00001.pdf -> Remote-Viewing-Session-Report.pdf  [ok]
scan-448.pdf  -> Memo-on-Project-Funding.pdf         [ok]
0000123.pdf   -> Cable-re-Field-Operations.pdf       [ok]
summary: 3 ok, 0 failed, 0 dry-run (total 3)

$ stargate query "remote viewing"
1 match(es):
  [-] Remote-Viewing-Session-Report - 1983 psychic-intelligence assessment - 83_07
      -> Remote-Viewing-Session-Report.pdf
```

### Table of Contents

- [Features](#features)
- [Prerequisites](#prerequisites)
- [Install](#install)
- [How it works](#how-it-works)
- [Subcommands](#subcommands)
- [Web app](#web-app)
- [Backup and restore](#backup-and-restore)
- [Configuration](#configuration)
- [FAQ](#faq)
- [License](#license)

---

## Features

- **100% local.** Transcription and titling run against a local model server (MLX on macOS,
  Ollama on Linux). Nothing is uploaded; you need no API key and no account.
- **Point it at any folder.** `stargate import <folder>` reads PDFs in place and writes
  **renamed copies** to `./final/` — your originals are only ever read, never moved,
  renamed, or deleted.
- **Identity by content, not name.** Every file is keyed by its content hash, so re-runs
  **resume** (already-done files are skipped), byte-identical duplicates are processed once,
  and renaming a source file doesn't trick it into reprocessing.
- **Full-text search built in.** Each import populates a SQLite FTS5 index; `stargate query`
  searches the whole archive instantly without touching the model.
- **Crash-safe and concurrency-safe by design.** Output copies, the content-addressed store,
  and the manifest rewrite are written atomically (temp + `os.replace`); concurrent workers
  reserve filenames with exclusive-create, so an interrupted or parallel run never corrupts
  the archive or silently overwrites a file.
- **Scales to thousands of files.** Parallel workers share one in-memory model, a resumable
  `manifest.csv` records every rename, and a single bad PDF lands in `failures.csv` instead
  of killing the batch.
- **Daemon mode.** `stargate watch` polls a folder and imports new drops as they land.
- **Reversible.** `stargate undo` deletes everything a run produced (and prunes the manifest);
  `stargate verify` re-hashes the archive to prove it's intact.
- **Browser front end.** `stargate serve` runs a local React app over the same archive:
  search it, read the PDFs, edit tags, start an import and watch it rename files live.
  It binds `127.0.0.1` and needs no cloud account, exactly like the CLI; bind it to the
  LAN instead and it puts a password in front.
- **Yours to shape.** Custom filename templates, casing styles, category subfolders, glob
  include/exclude filters, size caps, custom prompts, JSON sidecars, and a content-addressed
  storage layout — all opt-in flags.
- **Pluggable backend.** Ship your own provider with `--provider module.path:factory`.

## Prerequisites

- **Python 3.9+**
- **[poppler](https://poppler.freedesktop.org/)** on `PATH` (`pdftoppm`) — `pdf2image` uses it
  to rasterize pages.
- A **local AI backend** matching your OS (Stargate picks one for you):
  - macOS → [mlx-vlm](https://github.com/Blaizzy/mlx-vlm), served by `mlx_vlm.server` on `localhost:8080`
  - Linux → [Ollama](https://ollama.com/) daemon on `localhost:11434`

> [!IMPORTANT]
> Stargate runs on **macOS and Linux only**. Windows is not supported.

> [!WARNING]
> Without the poppler binaries on your `PATH`, `pdf2image` cannot render pages and every file
> fails transcription. `brew install poppler` (macOS) or `apt-get install poppler-utils` (Linux).

## Install

```bash
git clone https://github.com/volts-inventory/stargate
cd stargate
./install.sh            # OS-aware: deps + provider runtime + default model
```

`install.sh` is idempotent and does the OS-appropriate setup for you:

- `pip install -e .` — installs the package and its dependency (`pdf2image`) from
  `pyproject.toml`, and exposes the **`stargate`** command,
- **macOS** → `pip install mlx-vlm`, ensures poppler, and pre-downloads the Gemma 4 E4B MLX weights,
- **Linux** → installs the Ollama daemon, ensures `poppler-utils`, and `ollama pull gemma4:e4b`,
- pre-fetching the model so your first run isn't a multi-GB stall,
- building the [web UI](#web-app) into `web/dist` when `npm` is available (skipped
  otherwise — nothing else needs Node).

Then point it at a folder of PDFs:

```bash
stargate import ~/your-pdfs       # rename ~/your-pdfs into ./final/
stargate query "your search"      # search the archive you just built
stargate serve                    # …or work on it in a browser
```

> [!NOTE]
> All examples below use the installed `stargate` command; `python3 -m stargate …` is
> equivalent and works without installing (straight from a checkout). Stargate spawns its
> model server on demand and SIGTERMs it on exit; read-only commands (`query`, `verify`,
> `undo`, `stats`, …) never start it. Server logs go to `~/.stargate/logs/`.

## How it works

An `import` run is a fan-out pipeline. The main process scans the folder you name and hands
work to a pool of workers, each with its own connection to the local model. One PDF flows
through five steps:

```
                                  ┌─────────────────── worker ───────────────────┐
  <your-folder>/*.pdf             │                                               │
        │      ┌──────────┐       │  ┌─────────┐  ┌───────┐  ┌───────┐  ┌──────┐  │
        └─────▶│  scan +  │──────▶│  │ extract │─▶│ title │─▶│ parse │─▶│ name │  │
               │ sha-1 +  │ tasks │  │ (OCR)   │  │ (LLM) │  │ fields│  │ +place│ │
               │  dedup   │       │  └─────────┘  └───────┘  └───────┘  └──────┘  │
               └──────────┘       └────────────────────┬──────────────────────────┘
                                                        │ row
                              ┌─────────────────────────▼─────────────────────────┐
                              │ manifest.csv  +  SQLite FTS5 index  (+ sidecar)    │
                              └────────────────────────────────────────────────────┘
```

1. **Extract** — the first `--max-pages` pages are rasterized (`pdf2image`/poppler) and OCR'd
   to text by the model.
2. **Title** — that text plus a prompt is sent to the model, which returns a title shaped
   `Name - Summary - Date`.
3. **Parse** — the title is split into `name` / `summary` / `date`, and a document `type`
   (memo, report, cable, …) is detected from keywords.
4. **Name** — the title is sanitized into a safe filename and cased per `--naming-style`.
5. **Place** — the PDF is **copied** to the output dir under its new name (originals untouched),
   a row is appended to `manifest.csv`, and the text is upserted into the search index.
   Failures go to `failures.csv` so one bad PDF never kills the batch.

The model loads **once per command** and is shared by every worker, so more workers don't mean
more RAM for weights. Re-running is safe: a PDF already recorded as `ok` (matched by content
hash) is skipped, and byte-identical duplicates are processed only once. The output copy, the
content-addressed store, and the manifest are written atomically, and concurrent workers
reserve output names with exclusive-create — an interrupted or parallel run can't corrupt the
archive.

## Subcommands

A subcommand is always required — there is no implicit default. Run
`stargate <subcommand> --help` for the full flag list of any one.

| Subcommand | What it does |
| --- | --- |
| [`import`](#import) `<folder>` | Read PDFs from a folder, rename with the LLM, write copies to `--output-dir` |
| `watch` `<folder>` | Same as `import`, but loop forever and pick up new drops (`--interval` / `--once` / `--iterations`) |
| `query` `<term>` | Full-text search the SQLite index; exits non-zero on no match |
| `verify` `[folder]` | Audit a run: missing sources/outputs, SHA drift, CAS drift, unreadable files. Omit the folder to audit the outputs alone |
| `undo` | Delete everything a run produced and prune the manifest |
| `stats` | Status / model / category / error breakdown of a manifest |
| `info` `<token>` | Full record for one document by sha1 prefix or source filename |
| `tag` `add\|remove\|list` | Add, remove, or list user tags on manifest rows |
| `export` | Render the manifest as `json` / `jsonl` / `md` |
| `browse` | Render a self-contained, filterable HTML index of the archive |
| [`serve`](#web-app) | Run the local web app: JSON API + React UI over the archive |
| [`backup`](#backup-and-restore) | Write the whole archive to one file — manifest, index, tags, PDFs, CAS |
| [`restore`](#backup-and-restore) `<file>` | Replace this archive with one from a backup |
| `dedupe` `<folder>` | Find (and with `--apply`, delete) duplicate PDFs by sha1 |
| `set-provider` `<name>` | Persist an AI backend + model choice into `.stargaterc` |

### import

The main command. Takes the source folder as a required positional argument, writes renamed
copies to `./final/`, and talks to whichever backend is configured.

```bash
stargate import in/                 # rename in/ into ./final/
stargate import in/ -o out/ -w 8    # custom output dir + 8 workers
stargate import in/ --dry-run       # preview titles, copy nothing
stargate import in/ --categorize    # final/Memo/…, final/Cable/…
```

Shaping the output:

```bash
--template "{date} - {name}"     # placeholders: {title} {name} {summary} {date} {type}
--naming-style kebab             # casing: default | kebab | snake | title
--include "2023-*.pdf"           # glob filter on the folder (default: *.pdf)
--exclude "draft-*.pdf"          # skipped after --include
--max-file-size 5000000          # skip PDFs larger than 5 MB
--limit 100                      # cap this run at 100 files
--retry-failed                   # reprocess only the rows in failures.csv
--no-resume                      # ignore the manifest, redo everything
--prompt-file my-prompt.txt      # custom prompt (must contain the {text} placeholder)
--sidecars                       # write a {stem}.json metadata file per output
--cas                            # content-addressed store: {sha[:2]}/{sha}.pdf + by-title/ symlink
--json-out rows.json             # also dump the run's rows as a JSON array
--events run.ndjson              # stream machine-readable run events ('-' = stdout)
```

`--events` writes one JSON object per line while the run is in flight — a `start`, a
`row` per completed file, and a final `end` — so another program can follow the run
instead of scraping log lines. It is what [`serve`](#web-app) uses to drive its live
progress view, and it works just as well for a CI job or an editor plug-in:

```console
$ stargate import in/ --events - | jq -r 'select(.event=="row") | "\(.done)/\(.total) \(.source)"'
1/3 doc_00001.pdf
2/3 scan-448.pdf
3/3 0000123.pdf
```

### query / verify / undo

```bash
stargate query "iran AND contra" --limit 5     # FTS5 syntax when supported
stargate verify in/ -o ./final --json          # audit; exit 1 on any drift
stargate verify -o ./final                      # outputs only — no source folder
stargate undo --dry-run                         # list what undo would delete
```

`query` reads only the SQLite index (instant, never touches the model) and exits non-zero
when there are no matches — or with a friendly hint if nothing has been imported yet. `verify`
re-hashes every file and reports source-missing, output-missing, SHA drift, CAS payload drift,
and unreadable files. **The source folder is optional**: leave it off and the audit covers the
outputs alone, which is how you check an archive [restored from a
backup](#backup-and-restore), where the sources were never copied and never should be. `undo`
deletes exactly what a run produced; your originals are never touched.

## Web app

`stargate serve` puts a browser front end on the archive — a React app served by a
small stdlib HTTP server, with no framework, no cloud service, and no account anywhere
but your own machine. It is
the same local tool with a different surface: everything it shows comes from
`manifest.csv`, the SQLite index, and `tags.csv`, and everything it changes goes
through the same code the CLI calls.

```bash
cd web && npm install && npm run build   # once; ./install.sh does this for you
stargate serve                            # http://127.0.0.1:8765
```

What it gives you over `browse`:

- **Search and browse** — full-text search across every transcribed page, plus a
  filterable, sortable document table with category/status/tag facets. Filters live in
  the URL, so a filtered view is a link you can keep.
- **Read the documents** — each record opens with its PDF inline, its sidecar metadata,
  and an editor for its tags.
- **Run imports** — pick a folder, set the same options the CLI takes, and watch files
  get renamed one by one: a live progress bar, per-file rows, and the run's log
  streamed over Server-Sent Events. Cancel behaves exactly like Ctrl-C, so a cancelled
  run stays resumable.
- **Verify** — run the audit and read the drift report as a table.
- **Add it to a phone's home screen** — the app ships an icon and a web manifest, so
  "Add to Home Screen" on iOS or Android gives you a standalone launcher rather than a
  bookmark.

Runs happen in a child process — the same `stargate import` you could have typed. The
server never loads a model itself, so a hung run can be cancelled without taking the UI
with it, and an import cannot corrupt the server's own state. Only one run goes at a
time, since `manifest.csv` is appended by the run's main process and two concurrent
imports would interleave their writes.

```bash
stargate serve --port 9000 -o ./renamed     # match the archive you actually built
stargate serve --read-only                   # browse and search; refuse every write
stargate serve --host 0.0.0.0                # reachable on the LAN; turns on the login
```

> [!IMPORTANT]
> The web app can start import runs, which read any folder you name and write renamed
> copies. It therefore binds `127.0.0.1` by default and is built to stay reachable only
> by you: it restricts the `Host` header (which is what defeats DNS rebinding), refuses
> state-changing requests from another origin, and serves documents only from
> `--output-dir` after resolving symlinks — so neither a crafted URL nor a tampered
> manifest can read a file elsewhere.

### Serving it on your LAN

To reach the app from another machine, bind an address other than loopback:

```bash
stargate serve --host 0.0.0.0 --allow-host 192.168.1.50
```

Binding off loopback turns on a **sign-in page**. The first account is `admin` /
`changeme`, and it makes you replace that before the app opens:

```console
Stargate web app: http://192.168.1.50:8765/
```

Nothing else changes: same-origin is judged against the request's own `Host`, so the
app works identically at `127.0.0.1`, at a LAN IP, or behind a proxy, while a page on
any other site is still refused.

#### The sign-in

One account, one password, hashed with PBKDF2-SHA256 and stored in `auth.json` beside
the manifest. The session is an HMAC-signed `HttpOnly` cookie; changing the password
invalidates every session already open, and repeated failures from one address are
rate-limited. Sign out from the sidebar.

| Variable | Effect |
| --- | --- |
| `STARGATE_AUTH` | `1` forces the login on for a loopback run; `0` turns it off for a bind that is already behind something else — an authenticating reverse proxy, or a Tailscale-only interface. Otherwise: on when off loopback. |
| `STARGATE_AUTH_PASSWORD` | Seeds the first password instead of `changeme`, so a container never comes up on a known one. |
| `STARGATE_ADMIN_USERNAME` | The account name. Default `admin`. |
| `STARGATE_AUTH_DIR` | Where `auth.json` lives, if not beside the manifest. |
| `STARGATE_COOKIE_SECURE` | Adds `Secure` to the session cookie. Set it only with TLS in front — on plain HTTP the cookie would never come back and you would be locked out. |
| `STARGATE_SESSION_MAX_AGE_S` | Session lifetime. Default 7 days. |

A loopback-only run has no login: the bind is already the boundary there, and a password
would be pure friction.

`--token` is still there, unchanged, and still satisfies every API check — it is how a
script or `curl` authenticates, and it needs no cookie jar. What it is no longer is how a
*person* gets in: a browser cannot put an `Authorization` header on the `<script>` tags
of the app shell, and `EventSource` cannot set headers at all, which is why the token
used to have to travel in the query string. A cookie has neither problem.

`--allow-host NAME` still matters, and `serve` still warns when it is unset: without it
any `Host` header is accepted, which leaves DNS rebinding open — a hostile page can point
its own domain at your server's address and drive it from a visitor's browser. List the
IP or hostname you actually browse to (repeatable; loopback is always allowed).

Add `--read-only` if the other machine only needs to search and read — it refuses every
write, imports included. And `--allow-origin https://stargate.example.com` if a reverse
proxy fronts the server under a different name.

> [!WARNING]
> A password over plain HTTP is fine on a home LAN, but it is *not* a substitute for TLS
> on an untrusted network — the password and your document text both cross the wire
> in the clear. Put it behind a reverse proxy with HTTPS, or over a VPN/Tailscale, before
> exposing it beyond a network you control. Do not port-forward it to the internet.

Running it as a service on a Linux box:

```ini
# /etc/systemd/system/stargate.service
[Unit]
Description=Stargate archive web app
After=network-online.target

[Service]
User=you
WorkingDirectory=/srv/stargate          # where manifest.csv (and auth.json) live
Environment=STARGATE_AUTH_PASSWORD=…    # seeds the first password, not "changeme"
ExecStart=/usr/local/bin/stargate serve --host 0.0.0.0 \
    --allow-host stargate.lan
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

`serve` holds no state of its own, so restarting it is always safe: the archive is the
files on disk. The one thing a restart drops is the run history in the **Runs** view —
any import that was in flight is signalled and stopped with it, and stays resumable.

### Hacking on the UI

The front end is a plain Vite + React app in [`web/`](web) — React Router for routes,
TanStack Query for fetching, one hand-written stylesheet, no component library.

```bash
stargate serve            # terminal 1: the API on :8765
cd web && npm run dev     # terminal 2: Vite on :5173, proxying /api to it
```

Vite proxies `/api` so the dev server and the API share an origin; that keeps the
browser from making a cross-origin request the server would refuse. `npm run build`
writes `web/dist`, which is exactly where `serve` looks (override with `--static-dir`).
Without a build, `serve` still answers every API route and the page tells you how to
build the UI.

## Backup and restore

An archive is not one file, which is the whole reason these commands exist. It
is a manifest, a full-text index, a tags file, a failures file, and an output
directory that quietly holds three more things — the renamed PDFs, the
content-addressed store, and the `by-title` symlinks into it. Copying "the PDFs"
gets you none of the rest; copying four of the five gets you an archive that
looks fine until you search it.

```bash
stargate backup -O stargate-backup.tar.gz     # everything, one file
stargate restore stargate-backup.tar.gz       # replace this archive with it
stargate verify -o ./final                     # prove it arrived intact
```

> [!IMPORTANT]
> **The index is the part worth backing up.** `manifest.csv` records only
> `source, renamed, sha1, category, model, status`. The *text* of every document
> lives in the FTS5 index and nowhere else, put there by the model at import
> time — so the index is not a cache you can regenerate. Rebuilding it means
> running the model over every PDF again. A copy that drops it looks complete
> and answers every search with nothing.

**A backup is portable, not just a copy.** Names inside the tar are fixed, so the
machine that keeps its archive at `./manifest.csv` and `./final` can hand it to
one that wants `/data/manifest.csv` and `/data/documents`. The restore writes to
whatever *that* host is configured to use.

**Restoring is wholesale, not a merge.** Two archives imported separately have
different manifests over possibly-overlapping content, and no rule would be right
for both "the same archive, newer" and "somebody else's archive". So `restore`
refuses to overwrite a populated manifest without `--force`, and the unpack
happens beside the archive and only then moves anything — a cut connection, a
full disk or a bad member leaves what you have exactly where it was.

**`auth.json` stays out by default.** A password hash is not part of an archive's
content, and a backup usually moves between deployments that each keep their own
sign-in. `--with-auth` includes it, for cloning a whole server rather than an
archive.

Sources do not travel, and should not: `import` only ever read them. That is why
`verify` takes the folder as an *optional* argument — omit it and the audit
covers outputs alone, which is the permanent and correct state of a restored
clone.

### Piping it straight across

`-O -` writes to stdout and `restore -` reads stdin, so an archive can move
between two machines without landing as a whole file on either:

```bash
stargate backup -O - | ssh archive-box 'cd /srv/stargate && stargate restore - --force'
```

### From the browser

The **Backup** page does both ends. The download streams as it is built, so
nothing waits for a multi-gigabyte archive to be packed first; the upload is
written to a temp file beside the archive and unpacked there before anything
moves.

```bash
stargate serve                                  # download only
stargate serve --no-imports --allow-restore     # no model here; tags still yours
stargate serve --read-only --allow-restore      # archive authored elsewhere
```

### Three switches, not one

| Flag | Refuses | Leaves working |
| --- | --- | --- |
| `--no-imports` | starting import runs | everything else — search, reading, **tagging** |
| `--read-only` | every write: imports **and** tag edits | all reading |
| `--allow-restore` | *(grants)* accepting an uploaded archive | — |

**`--no-imports` is the one for a box with no model behind it.** No GPU, or no
model server it can reach: it should not offer to start a run it can only fail,
but nothing about a missing GPU requires freezing your tags. `--read-only` is
the bigger hammer, for when the archive itself is authored elsewhere and a local
edit would be destroyed by the next restore. Neither has ever restricted
*reading* — search, browsing, opening PDFs, verify, stats and export are
untouched by both.

> [!NOTE]
> `--allow-restore` is **separate from `--read-only`**, and the pair is the
> point. A box that serves an archive authored on another machine wants to
> refuse edits — tags live in `tags.csv` *inside* the archive, so a tag added
> there is destroyed by the next restore anyway — while still accepting the new
> archive from the machine that does the authoring.
>
> Exempting restore from `--read-only` instead would make the read-only badge a
> lie and let anyone signed in replace the archive. Requiring write mode for it
> would make the arrangement impossible. So it is off by default and
> independent.

That pair is what makes "author it where the GPU is, serve it where the box is"
work: import on a machine that can run the model, press **Download backup**, then
upload it on the box that only ever serves. See [Serving it on your
LAN](#serving-it-on-your-lan) for the sign-in that guards the receiving end —
restoring is destructive, so it should never be reachable without one.

## Configuration

Persist defaults in an INI file under a `[stargate]` section, found at `./.stargaterc` then
`~/.stargaterc` (override with `--config PATH`). Any `Config` field works as a key; explicit
CLI flags always win.

```ini
[stargate]
output_dir = ./renamed
workers = 8
naming_style = kebab
summary = true
sidecars = true
cas = true
```

The source folder is **not** configurable here — it is always passed as the positional
`import <folder>` argument, so a run never reads a hidden default directory.

**Switching backends.** `set-provider` writes your choice so later commands pick it up:

```bash
stargate set-provider ollama        # or: mlx, or module.path:factory
stargate import ./in                 # now uses Ollama
```

| Provider | Default model | Notes |
| --- | --- | --- |
| `mlx` | `mlx-community/gemma-4-e4b-it-4bit` | macOS default; local |
| `ollama` | `gemma4:e4b` | Linux default; local |
| `module:attr` | (whatever you pass with `--model`) | custom plug-in |

Both local providers speak HTTP and need no Python SDK at run time: `ollama` hits
`localhost:11434` (override with `OLLAMA_HOST`), `mlx` hits `mlx_vlm.server` on
`localhost:8080` (override with `MLX_HOST`). A custom provider is a `module.path:factory`
where `factory(cfg)` returns an object exposing `transcribe(image_paths) -> str` and
`title_for(text, prompt_template) -> str`. Stargate warns if a host override points somewhere
non-loopback, since that is where your document text would be sent.

## FAQ

**Can I move an archive to another machine?**
Yes — `stargate backup -O archive.tar.gz` on one, `stargate restore archive.tar.gz`
on the other, then `stargate verify -o ./final` to prove every file arrived. See
[Backup and restore](#backup-and-restore). Do not just copy `final/`: the text of
every document lives in the search index, not in the manifest or the PDFs' names,
so a copy that misses it answers every search with nothing.

**Can the Pi/NAS serve an archive my laptop imports?**
That is what `--read-only --allow-restore` is for. The laptop runs the model and
produces backups; the always-on box serves the archive and accepts new ones,
while refusing edits — a tag added there would be destroyed by the next restore
anyway. Details in [Backup and restore](#backup-and-restore).

**Are my original PDFs safe?**
Yes. `import` only ever *reads* the source folder and writes **copies** into `--output-dir`.
Nothing in the source is moved, renamed, or deleted. `undo` deletes only files a run produced.

**Does anything leave my machine?**
No. Transcription and titling run against a local model server. There are no API keys and no
network calls to anyone but your own `localhost` backend.

**I ran a command and it just said an error — how do I know which folder it wanted?**
Commands that read PDFs (`import`, `watch`, `dedupe`, `verify`) take the folder as a required
argument, so they fail loudly if you forget it instead of silently scanning the wrong place.
Commands that read the archive (`query`, `stats`, `browse`, `info`, `export`, `tag`, `undo`)
need no folder and tell you plainly if nothing has been imported yet.

**Can I stop a big run and resume later?**
Yes. Press Ctrl-C any time. Every file already recorded as `ok` is skipped on the next
`import` (identity is the content hash, recorded in `manifest.csv`), and `--retry-failed`
reprocesses only the rows in `failures.csv`. A retry that's interrupted leaves `failures.csv`
intact.

**My search for a hyphenated name / a parenthesis returns nothing instead of crashing — why?**
`query` treats your term as a literal phrase, so punctuation is searched, not interpreted as
FTS5 operators. Multi-word input matches as a phrase (adjacent words); use the FTS5 syntax
explicitly (e.g. `iran AND contra`) when you want boolean search.

**What does `verify` actually check?**
It re-hashes each renamed file against the manifest and reports source-missing, output-missing,
SHA drift, content-addressed payload drift, and any file it couldn't read. It exits non-zero if
anything is wrong, so it's safe to gate a backup or a CI job on.

**Where do the manifest and index live?**
Next to where you run the command: `manifest.csv` and `manifest.index.sqlite3` by default
(override with `--manifest` / `--index`). They are the durable record of the archive; the
search and report commands read them, not your folders.

**Can I share the archive index as a web page?**
`stargate browse -o index.html` renders a single self-contained, filterable HTML file with no
external assets. Untrusted titles/filenames are escaped, so it's safe to host or email.

**What's the difference between `browse` and `serve`?**
`browse` is a snapshot: one static HTML file you can email or drop on a static host, with no
server behind it. [`serve`](#web-app) is the live application — it searches the index, opens
the PDFs, edits tags, and starts import runs, so it needs the Python process running. Use
`browse` to hand the index to someone else; use `serve` to work on the archive yourself.

**Is it safe to leave `stargate serve` running?**
On its default `127.0.0.1` binding, yes: only processes on your machine can reach it, and it
refuses requests that don't look like they came from your own browser tab on that address.
Because it *can* start import runs, treat any non-loopback `--host` as publishing the archive
— add `--token` and `--allow-host`, and `--read-only` if the other machine only reads. See
[Serving it on your LAN](#serving-it-on-your-lan).

**Can I run `serve` on my server and use it from my laptop?**
Yes — `stargate serve --host 0.0.0.0 --token … --allow-host <your-server>`, then open the URL
it prints. Everything runs on the server, including the model, so the laptop only needs a
browser. Keep it to a network you trust, or put HTTPS in front of it; see
[Serving it on your LAN](#serving-it-on-your-lan).

**Do I need Node.js?**
Only to build or hack on the web UI. The CLI has no Node dependency at all, and `stargate
serve` runs its JSON API with or without a built bundle.

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 volts-inventory.
