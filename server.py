#!/usr/bin/env python3
"""A read-only OneDrive availability monitor. Standard library; loopback only."""
from __future__ import annotations

import argparse
import collections
import atexit
import json
import hashlib
import mimetypes
import os
from pathlib import Path
import shutil
import signal
import selectors
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from materialisation import MaterialisationTracker
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parent
DEFAULT_ROOT = None
DATALESS = 0x40000000  # Darwin SF_DATALESS: file contents are not fully resident.
WINDOW_SECONDS = 300
STALLED_SECONDS = 120
DIRECTORY_TIMEOUT = 5
METADATA_WORKERS = []


def list_metadata(folder):
    result, errors = [], []
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                result.append((entry.name, entry.stat(follow_symlinks=False)))
            except FileNotFoundError:
                pass  # Files can disappear during a live OneDrive cleanup.
            except OSError as exc:
                errors.append(dict(path=str(folder / entry.name), error=str(exc)))
    return result, errors


def metadata_worker():
    for line in sys.stdin:
        try:
            folder = Path(json.loads(line))
            entries, errors = list_metadata(folder)
            names = ('st_mode', 'st_size', 'st_flags', 'st_mtime_ns', 'st_ino', 'st_dev', 'st_blocks', 'st_ctime_ns')
            payload = dict(entries=[(name, [getattr(info, key, 0) for key in names]) for name, info in entries], errors=errors)
        except OSError as exc:
            payload = dict(error=str(exc))
        print(json.dumps(payload, separators=(',', ':')), flush=True)


def new_metadata_worker():
    process = subprocess.Popen([sys.executable, str(APP / 'server.py'), '--metadata-worker'],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, bufsize=1)
    return dict(process=process, job=None)


def close_metadata_workers():
    for worker in METADATA_WORKERS:
        process = worker['process']
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            pass
        for stream in (process.stdin, process.stdout):
            if stream:
                stream.close()
    METADATA_WORKERS.clear()


atexit.register(close_metadata_workers)


def empty_group(path: str) -> dict:
    return dict(path=path, files=0, directories=0, symlinks=0, total_bytes=0,
                available_files=0, available_bytes=0, online_files=0,
                remaining_bytes=0, allocated_bytes=0, small_files=0)


