#!/usr/bin/env python3
"""Largest-first, content-verified local copy. No source changes or destination deletions."""
import argparse
import concurrent.futures
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import threading
import time

APP = Path(__file__).resolve().parent
CHUNK = 8 * 1024 * 1024


def signature(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError('Expected regular file: ' + str(path))
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def alias_file(path):
    # Finder alias bit in the 32-byte FinderInfo attribute, without opening contents.
    if sys.platform == 'darwin':
        libc = ctypes.CDLL(None, use_errno=True)
        func = libc.getxattr
        func.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        func.restype = ctypes.c_ssize_t
        buffer = ctypes.create_string_buffer(32)
        length = func(os.fsencode(path), b'com.apple.FinderInfo', buffer, 32, 0, 1)
        if length >= 10 and int.from_bytes(buffer.raw[8:10], 'big') & 0x8000:
            return True
    return path.name.endswith(' alias') or path.suffix.lower() == '.alias'


def inventory(source, exclude_top_level=()):
    jobs, skipped, errors, links = [], [], [], []
    def walk_error(error):
        errors.append(dict(path=str(error.filename), error=str(error)))
    for folder, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
        if Path(folder) == source:
            dirs[:] = [name for name in dirs if name not in exclude_top_level]
            files = [name for name in files if name not in exclude_top_level]
        for name in list(dirs):
            p = Path(folder) / name
            if p.is_symlink():
                links.append(dict(path=str(p.relative_to(source)), target=os.readlink(p)))
                dirs.remove(name)
        for name in files:
            path = Path(folder) / name
            relative = str(path.relative_to(source))
            try:
                if path.is_symlink():
                    links.append(dict(path=relative, target=os.readlink(path)))
                elif name == '.DS_Store' or name.startswith('._'):
                    skipped.append(dict(path=relative, reason='Finder view metadata / AppleDouble'))
                elif path.is_file():
                    if alias_file(path):
                        skipped.append(dict(path=relative, reason='Finder alias; original not followed'))
                    else:
                        jobs.append(dict(path=relative, signature=signature(path), size=path.stat().st_size))
                else:
                    skipped.append(dict(path=relative, reason='Unsupported special file'))
            except OSError as error:
                errors.append(dict(path=relative, error=str(error)))
    jobs.sort(key=lambda job: (-job['size'], job['path']))
    return dict(jobs=jobs, skipped=skipped, errors=errors, symlinks=links,
                total_bytes=sum(job['size'] for job in jobs))


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False))
    temporary.replace(path)


class ThreadDatabase:
    """One SQLite connection per worker; transactions never cross threads."""
    def __init__(self, path):
        self.path = path
        self.local = threading.local()
        self.connections = []
        self.guard = threading.Lock()
        self.connection().execute('PRAGMA journal_mode=WAL')

    def connection(self):
        if not hasattr(self.local, 'db'):
            self.local.db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            with self.guard:
                self.connections.append(self.local.db)
        return self.local.db

    def execute(self, *args):
        return self.connection().execute(*args)

    def commit(self):
        self.connection().commit()

    def close(self):
        for connection in self.connections:
            connection.close()


