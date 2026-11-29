#!/usr/bin/env python3
"""OneDrive Pal: local availability monitor and configurable resumable copy."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from settings import APP, discover_root, load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, help='Configuration JSON; defaults to config.json beside this script')
    parser.add_argument('command', choices=['monitor','plan','copy','status'])
    parser.add_argument('--run', action='store_true', help='Actually copy files; otherwise copy is plan-only')
    parser.add_argument('--missing-only', action='store_true', help='Skip existing equal-size files without rechecking their contents')
    parser.add_argument('--no-open', action='store_true', help='Do not open the monitoring page automatically')
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.command == 'status':
            path = APP/'.runtime/copier/state.json'
            print(path.read_text() if path.exists() else json.dumps(dict(status='not_started')))
            return
        root = discover_root(config)
        if args.command == 'monitor':
            command = [sys.executable,str(APP/'server.py'),'--root',str(root),
                       '--interval',str(config['monitor_interval_seconds']),'--port',str(config['port']),
                       '--focus',config['source_subfolder']]
            if config['file_mode']:command.append('--file-mode')
            if not args.no_open:command.append('--open')
            if config['destination']:
                command.extend(['--copy-destination',str(Path(config['destination']).expanduser().absolute())])
            for cache in config['cache_roots']:command.extend(['--cache-root',str(Path(cache).expanduser())])
        else:
            if not config['destination']:raise ValueError('Set destination in config.json before planning or copying')
            source = (root/config['source_subfolder']).resolve()
            if source != root and root not in source.parents:
                raise ValueError('Configured source resolves outside OneDrive')
            command = [sys.executable,str(APP/'resumable_copy.py'),'--source',str(source),
                       '--destination',str(Path(config['destination']).expanduser().absolute()),
                       '--small-workers',str(config['small_file_workers'])]
            for name in config['exclude_top_level']:command.extend(['--exclude-top-level',name])
            if args.missing_only:command.append('--missing-only')
            if args.command == 'copy' and args.run:command.append('--run')
        raise SystemExit(subprocess.call(command))
    except (ValueError,OSError) as error:
        parser.error(str(error))


if __name__ == '__main__':main()
