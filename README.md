# OneDrive Pal — macOS OneDrive sync recovery and System Data troubleshooting

> **OneDrive stuck syncing? Hundreds of GB in macOS System Data, while files still look online-only?**
> OneDrive Pal shows the difference between hidden cached content and materialised
> files, and provides a resumable, verified route to a usable local copy. It was
> built to save the days of troubleshooting this problem can otherwise consume.

A local macOS dashboard and resumable file copier for OneDrive. Python 3.10+;
no third-party packages, account login, uploads, CDN assets or telemetry.
It observes OneDrive downloads; it does not control OneDrive's download queue.

## Why this exists: the four-year Mac cache problem

OneDrive Pal was built to resolve a major practical OneDrive problem: hundreds
of gigabytes were already on the Mac, but getting those bytes into usable files
and a verified backup was still difficult.

Microsoft's 2022 move to macOS File Provider introduced a hidden cache that
mirrored OneDrive content. That architecture remained in the legacy engine for
roughly four years. In June 2026, Microsoft acknowledged the cache as a major
source of reliability and performance problems and announced a replacement
Native Sync Engine. Its rollout did not immediately fix every installation; the
Mac that motivated this project still had the older engine, with no applicable
update offered. See [Microsoft's account of the cache problem](https://techcommunity.microsoft.com/blog/OneDriveBlog/making-mac-onedrive-faster-and-more-reliable/4516506).

### Cached bytes and materialised files are different states

| State | What it means |
| --- | --- |
| Online-only placeholder | The visible file has a name and logical size; that alone does not establish that its contents are local. |
| Local cache content | Matching file bytes occupy hidden OneDrive storage while the visible file can still be marked dataless. |
| Materialised file | File Provider exposes readable local content through the visible OneDrive path. The file is still managed by OneDrive. |

A visible placeholder therefore does not, by itself, prove that the file needs
another complete download. Reading it can let File Provider serve content that
is already cached locally. A verified copy outside OneDrive then provides an
ordinary destination file independent of OneDrive's placeholder/cache state.

### What happened in real use

In the case that motivated this tool, **hundreds of gigabytes appeared as
System Data in macOS Settings**. Much of that storage was existing OneDrive
content sitting in its hidden storage rather than appearing as materialised
files in the visible folder. **Making the content usable did not require
hundreds of gigabytes of additional free space or another full download of
those already-cached bytes.** The apparent missing download and the existing
System Data were two views of the same underlying storage problem.

OneDrive Pal made that distinction visible and provided a resumable, verified
way to read and copy the files. In this case, it resolved a substantial OneDrive
usability and recovery problem, rather than merely adding a progress display.

The dashboard separates visible residency, matching cache allocation,
materialisation and destination-copy progress. Cache allocation is a metadata
estimate; successful reads and verification establish what can actually be
copied. Uncached content still needs downloading, and an independent backup
still needs destination space. The tool does not patch Microsoft's engine,
manually delete its hidden cache, or guarantee the same storage outcome on
every filesystem or OneDrive version.

## Before fixing sync: clean up OneDrive online first

**Remove unwanted cloud content through the OneDrive web app before attempting
a full download, materialisation pass or recovery copy.** Let those deletions
propagate. Otherwise the client can keep processing and downloading files you
intend to discard. Check that important work has another copy before deleting;
web deletions also propagate to synced devices.

**Keep active code projects and Python virtual environments outside OneDrive.**
Do not create `.venv`, `venv`, Conda environments or active Git checkouts inside
the synced folder, or run builds and development workloads there. Dependency
installation, Python bytecode, `__pycache__`, `node_modules`, build outputs and
rapidly changing Git metadata can create thousands of small files and constant
sync work. Keep the working repository and its environment on an ordinary local
path; use Git for code history and OneDrive for selected data, reports and
finished deliverables.

For existing projects, preserve uncommitted code, unpushed commits and dependency
specifications before removing any environments or generated output. Clean up
obsolete environments, disposable build/cache files and unwanted datasets online
first. **Reducing the cloud workload is the first recovery step.**

## Set up

1. Keep this folder on your Mac, preferably outside OneDrive.
2. Copy `config.example.json` to `config.json` and edit it:
   - `onedrive_root`: your OneDrive folder; blank auto-detects a single account.
   - `source_subfolder`: relative folder to copy; blank means all OneDrive.
   - `destination`: the exact destination folder for that source, including its final folder name.
   - `exclude_top_level`: names to omit inside the selected source (`Shared Files` by default).
3. Double-click **Start Monitor.command**. The dashboard stays local and refreshes automatically.
4. Double-click **Plan Copy.command**, review `.runtime/copier/plan.json`, then
   **Start Copy.command** to transfer. Stop other copies into that destination first.

Or, from a Terminal opened in this folder:

```sh
python3 onedrive_pal.py monitor
python3 onedrive_pal.py plan
python3 onedrive_pal.py copy --run
python3 onedrive_pal.py status
```

## What it does

- Tracks visible residency, matching OneDrive cache content, recent materialisation,
  app-wide staging, disk space and observed progress. These are metadata estimates;
  source materialisation and external copy progress are separate.
- Copies regular files largest first and creates only needed parent folders. Empty
  directories are omitted. Two workers handle files below 1 MiB; configurable 1–4.
- Verifies existing files with SHA-256 before skipping. `copy --run --missing-only`
  instead skips equal-size existing files **without verifying them**.
- Resumes its partial transfers and logs failures without overwriting conflicting
  existing files. Ctrl-C pauses; rerun to resume. Keep `.runtime` and `.part` files.
- Excludes Finder aliases, `.DS_Store` and AppleDouble metadata. Resource forks,
  extended attributes and Unix permissions are not preserved. Unsupported symlinks
  are logged. exFAT may need an extra copy/readback and temporary disk space.

Logs: `.runtime/copier/events.jsonl` and `failures.jsonl`; verification ledger:
`verified.sqlite`. Detailed inventories and local paths stay on your machine.
Copy one job at a time per package; do not share or delete its live runtime state.

The default `file_mode` uses a local HTML page without a server. Set it to `false`
for a server bound only to `127.0.0.1`. OneDrive cache layouts vary; `cache_roots`
can override discovery. Busy folders are retried, and incomplete scans are labelled.
A backup is complete only when failures have been reviewed and verification passes.

Tests: `python3 -m unittest discover -s tests`; optional UI arithmetic tests:
`node tests/test_copy_progress.cjs`. Node is not required to run the application.

## Related symptoms and search terms

OneDrive stuck syncing on Mac; OneDrive processing changes; OneDrive download
stuck; macOS System Data taking hundreds of GB; OneDrive hidden cache; File
Provider dataless files (`SF_DATALESS`); OneDrive Files On-Demand; downloaded but
not available offline; cache versus materialised/materialized files; resumable
OneDrive backup; verified OneDrive copy to an external drive.
