import sys
import importlib.util
import json
from pathlib import Path
import tempfile
import io
from types import SimpleNamespace
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MODULE = Path(__file__).resolve().parents[1] / 'server.py'
spec = importlib.util.spec_from_file_location('monitor_server', MODULE)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class ProgressTests(unittest.TestCase):
    def test_onedrive_cache_whole_second_timestamp_precision(self):
        self.assertTrue(server.source_time_matches(1779727622850000024,1779727622000000000))
        self.assertFalse(server.source_time_matches(1779727622850000024,1779727623000000000))
        self.assertFalse(server.source_time_matches(91,90))

    def test_staging_counts_written_data_without_opening_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)
            (path/'transfer.temp').write_bytes(b'x'*8192)
            (path/'unrelated.log').write_bytes(b'x'*8192)
            (path/'link.temp').symlink_to(path/'transfer.temp')
            result=server.staging_files([path])
            self.assertEqual(len(result),1)
            self.assertEqual(next(iter(result.values()))['bytes'],8192)

    def test_cached_video_is_counted_when_visible_placeholder_stays_dataless(self):
        path = 'Study Files/ExA/video.MOV'
        identity = (1, 10, 1000, 90)
        groups = {'': server.empty_group(''), 'Study Files': server.empty_group('Study Files')}
        for group in groups.values():
            group.update(files=1, total_bytes=1000, online_files=1, remaining_bytes=1000)
        records = {path: (1000, True, identity, 0, 100)}
        cache = {path: (1000, False, (1, 99, 1000, 90), 1024, 120)}
        merged = server.apply_cache_metadata(groups, records, [cache, cache])
        self.assertEqual(groups['']['available_bytes'], 1000)
        self.assertEqual(groups['']['cache_bytes'], 1000)
        self.assertEqual(groups['']['remaining_bytes'], 0)
        self.assertEqual(groups['']['available_files'], 1)
        self.assertEqual(groups['Study Files']['available_bytes'], 1000)
        self.assertEqual(merged[path][7], 'cache')
        self.assertFalse(merged[path][1])

    def test_sparse_and_outdated_cache_copies_do_not_count_as_downloaded(self):
        path = 'video.MOV'; identity = (1, 10, 1000, 90)
        for cache_record in [(1000, False, (1, 99, 1000, 90), 0, 120),
                             (1000, False, (1, 99, 1000, 89), 1024, 120)]:
            groups = {'': server.empty_group('')}
            groups[''].update(files=1, total_bytes=1000, online_files=1, remaining_bytes=1000)
            server.apply_cache_metadata(groups, {path:(1000, True, identity, 0, 100)}, [{path:cache_record}])
            self.assertEqual(groups['']['available_bytes'], 0)
            self.assertEqual(groups['']['remaining_bytes'], 1000)

    def test_visible_and_cached_copies_are_not_added_twice(self):
        path='video.MOV';identity=(1, 10, 1000, 90)
        groups={'':server.empty_group('')}
        groups[''].update(files=1, total_bytes=1000, available_files=1, available_bytes=1000)
        server.apply_cache_metadata(groups,{path:(1000,False,identity,1024,100)},
                                   [{path:(1000,False,(1,99,1000,90),1024,120)}])
        self.assertEqual(groups['']['available_bytes'],1000)
        self.assertEqual(groups['']['cache_bytes'],0)

    def test_cache_growth_and_provider_inode_replacement_count_only_new_bytes(self):
        identity=(1,10,1000,90);path='video.MOV'
        old={path:(1000,True,identity,0,100,400,400,'partial_cache',120)}
        current={path:(1000,False,(1,20,1000,90),0,100,1000,1000,'cache',130)}
        progress,changes,recent=server.transition_totals(old,current,{''})
        self.assertEqual(progress[''],600)
        self.assertEqual(changes['completed_files'],1)
        self.assertEqual(recent[0]['kind'],'completed')

    def test_deletions_additions_and_edits_do_not_inflate_download_rate(self):
        identity = (1, 1, 100, 4)
        previous = {'complete': (100, True, identity), 'removed': (9000, True, (1, 2, 9000, 4)),
                    'edited': (10, True, (1, 3, 10, 4)), 'evicted': (80, False, (1, 4, 80, 4))}
        current = {'complete': (100, False, identity), 'added': (8000, False, (1, 5, 8000, 4)),
                   'edited': (10, False, (1, 3, 10, 5)), 'evicted': (80, True, (1, 4, 80, 4))}
        completed, changes, recent = server.transition_totals(previous, current, {''})
        self.assertEqual(completed[''], 100)
        self.assertEqual(changes, dict(added=1, removed=1, changed=1, evicted=1, completed_files=1))
        self.assertEqual([r['path'] for r in recent], ['complete'])

    def test_parent_completion_rates_do_not_double_count_descendants(self):
        path = 'Study Files/Course/sub/file.npz'
        identity = (1, 1, 1000, 9)
        completed, _, _ = server.transition_totals({path: (1000, True, identity)},
            {path: (1000, False, identity)}, {'', 'Study Files', 'Study Files/Course', 'Study Files/Course/sub'})
        self.assertEqual(set(completed.values()), {1000})
        self.assertEqual(len(completed), 4)

    def test_eta_learns_then_estimates_and_expires_when_progress_stops(self):
        sample = dict(start=100, end=130, completed={'': 300})
        learning = server.rate_and_eta([sample], '', 600, 130, 30)
        self.assertIsNone(learning['eta_seconds'])
        estimate = server.rate_and_eta([sample], '', 600, 130, 15)
        self.assertEqual(estimate['eta_seconds'], 60)
        self.assertEqual(estimate['rate_bytes_per_second'], 10)
        stalled = server.rate_and_eta([sample, dict(start=130, end=260, completed={})], '', 600, 260, 15)
        self.assertIsNone(stalled['eta_seconds'])
        self.assertEqual(stalled['eta_reason'], 'no_recent_progress')
        self.assertEqual(server.rate_and_eta([], '', 0, 260, 15)['eta_seconds'], 0)

    def test_metadata_scan_does_not_follow_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'Study Files' / 'Course').mkdir(parents=True)
            (root / 'Study Files' / 'Course' / 'file.txt').write_text('hello')
            (root / 'loop').symlink_to(root, target_is_directory=True)
            groups, records, errors, count = server.scan_tree(root)
            self.assertEqual(groups['']['files'], 1)
            self.assertEqual(groups['']['total_bytes'], 5)
            self.assertEqual(groups['']['symlinks'], 1)
            self.assertEqual(groups['Study Files']['available_files'], 1)
            self.assertEqual(count, 0)
            self.assertEqual(len(records), 1)


