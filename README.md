# OneDrive Pal

A local macOS dashboard and resumable file copier for OneDrive. Python 3.10+;
no third-party packages, account login, uploads, CDN assets or telemetry.
It observes OneDrive downloads; it does not control OneDrive's download queue.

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
