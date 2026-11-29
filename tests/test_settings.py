import importlib.util
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('pal_settings',Path(__file__).resolve().parents[1]/'settings.py')
s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)


class SettingsTests(unittest.TestCase):
    def test_defaults_have_no_account_paths_or_copy_destination(self):
        self.assertEqual(s.DEFAULTS['onedrive_root'],'')
        self.assertEqual(s.DEFAULTS['destination'],'')

    def test_invalid_scope_and_worker_config_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'config.json'
            for value in [{'source_subfolder':'../outside'},{'source_subfolder':'/outside'},{'small_file_workers':5},{'unknown':1},{'exclude_top_level':['../outside']}]:
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):s.load_config(path)

    def test_generic_external_mount_detection(self):
        self.assertEqual(s.required_mount(Path('/Volumes/My Backup/Folder')),Path('/Volumes/My Backup'))
        self.assertIsNone(s.required_mount(Path('/tmp/backup')))

    def test_single_and_multiple_account_discovery(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);base=home/'Library/CloudStorage';base.mkdir(parents=True)
            (base/'OneDrive-Personal').mkdir()
            with patch.object(Path,'home',return_value=home):
                self.assertEqual(s.discover_root(s.DEFAULTS),(base/'OneDrive-Personal').resolve())
                (base/'OneDrive-Work').mkdir()
                with self.assertRaisesRegex(ValueError,'Set onedrive_root'):s.discover_root(s.DEFAULTS)