def scan_tree(root: Path, depth=3, progress=None):
    """Bounded directory metadata reads keep a slow provider folder from blocking all progress."""
    groups = {'': empty_group('')}
    records, errors = {}, []
    error_count = 0
    stack = [(root, (), ('',))]
    pruned = set()
    if not METADATA_WORKERS:
        METADATA_WORKERS.extend(new_metadata_worker() for _ in range(4))
    while stack or any(worker['job'] for worker in METADATA_WORKERS):
        for worker in METADATA_WORKERS:
            if not stack or worker['job']:
                continue
            folder, parts, ancestors = stack.pop()
            if any(parts[:len(prefix)] == prefix for prefix in pruned):
                continue
            worker['job'] = (folder, parts, ancestors, time.monotonic())
            worker['process'].stdin.write(json.dumps(str(folder)) + '\n')
            worker['process'].stdin.flush()
        if progress:
            progress(groups['']['files'], len(stack) + sum(bool(w['job']) for w in METADATA_WORKERS))
        with selectors.DefaultSelector() as selector:
            for worker in METADATA_WORKERS:
                if worker['job']:
                    selector.register(worker['process'].stdout, selectors.EVENT_READ)
            ready = {key.fileobj for key, _ in selector.select(.1)}
        for index, worker in enumerate(list(METADATA_WORKERS)):
            if not worker['job']:
                continue
            folder, parts, ancestors, submitted = worker['job']
            process = worker['process']
            if process.stdout not in ready and time.monotonic() - submitted <= DIRECTORY_TIMEOUT:
                continue
            worker['job'] = None
            if process.stdout not in ready:
                process.kill()
                process.wait()
                process.stdin.close()
                process.stdout.close()
                METADATA_WORKERS[index] = new_metadata_worker()
                prefix = parts
                # A pending environment deletion can leave thousands of stale
                # provider descendants. One timeout marks that environment busy
                # for this scan, rather than retrying each package separately.
                for offset, name in enumerate(parts):
                    if name in {'.venv', '.venv312', '.lutvenv', '.visual-venv', 'py310'}:
                        prefix = parts[:offset+1]
                        break
                if prefix not in pruned:
                    error_count += 1
                    if len(errors) < 12:
                        errors.append(dict(path='/'.join(prefix) or '.', error='Metadata took over 5 seconds; this busy folder is omitted and will be retried next scan.'))
                    pruned.add(prefix)
                continue
            try:
                payload = json.loads(process.stdout.readline())
                if 'error' in payload:
                    raise OSError(payload['error'])
                entry_errors = payload['errors']
                names = ('st_mode', 'st_size', 'st_flags', 'st_mtime_ns', 'st_ino', 'st_dev', 'st_blocks', 'st_ctime_ns')
                entries = [(name, SimpleNamespace(**dict(zip(names, values)))) for name, values in payload['entries']]
                error_count += len(entry_errors)
                errors.extend(entry_errors[:max(0, 12-len(errors))])
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as exc:
                error_count += 1
                if len(errors) < 12:
                    errors.append(dict(path='/'.join(parts) or '.', error=str(exc)))
                continue
            for entry_name, info in entries:
                relative = parts + (entry_name,)
                path = '/'.join(relative)
                if stat.S_ISLNK(info.st_mode):
                    for ancestor in ancestors:
                        groups[ancestor]['symlinks'] += 1
                elif stat.S_ISDIR(info.st_mode):
                    for ancestor in ancestors:
                        groups[ancestor]['directories'] += 1
                    children = ancestors
                    if len(relative) <= depth:
                        groups[path] = empty_group(path)
                        children = ancestors + (path,)
                    stack.append((folder / entry_name, relative, children))
                elif stat.S_ISREG(info.st_mode):
                    offline = bool(getattr(info, 'st_flags', 0) & DATALESS)
                    size = info.st_size
                    identity = (info.st_dev, info.st_ino, size, info.st_mtime_ns)
                    records[path] = (size, offline, identity, info.st_blocks * 512, info.st_ctime_ns / 1e9)
                    for ancestor in ancestors:
                        group = groups[ancestor]
                        group['files'] += 1
                        group['total_bytes'] += size
                        group['allocated_bytes'] += info.st_blocks * 512
                        group['small_files'] += size < 65536
                        if offline:
                            group['online_files'] += 1
                            group['remaining_bytes'] += size
                        else:
                            group['available_files'] += 1
                            group['available_bytes'] += size
    return groups, records, errors, error_count


def discover_cache_roots(root):
    """Find only this account's mirror, for either Microsoft distribution."""
    normalize = lambda text: ''.join(character.lower() for character in text if character.isalnum())
    account = normalize(root.name)
    result = []
    for suite in ('UBF8T346G9.OneDriveSyncClientSuite', 'UBF8T346G9.OneDriveStandaloneSuite'):
        parent = Path.home() / 'Library' / 'Group Containers' / suite
        if not parent.is_dir():
            continue
        for container in parent.iterdir():
            if container.name.endswith('.noindex') and container.is_dir() and not container.is_symlink():
                for candidate in container.iterdir():
                    if normalize(candidate.name) == account and candidate.is_dir() and not candidate.is_symlink():
                        result.append(candidate)
    return result


def local_bytes(record):
    return record[5] if len(record) > 5 else (0 if record[1] else record[0])


def source_time_matches(left, right):
    # OneDrive's cache can preserve modification time only to whole seconds.
    return left == right or ((left % 1_000_000_000 == 0 or right % 1_000_000_000 == 0)
                             and left // 1_000_000_000 == right // 1_000_000_000)


def staging_files(roots):
    files = {}
    for root in roots:
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode) and entry.name.endswith(('.temp', '.tmp')):
                        files[entry.path] = dict(bytes=min(info.st_size, info.st_blocks * 512),
                                                allocated_bytes=info.st_blocks * 512,
                                                identity=(info.st_dev, info.st_ino), modified=info.st_mtime)
        except OSError:
            continue
    return files


def group_ancestors(path, groups, depth):
    result = ['']
    parts = path.split('/')
    for index in range(1, min(len(parts), depth + 1)):
        parent = '/'.join(parts[:index])
        if parent in groups:
            result.append(parent)
    return result


