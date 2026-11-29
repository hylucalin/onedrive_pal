"""Portable configuration; never contains account-specific defaults."""
import json
from pathlib import Path

APP = Path(__file__).resolve().parent
DEFAULTS = dict(onedrive_root='', source_subfolder='', destination='', exclude_top_level=['Shared Files'],
                monitor_interval_seconds=15, small_file_workers=2, file_mode=True, port=8765,
                cache_roots=[])


def load_config(path=None):
    target = Path(path).expanduser() if path else APP / 'config.json'
    values = dict(DEFAULTS)
    if target.exists():
        supplied = json.loads(target.read_text())
        if not isinstance(supplied, dict):
            raise ValueError('Configuration must be a JSON object')
        unknown = set(supplied) - set(DEFAULTS)
        if unknown:
            raise ValueError('Unknown configuration keys: ' + ', '.join(sorted(unknown)))
        values.update(supplied)
    if not isinstance(values['exclude_top_level'], list) or any(not isinstance(x,str) or '/' in x or x in ('.','..','') for x in values['exclude_top_level']):
        raise ValueError('exclude_top_level must contain simple folder/file names')
    if not isinstance(values['cache_roots'], list) or any(not isinstance(x,str) for x in values['cache_roots']):
        raise ValueError('cache_roots must be a list of paths')
    if not isinstance(values['small_file_workers'], int) or not 1 <= values['small_file_workers'] <= 4:
        raise ValueError('small_file_workers must be 1–4')
    if not isinstance(values['monitor_interval_seconds'], (int,float)) or values['monitor_interval_seconds'] < 5:
        raise ValueError('monitor_interval_seconds must be at least 5')
    if not isinstance(values['port'], int) or not 1 <= values['port'] <= 65535:
        raise ValueError('port must be between 1 and 65535')
    if not isinstance(values['file_mode'], bool):
        raise ValueError('file_mode must be true or false')
    for name in ['onedrive_root','source_subfolder','destination']:
        if not isinstance(values[name], str):raise ValueError(name+' must be a string')
    relative = Path(values['source_subfolder'])
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('source_subfolder must be a relative path inside OneDrive')
    return values


def discover_root(config):
    if config['onedrive_root']:
        root = Path(config['onedrive_root']).expanduser().resolve()
        if not root.is_dir():raise ValueError('OneDrive folder does not exist: '+str(root))
        return root
    candidates = sorted(p for p in (Path.home()/'Library/CloudStorage').glob('OneDrive*') if p.is_dir())
    if len(candidates) == 1:return candidates[0].resolve()
    choices = '\n'.join(str(p) for p in candidates) or '(none discovered)'
    raise ValueError('Set onedrive_root in config.json. Available folders:\n'+choices)


def required_mount(destination):
    parts = destination.absolute().parts
    return Path(*parts[:3]) if len(parts) >= 3 and parts[1] == 'Volumes' else None
