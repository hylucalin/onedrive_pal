"""Read-only destination metadata sampling; never opens source or target contents."""
from pathlib import Path
import collections
import os
import hashlib
import subprocess
import stat
import threading
import time



def measure_destination(destination, expected):
    present = full = files = directories = errors = 0
    matched = {}
    stack = [destination]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name.startswith('._') or entry.name == '.DS_Store':
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode):
                            directories += 1
                            stack.append(Path(entry.path))
                        elif stat.S_ISREG(info.st_mode):
                            files += 1
                            relative = str(Path(entry.path).relative_to(destination))
                            size = expected.get(relative)
                            if size is not None:
                                allocated = min(size, info.st_size, info.st_blocks * 512)
                                present += allocated
                                full += info.st_size == size and allocated >= size
                                matched[relative] = allocated
                    except OSError:
                        errors += 1
        except OSError:
            errors += 1
    return dict(present_bytes=present, full_size_files=full, destination_files=files,
                directories=directories, errors=errors), matched


def source_readiness(records, prefix):
    selected = {path[len(prefix):]: record for path, record in records.items() if path.startswith(prefix)}
    visible = sum(record[0] for record in selected.values() if len(record) > 7 and record[7] == 'visible')
    total = sum(record[0] for record in selected.values())
    cached = sum(record[6] for record in selected.values() if len(record) > 6)
    visible_files = sum(len(record) > 7 and record[7] == 'visible' for record in selected.values())
    return dict(total_bytes=total, visible_bytes=visible, cache_only_bytes=cached,
                visible_files=visible_files, total_files=len(selected),
                progress_percent=100 * visible / total if total else 0)


def finder_copy_markers(destination):
    """Private marker presence is a hint of an unfinished copy, not a running process."""
    try:
        result = subprocess.run(['/usr/bin/xattr', str(destination)], capture_output=True, timeout=2)
        if result.returncode:
            return dict(available=False)
        names = result.stdout.decode('utf-8', errors='replace').splitlines()
        checkpoint = None
        if 'com.apple.finder.copy.checkpoint#N' in names:
            result = subprocess.run(['/usr/bin/xattr', '-px', 'com.apple.finder.copy.checkpoint#N', str(destination)], capture_output=True, timeout=2)
            if not result.returncode:
                checkpoint = hashlib.sha256(result.stdout).hexdigest()
        return dict(available=True, resumable='com.apple.metadata:kMDItemResumableCopy' in names,
                    checkpoint=checkpoint)
    except (OSError, subprocess.TimeoutExpired):
        return dict(available=False)


class CopyTracker:
    def __init__(self, monitor, source_relative="", destination=None):
        self.monitor = monitor
        self.project = source_relative.strip("/")
        self.destination = destination
        from settings import required_mount
        self.require_mount = required_mount(destination) if destination else None
        self.lock = threading.Lock()
        self.value = dict(status='Waiting for source inventory', sampled_at=None)
        self.previous = None
        self.previous_time = None
        self.samples = collections.deque()
        self.last_growth = None
        self.previous_source = None
        self.source_last_growth = None
        self.previous_checkpoint = None
        self.checkpoint_changed_at = None

    def state(self):
        with self.lock:
            return dict(self.value)

    def run(self):
        while not self.monitor.stop.is_set():
            started = time.time()
            try:
                records = self.monitor.records
                if records is not None:
                    prefix = self.project + '/' if self.project else ''
                    expected = {path[len(prefix):]: record[0] for path, record in records.items() if path.startswith(prefix)}
                    ready = source_readiness(records, prefix)
                    ready["sampled_at"] = self.monitor.previous_time
                    self.sample(expected, ready)
            except Exception as exc:
                with self.lock:
                    self.value.update(status='Copy scan unavailable', error=str(exc))
            self.monitor.stop.wait(max(1, 3 - (time.time() - started)))

    def sample(self, expected, readiness=None):
        destination = self.destination
        if destination is None:
            with self.lock:
                self.value = dict(status="No copy destination configured", sampled_at=time.time())
            return
        if self.require_mount and not self.require_mount.is_mount():
            with self.lock:
                self.value = dict(status='External drive disconnected', sampled_at=time.time(), destination=str(destination))
            self.previous = self.previous_time = None
            self.samples.clear()
            self.last_growth = None
            return
        scan_started = time.time()
        result, current = measure_destination(destination, expected)
        now = time.time()
        markers = finder_copy_markers(destination)
        checkpoint = markers.pop('checkpoint', None)
        if checkpoint and self.previous_checkpoint and checkpoint != self.previous_checkpoint:
            self.checkpoint_changed_at = now
        self.previous_checkpoint = checkpoint
        markers['checkpoint_changed_at'] = self.checkpoint_changed_at
        if readiness:
            if self.previous_source and readiness['visible_bytes'] > self.previous_source['visible_bytes'] and readiness['total_bytes'] == self.previous_source['total_bytes']:
                self.source_last_growth = now
            self.previous_source = dict(readiness)
            readiness['last_growth_at'] = self.source_last_growth
        changes = []
        if self.previous is not None:
            changes = [(name, amount - self.previous.get(name, 0)) for name, amount in current.items() if amount > self.previous.get(name, 0)]
            growth = sum(amount for _, amount in changes)
            self.samples.append((now, now - self.previous_time, growth))
            if growth:
                self.last_growth = now
        self.previous, self.previous_time = current, now
        while self.samples and self.samples[0][0] < now - 30:
            self.samples.popleft()
        seconds = sum(sample[1] for sample in self.samples)
        rate = sum(sample[2] for sample in self.samples) / seconds if seconds else 0
        total = sum(expected.values())
        remaining = max(0, total - result['present_bytes'])
        fresh = self.last_growth is not None and now - self.last_growth < 15
        status = ('Destination metadata scan incomplete' if result['errors'] else
                  'All expected sizes present · unverified' if not remaining and len(expected) == result['full_size_files'] and expected else
                  'Destination data growing' if fresh else
                  'No recent destination growth' if result['present_bytes'] else
                  'No file data yet · preparing or waiting')
        result.update(status=status, sampled_at=now, destination=str(destination), source=self.project,
                      readiness=readiness, finder=markers, total_bytes=total, total_files=len(expected), remaining_bytes=remaining,
                      progress_percent=100 * result['present_bytes'] / total if total else 0,
                      rate_bytes_per_second=rate, last_growth_at=self.last_growth,
                      eta_seconds=remaining / rate if fresh and rate and not result['errors'] else None,
                      scan_seconds=now - scan_started,
                      recent=[dict(path=name, bytes=amount) for name, amount in sorted(changes,key=lambda item:item[1],reverse=True)[:3]])
        with self.lock:
            self.value = result