def apply_cache_metadata(groups, records, cache_maps, depth=3):
    """Merge matching local copies by path/version, never by summing replicas.

    A cache file can have its complete logical size while still sparse, so
    existence or SF_DATALESS alone is insufficient there. Allocated blocks
    provide a conservative estimate, capped at logical size. This is local
    content accounting, not a network-byte or integrity measurement.
    """
    for group in groups.values():
        group.update(visible_available_bytes=group['available_bytes'], cache_bytes=0,
                     cache_files=0, partial_files=0)
    merged = {}
    for path, original in records.items():
        size, offline, identity = original[:3]
        observed = 0 if offline else size
        contribution, cache_time = 0, 0
        if offline:
            for cache in cache_maps:
                candidate = cache.get(path)
                if not candidate or candidate[0] != size or not source_time_matches(candidate[2][3], identity[3]) or candidate[1]:
                    continue
                allocated = min(size, max(0, candidate[3]))
                if allocated > contribution:
                    contribution = allocated
                    cache_time = candidate[4]
            observed = contribution
        full = not offline or (size > 0 and observed >= size)
        source = 'visible' if not offline else 'cache' if full else 'partial_cache' if observed else 'online'
        allocated = original[3] if len(original) > 3 else 0
        modified = original[4] if len(original) > 4 else 0
        merged[path] = (size, not full, identity, allocated, modified, observed, contribution, source, cache_time)
        for parent in group_ancestors(path, groups, depth):
            group = groups[parent]
            group['cache_bytes'] += contribution
            group['cache_files'] += contribution > 0
            if offline and contribution:
                group['available_bytes'] += contribution
                group['remaining_bytes'] -= contribution
                if full:
                    group['available_files'] += 1
                    group['online_files'] -= 1
                else:
                    group['partial_files'] += 1
    return merged


def transition_totals(previous, current, group_paths, depth=3):
    """Track local-byte gains, including cache growth and provider inode swaps."""
    completed = collections.Counter()
    changed = dict(added=0, removed=len(previous.keys() - current.keys()), changed=0,
                   evicted=0, completed_files=0)
    recent = []
    for path, record in current.items():
        size, offline, identity = record[:3]
        old = previous.get(path)
        if old is None:
            changed['added'] += 1
            continue
        # File Provider can replace an inode during hydration. Content path,
        # logical size and source modification time define the observed version.
        if old[0] != size or not source_time_matches(old[2][3], identity[3]):
            changed['changed'] += 1
            continue
        gain = max(0, local_bytes(record) - local_bytes(old))
        if gain:
            finished = old[1] and not offline
            changed['completed_files'] += bool(finished)
            recent.append(dict(path=path, bytes=size if finished else gain,
                               kind='completed' if finished else 'partial',
                               source=record[7] if len(record) > 7 else 'visible'))
            for parent in group_ancestors(path, group_paths, depth):
                completed[parent] += gain
        elif local_bytes(record) < local_bytes(old):
            changed['evicted'] += 1
    return completed, changed, recent


def rate_and_eta(samples, path, remaining, now, interval):
    """Time-weighted completed-file rate, independent of removals/additions."""
    if remaining <= 0:
        return dict(rate_bytes_per_second=0, eta_seconds=0, eta_reason='complete', observation_seconds=0)
    usable = [sample for sample in samples
              if sample['end'] >= now - WINDOW_SECONDS and sample['end'] <= now]
    elapsed = sum(sample['end'] - max(sample['start'], now - WINDOW_SECONDS) for sample in usable)
    completed = sum(sample['completed'].get(path, 0) *
                    (sample['end'] - max(sample['start'], now - WINDOW_SECONDS)) /
                    max(.001, sample['end'] - sample['start']) for sample in usable)
    latest_progress = max((sample['end'] for sample in usable if sample['completed'].get(path, 0) > 0), default=0)
    rate = completed / elapsed if elapsed else 0
    if elapsed < max(20, interval * 1.5):
        reason = 'learning'
    elif not latest_progress or now - latest_progress > max(STALLED_SECONDS, interval * 3):
        reason = 'no_recent_progress'
    elif rate <= 0:
        reason = 'learning'
    else:
        reason = 'observed'
    return dict(rate_bytes_per_second=rate if reason == 'observed' else 0,
                eta_seconds=remaining / rate if reason == 'observed' else None,
                eta_reason=reason, observation_seconds=round(elapsed))


