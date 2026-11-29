import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('materialisation', Path(__file__).resolve().parents[1] / 'materialisation.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def record(size=100, source='cache', allocated=0, version=1, inode=1):
    return (size, False, (1,inode,size,version), allocated, 0, size, size if source=='cache' else 0, source, 0)


class MaterialisationTests(unittest.TestCase):
    def test_cached_to_visible_counts_even_when_total_local_bytes_unchanged(self):
        before={'a/b/file':record()}
        after={'a/b/file':record(source='visible',allocated=100,inode=2)}
        result=m.transitions(before,after,10)
        self.assertEqual(result['folders']['a/b']['files'],1)
        self.assertEqual(result['folders']['a/b']['bytes'],100)
        self.assertEqual(result['folders']['a/b']['from_cache_bytes'],100)
        self.assertEqual(result['recent'][0]['kind'],'materialised')

    def test_changes_additions_removals_and_existing_visible_files_are_excluded(self):
        before={'changed':record(),'removed':record(),'visible':record(source='visible')}
        after={'changed':record(source='visible',version=2),'new':record(source='visible'), 'visible':record(source='visible')}
        self.assertFalse(m.transitions(before,after,10)['folders'])

    def test_partial_source_allocation_is_separate_from_full_materialisation(self):
        result=m.transitions({'a/file':record(allocated=20)}, {'a/file':record(allocated=70)},10)
        self.assertEqual(result['folders']['a']['files'],0)
        self.assertEqual(result['folders']['a']['bytes'],0)
        self.assertEqual(result['folders']['a']['partial_allocation_bytes'],50)

    def test_baseline_and_window_expiry_and_direct_parent_totals(self):
        tracker=m.MaterialisationTracker()
        before={'a/b/file':record()}
        after={'a/b/file':record(source='visible',allocated=100)}
        groups={'':dict(total_bytes=100,visible_available_bytes=100,cache_bytes=0)}
        self.assertTrue(tracker.update(None,before,1,groups,0)['baseline'])
        result=tracker.update(before,after,10,groups,0)
        self.assertEqual(result['files'],1)
        self.assertEqual(len(result['folders']),1)
        self.assertEqual(result['folders'][0]['path'],'a/b')
        self.assertEqual(result['folders'][0]['progress_percent'],100)
        self.assertFalse(tracker.update(after,after,131,groups,0)['folders'])

    def test_empty_file_transition_counts_and_partial_scan_is_disclosed(self):
        tracker=m.MaterialisationTracker()
        groups={'':dict(total_bytes=0,visible_available_bytes=0,cache_bytes=0)}
        result=tracker.update({'empty':record(size=0)}, {'empty':record(size=0,source='visible')}, 1,groups,1)
        self.assertEqual(result['files'],1)
        self.assertTrue(result['incomplete'])
