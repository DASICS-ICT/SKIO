"""Run existing profile builders in isolated directories and collect their outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

from sources import CASES, ROOT, git, selection


def profiles(target):
    seen = set()
    for name, case in CASES.items():
        if target == 'peer':
            key = tuple((path, sha) for path, _, sha in selection(case) if path.startswith('peer/'))
        elif target == 'board':
            key = name
        else:
            key = case['hardware']
        if key not in seen:
            seen.add(key)
            yield name, case


def main():
    cli = argparse.ArgumentParser(prog='./build.sh all', description=__doc__)
    cli.add_argument('target', choices=['board', 'peer', 'hw', 'bit', 'image'])
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('-j', '--jobs', type=int, default=8)
    cli.add_argument('--verify', action='store_true', help='strict historical fingerprint match')
    cli.add_argument('--plan', action='store_true', help='show commands without building')
    args = cli.parse_args()
    if args.jobs < 1 or args.verify and args.target == 'bit':
        cli.error('Choose a positive job count. Bit-only has no historical hash.')
    root = args.out.resolve()
    if not args.plan:
        root.mkdir(parents=True)
    results = {}
    head = git('.', 'rev-parse', 'HEAD')
    for name, case in profiles(args.target):
        work = root/'build'/name
        cmd = [sys.executable, ROOT/'scripts/build.py', name, args.target, '--out', work, '-j', str(args.jobs)]
        if args.verify:
            cmd.append('--verify')
        print(' '.join(map(str, cmd)), flush=True)
        if args.plan:
            continue
        with (root/(name+'.log')).open('xb') as stream:
            subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, check=True)
        receipt = json.loads((work/'manifest.json').read_text())
        if receipt['project'] != head or receipt['recipe'] != case or receipt['status'] != 'built':
            raise RuntimeError(f'Unexpected manifest for {name}')
        for relative, metadata in receipt['artifacts'].items():
            src = work / relative
            dest = root / ('bin' if args.target in ('board', 'peer') else case['hardware']) / src.name
            dest.parent.mkdir(exist_ok=True, parents=True)
            if dest.exists():
                raise RuntimeError(f'Conflicting output {dest}')
            shutil.copy2(src, dest)
            if hashlib.sha256(dest.read_bytes()).hexdigest() != metadata['sha256']:
                raise RuntimeError(f'Copy failed {dest}')
            results[str(dest.relative_to(root))] = dict(metadata, profile=name, path=relative)
    if not args.plan:
        report = dict(project=head, target=args.target, outputs=results)
        (root/'index.json').write_text(json.dumps(report, indent=2)+'\n')
        (root/'SHA256SUMS').write_text(''.join(f"{v['sha256']}  {k}\n" for k,v in results.items()))


if __name__ == '__main__':
    main()