class Monitor:
    def __init__(self, root, interval=15, depth=3, persist=True, file_mode=False, focus=""):
        self.root, self.interval, self.depth = root, interval, max(depth,len(Path(focus).parts))
        self.focus = focus
        self.persist = persist
        self.file_mode = file_mode
        self.started_at = time.time()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.trigger = threading.Event()
        self.records = None
        self.previous_time = None
        self.samples = collections.deque()
        self.history = collections.deque(maxlen=1440)
        self.recent = collections.deque(maxlen=50)
        self.cache_roots = discover_cache_roots(root)
        self.staging_roots = [path for path in (
            Path.home() / 'Library/Containers/com.microsoft.OneDrive-mac/Data/Library/Application Support/OneDrive/tmp',
            Path.home() / 'Library/Application Support/OneDrive/tmp') if path.is_dir()]
        self.staging_previous = None
        self.staging_time = None
        self.staging_samples = collections.deque()
        self.staging_lock = threading.Lock()
        self.snapshot = None
        self.scanning = False
        self.scanned_files = 0
        self.pending_directories = 0
        self.last_error = None
        self.copy_tracker = None
        self.materialisation_tracker = MaterialisationTracker()

    def progress(self, files, pending):
        with self.lock:
            self.scanned_files, self.pending_directories = files, pending

    def publish_file_state(self):
        # External local scripts can be refreshed from file:// without fetch,
        # a socket, remote hosting, or browser permission changes.
        target = APP / 'live-state-v3.js'
        temporary = APP / f'live-state-v3-{threading.get_ident()}.tmp'
        payload = self.state()
        payload['mode'] = 'file'
        temporary.write_text('window.OneDriveMonitorState = ' + json.dumps(payload, separators=(',', ':'), allow_nan=False) + ';\n')
        temporary.replace(target)

    def scan_once(self):
        started = time.monotonic()
        with self.lock:
            self.scanning, self.scanned_files = True, 0
        try:
            groups, records, errors, error_count = scan_tree(self.root, self.depth, self.progress)
            cache_maps = []
            for cache_root in self.cache_roots:
                _, cache_records, cache_errors, cache_error_count = scan_tree(cache_root, self.depth, self.progress)
                cache_maps.append(cache_records)
                error_count += cache_error_count
                errors.extend(cache_errors[:max(0, 12-len(errors))])
            records = apply_cache_metadata(groups, records, cache_maps, self.depth)
            now = time.time()
            previous = self.records
            completed, changes, recent = ({}, dict(added=0, removed=0, changed=0, evicted=0, completed_files=0), [])
            if previous is not None:
                completed, changes, recent = transition_totals(previous, records, groups, self.depth)
                self.samples.append(dict(start=self.previous_time, end=now, completed=dict(completed)))
                while self.samples and self.samples[0]['end'] < now - WINDOW_SECONDS:
                    self.samples.popleft()
                for record in recent[-50:]:
                    self.recent.appendleft(dict(**record, at=now))
            else:
                # Recover missed cached content without inventing historical
                # transfer times or counting it toward the new session's rate.
                discovered = sorted(((path, record) for path, record in records.items() if record[6] > 0),
                                    key=lambda item: item[1][8], reverse=True)
                for path, record in reversed(discovered[:50]):
                    self.recent.appendleft(dict(path=path, bytes=record[5], at=now,
                                                kind='cache_discovered', source=record[7],
                                                cache_updated_at=record[8]))
            for path, group in groups.items():
                group.update(rate_and_eta(self.samples, path, group['remaining_bytes'], now, self.interval))
                affected = any(error['path'] == '.' or not path or error['path'] == path or error['path'].startswith(path + '/') for error in errors)
                group['incomplete'] = bool(error_count and affected)
                if group['incomplete'] and not group['remaining_bytes']:
                    group.update(eta_seconds=None, eta_reason='incomplete_scan', rate_bytes_per_second=0)
                group['progress_percent'] = (100 * group['available_bytes'] / group['total_bytes']
                                             if group['total_bytes'] else (100 if group['files'] else 0))
            materialisation = self.materialisation_tracker.update(previous, records, now, groups, error_count)
            disk = shutil.disk_usage(self.root)
            history = dict(at=now, groups={path: {key: g[key] for key in
                ('available_bytes', 'visible_available_bytes', 'cache_bytes', 'remaining_bytes', 'total_bytes', 'online_files', 'rate_bytes_per_second')}
                for path, g in groups.items() if path in ('', self.focus)})
            self.history.append(history)
            snapshot = dict(scanned_at=now, measurement_version=2,
                            cache_roots=[str(path) for path in self.cache_roots],
                            scan_seconds=round(time.monotonic() - started, 2),
                            materialisation=materialisation, groups=groups, disk=dict(total=disk.total, used=disk.used, free=disk.free),
                            errors=errors, error_count=error_count, changes=changes,
                            recent=list(self.recent), history=list(self.history))
            self.records, self.previous_time = records, now
            with self.lock:
                self.snapshot, self.last_error = snapshot, None
            if self.persist:
                try:
                    runtime = APP / '.runtime'
                    runtime.mkdir(exist_ok=True)
                    temporary = runtime / 'latest.tmp'
                    temporary.write_text(json.dumps(snapshot, separators=(',', ':')))
                    temporary.replace(runtime / 'latest.json')
                except OSError:
                    pass  # Monitoring continues even if saving the local snapshot fails.
            print(f"Scan: {groups['']['files']:,} files; {groups['']['online_files']:,} online-only; "
                  f"{groups['']['remaining_bytes'] / 1024**3:.2f} GiB remaining; "
                  f"{groups['']['cache_bytes'] / 1024**3:.2f} GiB recovered from cache; "
                  f"{snapshot['scan_seconds']:.2f}s; {error_count} errors", flush=True)
        except Exception as exc:
            with self.lock:
                self.last_error = str(exc)
            print('Scan error: ' + str(exc), flush=True)
        finally:
            with self.lock:
                self.scanning = False

    def run(self):
        while not self.stop.is_set():
            self.trigger.clear()
            self.scan_once()
            if self.file_mode:
                self.publish_file_state()
            # A completed scan is followed by an idle interval; scans never overlap.
            self.trigger.wait(self.interval)

    def state(self):
        with self.staging_lock:
            current_time = time.time()
            current = staging_files(self.staging_roots)
            growth = 0
            if self.staging_previous is not None:
                for path, record in current.items():
                    previous = self.staging_previous.get(path)
                    if previous and previous['identity'] == record['identity']:
                        growth += max(0, record['bytes'] - previous['bytes'])
                    else:
                        growth += record['bytes']
                elapsed = current_time - self.staging_time
                if elapsed > .2:
                    self.staging_samples.append((current_time, elapsed, growth))
            self.staging_previous, self.staging_time = current, current_time
            while self.staging_samples and self.staging_samples[0][0] < current_time - 30:
                self.staging_samples.popleft()
            seconds = sum(sample[1] for sample in self.staging_samples)
            staging = dict(bytes=sum(record['bytes'] for record in current.values()), files=len(current),
                           rate_bytes_per_second=sum(sample[2] for sample in self.staging_samples) / seconds if seconds else 0,
                           sampled_at=current_time, scope='OneDrive app staging; destination folders are not reliably identifiable',
                           items=[dict(id=hashlib.sha256(path.encode()).hexdigest()[:8], **{key:value for key,value in record.items() if key!='identity'})
                                  for path,record in sorted(current.items(),key=lambda item:item[1]['bytes'],reverse=True)[:12]])
        with self.lock:
            result = dict(root=str(self.root), started_at=self.started_at,
                          now=time.time(), interval_seconds=self.interval,
                          scanning=self.scanning, scanning_files=self.scanned_files,
                          pending_directories=self.pending_directories,
                          last_error=self.last_error, snapshot=self.snapshot,
                          mode='file' if self.file_mode else 'server',
                          pid=os.getpid(), focus=self.focus,
                          staging=staging, copying=self.copy_tracker.state() if self.copy_tracker else None,
                          measurement='Visible file metadata plus matching OneDrive local-cache allocation; not network telemetry.')
        return result


