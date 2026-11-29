# OneDrive Pal — fix macOS OneDrive sync issues and recover inaccessible cached files

> **OneDrive stuck syncing? Hundreds of GB in macOS System Data, while files still look online-only?**
> OneDrive Pal distinguishes hidden cached content from materialised files and provides a resumable, verified route to a usable local copy—built to save days of troubleshooting.

A local macOS dashboard and resumable file copier for OneDrive. Python 3.10+; no third-party packages, account login, uploads, CDN assets or telemetry. Tracks cache, materialisation and copy progress so you can spot problems as they appear. Ideal for backing up data with complicated folder structures.

![OneDrive Pal dashboard in warm gold and pale ocean blue, showing a synthetic file structure](docs/images/dashboard-demo.jpg)

*Golden shaded cat by the ocean: warm gold, cloud white and pale sea blue. All folders, filenames and figures in this browser capture are synthetic.*

Open **`demo.html`** locally to explore the synthetic dashboard. Demo mode does not scan your OneDrive, connect to an account or read live monitor state.

## 1. The OneDrive sync problem

OneDrive’s legacy hidden-cache problem persisted for roughly four years, from 2022 to 2026. In the case that motivated this tool, **hundreds of GB shown as System Data were already-downloaded files awaiting materialisation**. Making them usable did **not** require equivalent additional free space or another full download. OneDrive Pal helped resolve that substantial recovery problem. [Microsoft’s account of the cache problem](https://techcommunity.microsoft.com/blog/OneDriveBlog/making-mac-onedrive-faster-and-more-reliable/4516506).

## 2. Before you start

If you store codes in OneDrive folder, make sure to **Clean up unwanted files online first and let deletions sync.** As a rule of thumb, active codes, virtual environments and build outputs lives outside of OneDrive. Preserve your source code and important data before deleting anything.

## 3. Quick start guide

### Prepare the app

1. Download and extract this repository to a local folder **outside OneDrive**. You need Python 3.10 or newer; check with `python3 --version` in Terminal.
2. Copy `config.example.json` to `config.json`. Leave `onedrive_root` blank to auto-detect a single OneDrive account, or enter the full path if you have several.
3. For a backup, set `destination` to the exact backup folder, including its final folder name. Set `source_subfolder` to a folder inside OneDrive, or leave it blank for the whole synced tree. For example:

```json
{
  "onedrive_root": "",
  "source_subfolder": "",
  "destination": "/Volumes/Backup/OneDrive-backup",
  "exclude_top_level": ["Shared Files"]
}
```

Replace the example destination with your own local or external-drive folder outside OneDrive. `Shared Files` is excluded from the copy by default; use `[]` if you want it included. You can leave `destination` blank for monitoring only.

### Start OneDrive’s full download, then monitor

1. Open OneDrive’s cloud menu → **Settings → Sync & Back up → Advanced → Download All Files**. Alternatively, select the folders you need in Finder and choose **Always keep on this device**.
2. Double-click **Start Monitor.command** in the app folder. Keep its Terminal window open; the dashboard opens locally and refreshes automatically. You can start monitoring while OneDrive is still downloading.
3. Watch the separate measurements for **visible files, matching cache content, materialisation and backup-copy progress**. The dashboard shows where progress is happening and where files remain unresolved. It observes OneDrive; it does not change its download queue.

**You may not need the full apparent download size again as free space.** If hundreds of GB of System Data are already cached OneDrive content, File Provider may materialise those existing bytes locally. System Data alone does not establish this; the dashboard helps distinguish the states. Uncached files still need downloading, and an independent backup needs destination space.

### Plan and run your backup

1. Connect the destination drive, if using one. Stop any other copy writing into the same destination.
2. Double-click **Plan Copy.command**. Review the file count, total size, exclusions and scan errors; the detailed plan is saved in `.runtime/copier/plan.json`. Planning does not copy destination files.
3. Double-click **Start Copy.command**. The copier reads regular files through OneDrive, keeps their relative folder structure and verifies copied content. Files still needing OneDrive access can wait on File Provider; review any failures and rerun after they become available.
4. Follow progress in the dashboard. To pause copying, press **Ctrl-C** in the copy Terminal. Rerun **Start Copy.command** to resume; retain `.runtime/` and the tool’s `.part` files.
5. Review failures and verification before treating the backup as complete. Empty folders and unsupported symlinks are not included; see the behaviour and limits below.

To use Terminal instead, open it in the app folder. Run the monitor in one window and the plan/copy commands in another:

```sh
python3 onedrive_pal.py monitor
python3 onedrive_pal.py plan
python3 onedrive_pal.py copy --run
python3 onedrive_pal.py status
```

## 4. Copy behaviour and limits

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
