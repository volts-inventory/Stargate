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
- pre-fetching the model so your first run isn't a multi-GB stall.

Then point it at a folder of PDFs:

```bash
stargate import ~/your-pdfs       # rename ~/your-pdfs into ./final/
stargate query "your search"      # search the archive you just built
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
| `verify` `<folder>` | Audit a run: missing sources/outputs, SHA drift, CAS drift, unreadable files |
| `undo` | Delete everything a run produced and prune the manifest |
| `stats` | Status / model / category / error breakdown of a manifest |
| `info` `<token>` | Full record for one document by sha1 prefix or source filename |
| `tag` `add\|remove\|list` | Add, remove, or list user tags on manifest rows |
| `export` | Render the manifest as `json` / `jsonl` / `md` |
| `browse` | Render a self-contained, filterable HTML index of the archive |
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
```

### query / verify / undo

```bash
stargate query "iran AND contra" --limit 5     # FTS5 syntax when supported
stargate verify in/ -o ./final --json          # audit; exit 1 on any drift
stargate undo --dry-run                         # list what undo would delete
```

`query` reads only the SQLite index (instant, never touches the model) and exits non-zero
when there are no matches — or with a friendly hint if nothing has been imported yet. `verify`
re-hashes every file and reports source-missing, output-missing, SHA drift, CAS payload drift,
and unreadable files. `undo` deletes exactly what a run produced; your originals are never
touched.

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

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 volts-inventory.