def make_handler(monitor):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def allowed(self):
            return self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}

        def respond(self, status, body, content_type='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if not self.allowed():
                return self.respond(403, b'{"error":"Local access only"}')
            path = urlsplit(self.path).path
            if path == '/api/state':
                return self.respond(200, json.dumps(monitor.state(), separators=(',', ':'), allow_nan=False).encode())
            files = {'/': 'index.html', '/index.html': 'index.html', '/app.js': 'app.js', '/styles.css': 'styles.css', '/copier-state.js': 'copier-state.js', '/copy-progress.js': 'copy-progress.js'}
            if path not in files:
                return self.respond(404, b'{"error":"Not found"}')
            file = APP / files[path]
            try:
                self.respond(200, file.read_bytes(), (mimetypes.guess_type(file.name)[0] or 'text/plain') + '; charset=utf-8')
            except OSError:
                self.respond(404, b'{"error":"Not found"}')

        def do_POST(self):
            origin = self.headers.get('Origin')
            if not self.allowed() or origin not in {f'http://127.0.0.1:{self.server.server_port}', f'http://localhost:{self.server.server_port}'}:
                return self.respond(403, b'{"error":"Local origin required"}')
            if urlsplit(self.path).path != '/api/scan':
                return self.respond(404, b'{"error":"Not found"}')
            if not monitor.scanning:
                monitor.trigger.set()
            self.respond(202, b'{"accepted":true}')
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--interval', type=float, default=15)
    parser.add_argument('--open', action='store_true', help='Open the dashboard in your default browser')
    parser.add_argument('--file-mode', action='store_true', help='Use a local HTML file and live state file, without opening a port')
    parser.add_argument('--focus', default='', help='Relative OneDrive folder to highlight and monitor for copying')
    parser.add_argument('--copy-destination', type=Path)
    parser.add_argument('--cache-root', type=Path, action='append', help='Override discovered cache roots')
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error('OneDrive root does not exist: ' + str(args.root))
    if args.interval < 5:
        parser.error('The scan interval must be at least 5 seconds')
    monitor = Monitor(args.root.resolve(), args.interval, focus=args.focus)
    from copy_tracker import CopyTracker
    if args.cache_root is not None:
        monitor.cache_roots = [path.expanduser().resolve() for path in args.cache_root if path.expanduser().is_dir()]
    monitor.copy_tracker = CopyTracker(monitor, source_relative=args.focus, destination=args.copy_destination)
    threading.Thread(target=monitor.copy_tracker.run, daemon=True, name="external-copy-monitor").start()
    def run_file_mode():
        monitor.file_mode = True
        page = (APP / 'index.html').as_uri()
        print('OneDrive Monitor (file mode): ' + page, flush=True)
        print('No server or network connection. Keep this process running for live updates.', flush=True)
        monitor.publish_file_state()
        def heartbeat():
            while not monitor.stop.wait(2):
                try:
                    monitor.publish_file_state()
                except OSError:
                    pass
        threading.Thread(target=heartbeat, daemon=True, name='live-snapshot').start()
        if args.open:
            import webbrowser
            webbrowser.open(page)
        def stop_file_mode(*_):
            monitor.stop.set()
            monitor.trigger.set()
            raise KeyboardInterrupt
        signal.signal(signal.SIGINT, stop_file_mode)
        signal.signal(signal.SIGTERM, stop_file_mode)
        try:
            monitor.run()
        except KeyboardInterrupt:
            pass
        finally:
            close_metadata_workers()
    if args.file_mode:
        return run_file_mode()
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(monitor))
    except PermissionError:
        print('Loopback sockets are unavailable; using the fully local file mode.', flush=True)
        return run_file_mode()
    except OSError as exc:
        parser.error(str(exc) + '; try a different --port')
    server.daemon_threads = True
    threading.Thread(target=monitor.run, name='metadata-scan', daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}'
    print('OneDrive Monitor: ' + url, flush=True)
    print('Read-only metadata scans. Keep this process running for live updates.', flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(url)
    def shutdown(*_):
        monitor.stop.set()
        monitor.trigger.set()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    try:
        server.serve_forever(poll_interval=.5)
    finally:
        monitor.stop.set()
        monitor.trigger.set()
        server.server_close()


if __name__ == '__main__':
    if '--metadata-worker' in sys.argv:
        metadata_worker()
    else:
        main()