class Copier:
    def __init__(self, source, destination, runtime, require_mount=None, feed_path=None, small_workers=2, small_threshold=1024*1024):
        self.source, self.destination, self.runtime = source, destination, runtime
        self.require_mount = require_mount
        self.feed_path = feed_path or APP / "copier-state.js"
        if source.resolve() == destination.resolve() or source.resolve() in destination.resolve().parents or destination.resolve() in source.resolve().parents:
            raise ValueError('Source and destination must be separate trees')
        runtime.mkdir(parents=True, exist_ok=True)
        import fcntl
        self.lock_file = (runtime / 'copier.lock').open('a')
        fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.db = ThreadDatabase(runtime / 'verified.sqlite')
        self.db.execute('CREATE TABLE IF NOT EXISTS verified(path TEXT PRIMARY KEY, source TEXT, destination TEXT, sha256 TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS partial(path TEXT PRIMARY KEY, source TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS finalising(path TEXT PRIMARY KEY, source TEXT, identity TEXT, sha256 TEXT)')
        self.exclusive_rename_supported = True
        self.event_file = (runtime / 'events.jsonl').open('a', buffering=1)
        self.started = time.time()
        self.guard = threading.Lock()
        self.publish_guard = threading.Lock()
        self.event_guard = threading.Lock()
        self.worker_context = threading.local()
        self.active_workers = {}
        self.small_workers = max(1,min(4,small_workers))
        self.small_threshold = small_threshold
        self.stop = threading.Event()
        self.state = dict(engine_version=3, pid=os.getpid(), source=str(source), destination=str(destination),
                          started_at=self.started, status='running', phase='inventory', current_path='',
                          current_bytes=0, current_total_bytes=0, copied_bytes=0, verified_bytes=0,
                          completed_bytes=0, completed_files=0, failures=0, skipped=0,
                          total_bytes=0, total_files=0, last_progress_at=self.started,
                          log=str(runtime / 'events.jsonl'))

    def mount_check(self):
        if self.stop.is_set():
            raise InterruptedError("Copy paused")
        if self.require_mount is not None and not self.require_mount.is_mount():
            raise OSError('External drive disconnected; copy stopped')

    def publish(self):
        with self.publish_guard:
            self._publish()

    def _publish(self):
        with self.guard:
            value = dict(self.state)
            value["active_files"] = [dict(item) for item in self.active_workers.values()]
        now = time.time()
        elapsed = now - self.started
        value.update(updated_at=now, elapsed_seconds=elapsed,
                     write_rate_bytes_per_second=value['copied_bytes'] / max(1, elapsed),
                     seconds_without_progress=max(0, now-value['last_progress_at']))
        atomic_json(self.runtime / 'state.json', value)
        atomic_json_data = 'window.ManagedCopyState = '+json.dumps(value, ensure_ascii=False, allow_nan=False)+';\n'
        temporary = self.feed_path.with_suffix('.tmp')
        temporary.write_text(atomic_json_data)
        temporary.replace(self.feed_path)

    def reporter(self):
        while not self.stop.wait(1):
            try:
                self.publish()
            except OSError:
                pass

    def update(self, **values):
        with self.guard:
            worker = getattr(self.worker_context, 'path', None)
            if worker in self.active_workers:
                self.active_workers[worker].update(values)
            else:
                self.state.update(values)

    def advance(self, amount, writing=False):
        with self.guard:
            worker = getattr(self.worker_context, 'path', None)
            target = self.active_workers.get(worker, self.state)
            target['current_bytes'] += amount
            self.state['last_progress_at'] = time.time()
            if writing:
                self.state['copied_bytes'] += amount

    def event(self, kind, path='', **values):
        record = dict(at=time.time(), event=kind, path=path, **values)
        with self.event_guard:
            self.event_file.write(json.dumps(record, ensure_ascii=False)+'\n')
            if kind in ('failed','inventory_error','symlink_failed'):
                with (self.runtime / 'failures.jsonl').open('a') as failure_log:
                    failure_log.write(json.dumps(record, ensure_ascii=False)+'\n')
        if kind in ('failed','inventory_error','symlink_failed'):
            print(kind.upper(),path,values.get('error',''),flush=True)

    def safe_destination(self, relative):
        path = self.destination / relative
        # Refuse to follow symlinks, including in the mount and parent chain.
        for candidate in [path, *path.parents]:
            if candidate.is_symlink():
                raise ValueError('Destination symlink refused: '+str(candidate))
        return path

    def checksum(self, path, size):
        self.update(current_bytes=0, current_total_bytes=size)
        result = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(CHUNK), b''):
                result.update(block)
                self.advance(len(block))
        return result.hexdigest()

    def remember(self, job, destination, digest):
        self.db.execute('INSERT OR REPLACE INTO verified VALUES (?,?,?,?)',
                        (job['path'], json.dumps(job['signature']), json.dumps(signature(destination)), digest))
        self.db.execute('DELETE FROM partial WHERE path=?',(job['path'],))
        self.db.execute('DELETE FROM finalising WHERE path=?',(job['path'],))
        self.db.commit()

    def partial_path(self, job, destination):
        token = hashlib.sha256(job['path'].encode()).hexdigest()[:20]
        return destination.parent / ('.codex-copy-'+token+'.part')

    def stream_commit(self, job, partial, destination, expected_hash):
        """Portable no-overwrite commit; retained full partial is the recovery source."""
        self.mount_check()
        saved = self.db.execute('SELECT source,identity,sha256 FROM finalising WHERE path=?',(job['path'],)).fetchone()
        if destination.exists():
            if not saved or json.loads(saved[0]) != job['signature'] or saved[2] != expected_hash or signature(destination)[:2] != json.loads(saved[1]):
                raise ValueError('Destination conflict during portable commit; existing file retained')
            writer = destination.open('r+b')
        else:
            writer = destination.open('xb')
            identity = signature(destination)[:2]
            self.db.execute('INSERT OR REPLACE INTO finalising VALUES (?,?,?,?)',
                            (job['path'],json.dumps(job['signature']),json.dumps(identity),expected_hash))
            self.db.commit()
        with writer:
            offset = os.fstat(writer.fileno()).st_size
            if offset > job['size']:
                raise ValueError('Finalising destination exceeds source size')
            self.update(phase='checking portable commit prefix',current_bytes=0,current_total_bytes=job['size'])
            with partial.open('rb') as reader:
                remaining = offset
                while remaining:
                    block = reader.read(min(CHUNK,remaining))
                    if not block or writer.read(len(block)) != block:
                        raise ValueError('Finalising destination prefix mismatch; retained for review')
                    remaining -= len(block);self.advance(len(block))
                self.update(phase='committing verified data on exFAT',current_bytes=offset)
                while True:
                    self.mount_check()
                    block = reader.read(CHUNK)
                    if not block:break
                    writer.write(block);self.advance(len(block),writing=True)
                writer.flush();os.fsync(writer.fileno())
        self.update(phase='verifying committed destination')
        if self.checksum(destination,job['size']) != expected_hash:
            raise ValueError('Portable commit checksum mismatch; original partial retained')
        if signature(self.source/job['path']) != job['signature']:
            raise ValueError('Source changed during commit; both copies retained for review')
        os.utime(destination,ns=(time.time_ns(),job['signature'][3]))
        self.remember(job,destination,expected_hash)
        partial.unlink()
        self.event('portable_commit_verified',job['path'],bytes=job['size'],sha256=expected_hash)

    def commit(self, job, partial, destination, expected_hash):
        self.update(phase='committing verified file')
        if sys.platform == 'darwin' and self.exclusive_rename_supported:
            libc=ctypes.CDLL(None,use_errno=True)
            rename=libc.renamex_np
            rename.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            if rename(os.fsencode(partial),os.fsencode(destination),4) == 0:
                self.remember(job,destination,expected_hash)
                return
            number=ctypes.get_errno()
            if number not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
                raise OSError(number,os.strerror(number))
            self.exclusive_rename_supported=False
            self.event('portable_commit_enabled',job['path'],reason='Filesystem does not support exclusive rename')
        elif sys.platform != 'darwin':
            try:
                os.link(partial,destination);partial.unlink()
                self.remember(job,destination,expected_hash)
                return
            except OSError as error:
                if error.errno not in (errno.ENOTSUP,errno.EOPNOTSUPP,errno.EPERM):raise
        self.stream_commit(job,partial,destination,expected_hash)

    def transfer(self, job):
        self.mount_check()
        relative = job['path']
        source = self.source / relative
        destination = self.safe_destination(relative)
        if signature(source) != job['signature']:
            raise ValueError('Source changed after inventory; retry next run')
        row = self.db.execute('SELECT source,destination,sha256 FROM verified WHERE path=?',(relative,)).fetchone()
        if destination.exists():
            recovery = self.db.execute('SELECT source,identity,sha256 FROM finalising WHERE path=?',(relative,)).fetchone()
            if recovery and json.loads(recovery[0]) == job['signature']:
                partial = self.partial_path(job,destination)
                self.update(phase='checking retained verified partial')
                if not partial.is_file() or partial.is_symlink() or self.checksum(partial,job['size']) != recovery[2]:
                    raise ValueError('Retained partial missing or changed; no automatic recovery')
                self.stream_commit(job,partial,destination,recovery[2])
                return
            destination_signature = signature(destination)
            if row and json.loads(row[0]) == job['signature'] and json.loads(row[1]) == destination_signature:
                self.event('previously_verified',relative)
                return
            if destination_signature[2] != job['size']:
                raise ValueError('Existing destination has a different size; retained unchanged for review')
            self.update(phase='reading source for checksum')
            source_hash = self.checksum(source,job['size'])
            self.update(phase='verifying existing destination')
            destination_hash = self.checksum(destination,job['size'])
            if signature(source) != job['signature'] or signature(destination) != destination_signature:
                raise ValueError('Source/destination changed during verification; check Finder is stopped')
            if source_hash != destination_hash:
                raise ValueError('Existing destination checksum mismatch; retained unchanged for review')
            self.remember(job,destination,source_hash)
            with self.guard:
                self.state['verified_bytes'] += job['size']
            self.event('verified_existing',relative,bytes=job['size'],sha256=source_hash)
            return
        self.mount_check()
        destination.parent.mkdir(parents=True,exist_ok=True)
        self.safe_destination(relative)
        token = hashlib.sha256(relative.encode()).hexdigest()[:20]
        partial = destination.parent / ('.codex-copy-'+token+'.part')
        saved = self.db.execute('SELECT source FROM partial WHERE path=?',(relative,)).fetchone()
        if partial.exists():
            if partial.is_symlink() or not saved or json.loads(saved[0]) != job['signature']:
                raise ValueError('Unrecognised or outdated partial file retained for review: '+str(partial))
            offset = signature(partial)[2]
            if offset > job['size']:
                raise ValueError('Partial file exceeds source size')
        else:
            offset = 0
            self.db.execute('INSERT OR REPLACE INTO partial VALUES (?,?)',(relative,json.dumps(job['signature'])))
            self.db.commit()
        digest = hashlib.sha256()
        self.update(phase='checking resumable prefix',current_bytes=0,current_total_bytes=job['size'])
        with source.open('rb') as reader:
            if offset:
                with partial.open('rb') as old:
                    remaining = offset
                    while remaining:
                        expected = reader.read(min(CHUNK,remaining))
                        actual = old.read(len(expected))
                        if not expected or actual != expected:
                            raise ValueError('Partial prefix differs from source; retained for review')
                        digest.update(expected); remaining -= len(expected); self.advance(len(expected))
            self.update(phase='copying',current_bytes=offset)
            with partial.open('ab' if offset else 'xb') as writer:
                while True:
                    self.mount_check()
                    block = reader.read(CHUNK)
                    if not block:
                        break
                    writer.write(block)
                    digest.update(block)
                    self.advance(len(block),writing=True)
                writer.flush();os.fsync(writer.fileno())
        if signature(source) != job['signature']:
            raise ValueError('Source changed while copying; partial retained for review')
        self.update(phase='verifying newly written data')
        expected_hash = digest.hexdigest()
        if self.checksum(partial,job['size']) != expected_hash:
            raise ValueError('Written data checksum mismatch; partial retained for review')
        self.mount_check()
        if destination.exists():
            raise ValueError('Destination appeared during transfer; partial retained for review')
        os.utime(partial,ns=(source.stat().st_atime_ns,job['signature'][3]))
        self.commit(job,partial,destination,expected_hash)
        self.event('copied_verified',relative,bytes=job['size'],resumed_bytes=offset,sha256=expected_hash)

    def process_job(self, job, parallel=False):
        self.mount_check()
        if parallel:
            self.worker_context.path = job['path']
            with self.guard:
                self.active_workers[job['path']] = dict(current_path=job['path'],current_bytes=0,current_total_bytes=job['size'],phase='starting')
        else:
            self.update(current_path=job['path'],current_bytes=0,current_total_bytes=job['size'])
        self.event('started',job['path'],bytes=job['size'])
        try:
            self.transfer(job)
            with self.guard:
                self.state['completed_files']+=1
                self.state['completed_bytes']+=job['size']
        except InterruptedError:
            self.event('file_paused',job['path'])
        except Exception as error:
            phase = self.active_workers.get(job['path'],self.state)['phase']
            self.event('failed',job['path'],error=str(error),error_type=type(error).__name__,phase=phase)
            with self.guard:self.state['failures']+=1
        finally:
            if parallel:
                with self.guard:self.active_workers.pop(job['path'],None)
                self.worker_context.path = None

    def parallel_small_files(self, jobs):
        self.update(phase=f'processing small files with {self.small_workers} workers',current_path='',current_bytes=0,current_total_bytes=0)
        iterator=iter(jobs)
        pool=concurrent.futures.ThreadPoolExecutor(max_workers=self.small_workers)
        pending=set()
        try:
            for _ in range(self.small_workers):
                job=next(iterator,None)
                if job:pending.add(pool.submit(self.process_job,job,True))
            while pending:
                done,pending=concurrent.futures.wait(pending,timeout=.5,return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    future.result()
                    job=next(iterator,None)
                    if job:pending.add(pool.submit(self.process_job,job,True))
        except BaseException:
            self.stop.set()
            for future in pending:future.cancel()
            raise
        finally:
            pool.shutdown(wait=True,cancel_futures=True)

    def run(self, plan):
        self.update(total_files=len(plan['jobs']),total_bytes=plan['total_bytes'],skipped=len(plan['skipped']))
        self.publish()
        thread=threading.Thread(target=self.reporter,daemon=True);thread.start()
        try:
            for error in plan['errors']:
                self.event('inventory_error',error['path'],error=error['error'])
                self.state['failures']+=1
            for item in plan['skipped']:
                self.event('excluded',item['path'],reason=item['reason'])
            for index,job in enumerate(plan['jobs']):
                if self.small_workers > 1 and job['size'] < self.small_threshold:
                    self.parallel_small_files(plan['jobs'][index:])
                    break
                self.process_job(job)
                self.publish()
            # Linux SDK links are handled explicitly, after regular data files.
            for link in plan['symlinks']:
                try:
                    self.mount_check()
                    candidate=self.destination/link['path']
                    if candidate.is_symlink() and os.readlink(candidate)==link['target']:
                        self.safe_destination(str(Path(link['path']).parent / '.link-check'))
                        self.event('symlink_verified',link['path'],target=link['target'])
                        continue
                    destination=self.safe_destination(link['path'])
                    destination.parent.mkdir(parents=True,exist_ok=True)
                    if destination.exists():raise ValueError('Existing link path retained unchanged')
                    os.symlink(link['target'],destination)
                    self.event('symlink_created',link['path'],target=link['target'])
                except Exception as error:
                    self.event('symlink_failed',link['path'],target=link['target'],error=str(error))
                    self.state['failures']+=1
            self.update(status='completed_with_issues' if self.state['failures'] else 'complete',phase='finished',current_path='',current_bytes=0,current_total_bytes=0)
        except KeyboardInterrupt:
            self.update(status='paused',phase='interrupted; rerun to resume')
            self.event('paused')
        except Exception as error:
            self.update(status='stopped',phase=str(error))
            self.event('failed',error=str(error))
        finally:
            self.stop.set();thread.join(timeout=2);self.publish()
            self.event_file.close();self.db.close();self.lock_file.close()
        return self.state


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--destination',type=Path,required=True)
    parser.add_argument('--runtime',type=Path,default=APP/'.runtime/copier')
    parser.add_argument('--exclude-top-level',action='append',default=[],help='Exclude a named top-level source entry')
    parser.add_argument('--missing-only',action='store_true',help='Select only absent or size-mismatched regular files; equal-size existing files are not reverified')
    parser.add_argument('--small-workers',type=int,choices=range(1,5),default=2,help='Workers for files smaller than 1 MiB; large files remain serial')
    parser.add_argument('--run',action='store_true',help='Perform transfers; without this option only produce the plan')
    args=parser.parse_args()
    if not args.source.is_dir():parser.error('Source directory missing')
    args.runtime.mkdir(parents=True,exist_ok=True)
    plan=inventory(args.source,args.exclude_top_level)
    plan['excluded_top_level']=args.exclude_top_level
    if args.missing_only:
        selected=[]
        existing=0
        for job in plan['jobs']:
            destination=args.destination/job['path']
            try:
                matches=destination.is_file() and not destination.is_symlink() and destination.stat().st_size==job['size']
            except OSError:
                matches=False
            if matches:existing+=1
            else:selected.append(job)
        plan['jobs']=selected
        plan['total_bytes']=sum(job['size'] for job in selected)
        plan['existing_equal_size_not_reverified']=existing
    plan.update(source=str(args.source),destination=str(args.destination),created_at=time.time())
    atomic_json(args.runtime/'plan.json',plan)
    print(f"Plan: {len(plan['jobs']):,} regular files, {plan['total_bytes']/1024**3:.2f} GiB; largest first; {len(plan['symlinks'])} symlinks; {len(plan['errors'])} scan errors",flush=True)
    if not args.run:
        print('Plan only. No destination files changed.',flush=True);return
    from settings import required_mount
    required=required_mount(args.destination)
    result=Copier(args.source,args.destination,args.runtime,required,small_workers=args.small_workers).run(plan)
    print(result['status'],result['completed_files'],'verified files;',result['failures'],'issues',flush=True)
    return 0 if result['status'] == 'complete' else 1


if __name__=='__main__':raise SystemExit(main())
