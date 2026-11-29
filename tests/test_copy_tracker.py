import importlib.util
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('copy_tracker', Path(__file__).resolve().parents[1] / 'copy_tracker.py')
copy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(copy)


class CopyTests(unittest.TestCase):
    def test_cached_content_is_separate_from_materialised_source(self):
        records = {
            'project/a': (100, False, None, 0, 0, 100, 100, 'cache'),
            'project/b': (50, False, None, 0, 0, 50, 0, 'visible'),
            'other/c': (999, False, None, 0, 0, 999, 0, 'visible'),
        }
        ready = copy.source_readiness(records, 'project/')
        self.assertEqual(ready['visible_bytes'], 50)
        self.assertEqual(ready['cache_only_bytes'], 100)
        self.assertEqual(ready['visible_files'], 1)
        self.assertAlmostEqual(ready['progress_percent'], 100/3)

    def test_matches_relative_paths_excludes_metadata_and_symlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'video').write_bytes(b'x'*8192)
            (root/'._video').write_bytes(b'x'*4096)
            (root/'foreign').write_bytes(b'x'*4096)
            (root/'link').symlink_to(root/'video')
            result, matched = copy.measure_destination(root, {'video':16384, 'link':8192})
            self.assertEqual(result['present_bytes'],8192)
            self.assertEqual(result['full_size_files'],0)
            self.assertEqual(matched,{'video':8192})

    def test_empty_growth_stall_and_incomplete_scan(self):
        tracker=copy.CopyTracker(SimpleNamespace(stop=threading.Event()), destination=Path("/Volumes/Test/Backup"))
        def measurement(amount, errors=0):
            return dict(present_bytes=amount,full_size_files=0,destination_files=int(amount>0),directories=2,errors=errors), {'video':amount}
        with patch.object(Path,'is_mount',return_value=True), patch.object(copy,'measure_destination') as measure, patch.object(copy.time,'time') as clock:
            measure.return_value=measurement(0); clock.return_value=100
            tracker.sample({'video':1000})
            self.assertIn('preparing or waiting',tracker.state()['status'])
            self.assertIsNone(tracker.state()['eta_seconds'])
            measure.return_value=measurement(200); clock.return_value=103
            tracker.sample({'video':1000})
            self.assertEqual(tracker.state()['status'],'Destination data growing')
            self.assertEqual(tracker.state()['eta_seconds'],12)
            clock.return_value=140; tracker.sample({'video':1000})
            self.assertEqual(tracker.state()['status'],'No recent destination growth')
            self.assertIsNone(tracker.state()['eta_seconds'])
            measure.return_value=measurement(300,1);clock.return_value=143
            tracker.sample({'video':1000})
            self.assertEqual(tracker.state()['status'],'Destination metadata scan incomplete')
            self.assertIsNone(tracker.state()['eta_seconds'])