class LocalHttpTests(unittest.TestCase):
    def test_local_endpoints_and_access_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            monitor = server.Monitor(Path(temporary), persist=False)
            monitor.scan_once()
            try:
                http = ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(monitor))
            except PermissionError:
                self.skipTest('This environment disallows listening sockets; in-memory HTTP coverage runs separately.')
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            url = f'http://127.0.0.1:{http.server_port}'
            try:
                with urllib.request.urlopen(url + '/api/state') as response:
                    state = json.load(response)
                self.assertEqual(state['root'], temporary)
                with urllib.request.urlopen(url + '/') as response:
                    self.assertIn(b'Watch your files arrive', response.read())
                for path in ('/server.py', '/.runtime/latest.json', '/../README.txt'):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(url + path)
                    self.assertEqual(error.exception.code, 404)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(urllib.request.Request(url + '/api/scan', method='POST'))
                self.assertEqual(error.exception.code, 403)
                with urllib.request.urlopen(urllib.request.Request(url + '/api/scan', method='POST', headers={'Origin':url})) as response:
                    self.assertEqual(response.status, 202)
                self.assertTrue(monitor.trigger.is_set())
            finally:
                http.shutdown()
                http.server_close()

    def test_http_routes_and_origin_checks_without_opening_a_socket(self):
        class Connection:
            def __init__(self, request):
                self.request, self.output = io.BytesIO(request), io.BytesIO()
            def makefile(self, *_):
                return self.request
            def sendall(self, data):
                self.output.write(data)
        with tempfile.TemporaryDirectory() as temporary:
            monitor = server.Monitor(Path(temporary), persist=False)
            monitor.scan_once()
            def request(method, path, extra=''):
                connection = Connection(f'{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n{extra}\r\n'.encode())
                server.make_handler(monitor)(connection, ('127.0.0.1', 1), SimpleNamespace(server_port=8765))
                return connection.output.getvalue()
            self.assertIn(b'200 OK', request('GET', '/api/state'))
            self.assertIn(b'Watch your files arrive', request('GET', '/'))
            self.assertIn(b'404 Not Found', request('GET', '/server.py'))
            self.assertIn(b'404 Not Found', request('GET', '/.runtime/latest.json'))
            self.assertIn(b'403 Forbidden', request('POST', '/api/scan'))
            self.assertIn(b'202 Accepted', request('POST', '/api/scan', 'Origin: http://127.0.0.1:8765\r\n'))


if __name__ == '__main__':
    unittest.main()
