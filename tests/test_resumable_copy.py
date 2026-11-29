import importlib.util
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('resumable_copy',Path(__file__).resolve().parents[1]/'resumable_copy.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)


class CopyTests(unittest.TestCase):
    def setup_copy(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        root=Path(temporary.name).resolve();source=root/'source';source.mkdir();destination=root/'target'
        copier=mod.Copier(source,destination,root/'state',feed_path=root/'feed.js',small_workers=1)
        self.addCleanup(copier.lock_file.close);self.addCleanup(copier.db.close);self.addCleanup(copier.event_file.close)
        return source,destination,copier

    def test_largest_first_and_metadata_alias_and_links_excluded_from_data_jobs(self):
        source,_,_=self.setup_copy()
        (source/'small').write_bytes(b'a');(source/'large').write_bytes(b'x'*100)
        (source/'.DS_Store').write_bytes(b'view');(source/'shortcut alias').write_bytes(b'alias')
        (source/'link').symlink_to('small')
        plan=mod.inventory(source)
        self.assertEqual([j['path'] for j in plan['jobs']],['large','small'])
        self.assertEqual(len(plan['skipped']),2);self.assertEqual(len(plan['symlinks']),1)

    def test_minimal_parent_creation_verified_copy_and_skip(self):
        source,target,c=self.setup_copy()
        (source/'empty').mkdir();(source/'deep/nested').mkdir(parents=True)
        (source/'deep/nested/data').write_bytes(b'hello'*5000)
        job=mod.inventory(source)['jobs'][0]
        c.transfer(job)
        self.assertEqual((target/'deep/nested/data').read_bytes(),b'hello'*5000)
        self.assertFalse((target/'empty').exists())
        with patch.object(c,'checksum',side_effect=AssertionError('Should reuse unchanged verification')):
            c.transfer(job)

    def test_resumes_only_after_matching_entire_partial_prefix(self):
        source,target,c=self.setup_copy();payload=b'123456789'*10000
        (source/'data').write_bytes(payload);job=mod.inventory(source)['jobs'][0]
        target.mkdir();part=target/('.codex-copy-'+hashlib.sha256(b'data').hexdigest()[:20]+'.part')
        part.write_bytes(payload[:12345])
        c.db.execute('INSERT INTO partial VALUES (?,?)',('data',json.dumps(job['signature'])));c.db.commit()
        c.transfer(job)
        self.assertEqual((target/'data').read_bytes(),payload)
        self.assertEqual(c.state['copied_bytes'],len(payload)-12345)
        self.assertFalse(part.exists())

    def test_existing_same_size_wrong_contents_retained(self):
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abc');target.mkdir();(target/'data').write_bytes(b'xyz')
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):c.transfer(mod.inventory(source)['jobs'][0])
        self.assertEqual((target/'data').read_bytes(),b'xyz')

    def test_fails_one_file_continues_and_logs_failure(self):
        source,target,c=self.setup_copy();(source/'big').write_bytes(b'x'*50);(source/'small').write_bytes(b'ok')
        real=c.transfer
        def transfer(job):
            if job['path']=='big':raise OSError('simulated failure')
            return real(job)
        with patch.object(c,'transfer',side_effect=transfer):result=c.run(mod.inventory(source))
        self.assertEqual(result['status'],'completed_with_issues');self.assertEqual(result['completed_files'],1)
        self.assertEqual((target/'small').read_bytes(),b'ok')
        logs=[json.loads(line) for line in (c.runtime/'events.jsonl').read_text().splitlines()]
        self.assertTrue(any(e['event']=='failed' and e['path']=='big' for e in logs))

    def test_source_edit_after_plan_is_rejected(self):
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abc');job=mod.inventory(source)['jobs'][0]
        (source/'data').write_bytes(b'new content')
        with self.assertRaisesRegex(ValueError,'Source changed'):c.transfer(job)
        self.assertFalse(target.exists())

    def test_refuses_destination_parent_symlink(self):
        source,target,c=self.setup_copy();(source/'deep').mkdir();(source/'deep/data').write_bytes(b'abc')
        outside=source.parent/'outside';outside.mkdir();target.mkdir();(target/'deep').symlink_to(outside,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'symlink refused'):c.transfer(mod.inventory(source)['jobs'][0])
        self.assertFalse((outside/'data').exists())

    def test_bad_partial_prefix_is_never_appended(self):
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abcdef');job=mod.inventory(source)['jobs'][0]
        target.mkdir();part=target/('.codex-copy-'+hashlib.sha256(b'data').hexdigest()[:20]+'.part');part.write_bytes(b'xyz')
        c.db.execute('INSERT INTO partial VALUES (?,?)',('data',json.dumps(job['signature'])));c.db.commit()
        with self.assertRaisesRegex(ValueError,'Partial prefix differs'):c.transfer(job)
        self.assertEqual(part.read_bytes(),b'xyz');self.assertFalse((target/'data').exists())

    def test_disconnected_mount_prevents_creating_target(self):
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abc');c.require_mount=source.parent/'disconnected'
        with self.assertRaisesRegex(OSError,'disconnected'):c.transfer(mod.inventory(source)['jobs'][0])
        self.assertFalse(target.exists())

    def test_destination_appearing_during_commit_is_not_overwritten(self):
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abc');job=mod.inventory(source)['jobs'][0]
        original=c.checksum
        def checksum(path,size):
            result=original(path,size)
            (target/'data').write_bytes(b'other process')
            return result
        with patch.object(c,'checksum',side_effect=checksum):
            with self.assertRaises((ValueError,OSError)):c.transfer(job)
        self.assertEqual((target/'data').read_bytes(),b'other process')

    def test_unsupported_exclusive_rename_falls_back_without_losing_partial(self):
        from types import SimpleNamespace
        source,target,c=self.setup_copy();(source/'data').write_bytes(b'abcdef'*100);job=mod.inventory(source)['jobs'][0]
        def unsupported(*args):
            mod.ctypes.set_errno(mod.errno.ENOTSUP)
            return -1
        with patch.object(mod.ctypes,'CDLL',return_value=SimpleNamespace(renamex_np=unsupported)):
            c.transfer(job)
        self.assertFalse(c.exclusive_rename_supported)
        self.assertEqual((target/'data').read_bytes(),b'abcdef'*100)
        self.assertFalse(c.partial_path(job,target/'data').exists())
        self.assertIsNotNone(c.db.execute('SELECT sha256 FROM verified WHERE path=?',('data',)).fetchone())

    def test_interrupted_portable_commit_resumes_from_retained_partial(self):
        source,target,c=self.setup_copy();payload=b'abcdefghijklmno';(source/'data').write_bytes(payload)
        job=mod.inventory(source)['jobs'][0];c.exclusive_rename_supported=False
        original=c.advance
        def interrupt(amount,writing=False):
            original(amount,writing)
            if c.state['phase']=='committing verified data on exFAT':raise KeyboardInterrupt()
        with patch.object(mod,'CHUNK',4),patch.object(c,'advance',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):c.transfer(job)
        partial=c.partial_path(job,target/'data')
        self.assertEqual(partial.read_bytes(),payload)
        self.assertEqual((target/'data').stat().st_size,4)
        c.transfer(job)
        self.assertEqual((target/'data').read_bytes(),payload)
        self.assertFalse(partial.exists())

    def test_two_small_workers_share_ledger_and_complete_without_counting_twice(self):
        source,target,c=self.setup_copy();c.small_workers=2
        for i in range(20):(source/f'file{i}').write_bytes(bytes([i])*100)
        result=c.run(mod.inventory(source))
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['completed_files'],20)
        self.assertEqual(result['completed_bytes'],2000)
        for i in range(20):self.assertEqual((target/f'file{i}').read_bytes(),bytes([i])*100)
        import sqlite3
        db=sqlite3.connect(c.runtime/'verified.sqlite')
        self.assertEqual(db.execute('SELECT COUNT(*) FROM verified').fetchone()[0],20);db.close()

    def test_parallel_workers_keep_large_jobs_sequential_and_cap_concurrency(self):
        source,target,c=self.setup_copy();c.small_workers=2;c.small_threshold=10
        (source/'large').write_bytes(b'x'*20)
        for i in range(4):(source/f'small{i}').write_bytes(b'x')
        import threading,time
        guard=threading.Lock();active=0;peak=0;calls=[]
        def transfer(job):
            nonlocal active,peak
            with guard:
                calls.append(job['path']);active+=1;peak=max(peak,active)
                if job['path']=='large':self.assertEqual(active,1)
            time.sleep(.02)
            with guard:active-=1
        with patch.object(c,'transfer',side_effect=transfer):result=c.run(mod.inventory(source))
        self.assertEqual(calls[0],'large');self.assertEqual(peak,2)
        self.assertEqual(result['completed_files'],5)

    def test_top_level_exclusions_leave_same_named_nested_folders(self):
        source,_,_=self.setup_copy()
        for name in ['Shared Files','Study Files','keep/Shared Files']:
            folder=source/name;folder.mkdir(parents=True);(folder/'data').write_bytes(b'ok')
        plan=mod.inventory(source,['Shared Files'])
        self.assertEqual({job['path'] for job in plan['jobs']},{'Study Files/data','keep/Shared Files/data'})

    def test_missing_only_cli_selects_missing_and_mismatched_files(self):
        source,target,c=self.setup_copy();target.mkdir()
        for name in ['same','different','missing']:(source/name).write_bytes(b'abc')
        (target/'same').write_bytes(b'abc');(target/'different').write_bytes(b'x')
        import subprocess,sys
        runtime=source.parent/'plan-only'
        script=Path(__file__).resolve().parents[1]/'resumable_copy.py'
        result=subprocess.run([sys.executable,str(script),'--source',str(source),'--destination',str(target),'--runtime',str(runtime),'--missing-only'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        plan=json.loads((runtime/'plan.json').read_text())
        self.assertEqual({job['path'] for job in plan['jobs']},{'different','missing'})
        self.assertEqual(plan['existing_equal_size_not_reverified'],1)
        self.assertFalse((target/'missing').exists())
