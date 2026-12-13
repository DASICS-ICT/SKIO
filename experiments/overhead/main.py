#!/usr/bin/env python3
"""BC12 single-core overhead and dperf cache/ordering experiments."""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys

from capture import capture
from matrix import CONFIG, GROUPS, ROOT, cases, digest, require, save
from report import analyze


def stamp():
    return datetime.now().astimezone().isoformat()


def checksums(out):
    return ''.join(f'{digest(p)}  {p.relative_to(out)}\n' for p in sorted(out.rglob('*'))
                   if p.is_file() and p != out/'SHA256SUMS' and (p.relative_to(out).parts[0] != 'report'))


def selection(parser):
    parser.add_argument('--suite', choices=['core', 'formal', 'all'])
    parser.add_argument('--groups', nargs='+', choices=list(GROUPS))
    parser.add_argument('--sizes', nargs='+', type=int, choices=[64, 128, 256, 512, 1024, 1460])


def arguments():
    cli = ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    for action in ['plan', 'preflight', 'run', 'archive']:
        p = sub.add_parser(action)
        selection(p)
        if action != 'plan':
            p.add_argument('--out', type=Path, required=True, help='New directory')
        if action == 'archive':
            p.add_argument('--runs', type=Path, required=True, help='Original two-repeat archive root')
            continue
        p.add_argument('--repeats', type=int)
        if action != 'plan':
            for side in ['board', 'peer']:
                p.add_argument('--'+side, required=True, help='SSH destination')
                p.add_argument('--'+side+'-bin', type=Path, action='append', required=True,
                               help='Local directory containing verified binaries, repeatable')
            p.add_argument('--image-dir', type=Path, required=True, help='Expected BOOT.bin and zynqmp.dtb')
    p = sub.add_parser('analyze', help='Verify a saved run and recompute from raw logs')
    p.add_argument('--input', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    return cli.parse_args()


def main():
    args = arguments()
    if args.action == 'analyze':
        src = args.input
        require(checksums(src) == (src/'SHA256SUMS').read_text(), 'Changed capture')
        m = json.loads((src/'manifest.json').read_text())
        require(m['status'] == 'captured' and digest(CONFIG) == m['matrix'], 'Capture or matrix mismatch')
        rows = cases(**m['selection'])
        return analyze(src/'runs', args.out, rows, m['repeats'])
    suite = args.suite or ('all' if args.action == 'archive' else 'core')
    params = dict(suite=suite, groups=args.groups, sizes=args.sizes)
    rows = cases(**params)
    if args.action == 'archive':
        return analyze(args.runs, args.out, rows, 2)
    if args.repeats is None:
        args.repeats = 3 if suite == 'core' else 2
    require(args.repeats > 0, 'Need positive number of repeats')
    print(dict(Counter(c.group for c in rows)))
    print(len(rows), 'conditions,', len(rows)*args.repeats, 'trials')
    if args.action == 'plan':
        for key in sorted({(c.profile, c.binary, c.peer) for c in rows}):
            print(*key)
        return 0
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(action=args.action, selection=params, matrix=digest(CONFIG), repeats=args.repeats,
                    started=stamp(), status='incomplete')
    git = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    manifest['project'] = git.stdout.strip() if not git.returncode else None
    shutil.copyfile(CONFIG, out/'overhead.csv')
    manifest['scripts'] = {p.name: digest(p) for p in Path(__file__).parent.glob('*.py')}
    save(out/'manifest.json', manifest)
    try:
        capture(args, rows)
        manifest['status'] = 'captured' if args.action == 'run' else 'preflight'
    finally:
        manifest['finished'] = stamp()
        save(out/'manifest.json', manifest)
        (out/'SHA256SUMS').write_text(checksums(out))
    if args.action == 'run':
        return analyze(out/'runs', out/'report', rows, args.repeats)
    print('Preflight completed, no benchmark started')
    return 0


if __name__ == '__main__':
    sys.exit(2 if main() else 0)
