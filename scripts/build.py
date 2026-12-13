"""Build pinned SKIO inputs without checking out another branch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import network
from sources import CASES, ROOT, export, git

TARGETS = ('board',)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=CASES)
    parser.add_argument('targets', nargs='*', metavar='TARGET', help=', '.join(TARGETS))
    parser.add_argument('--out', type=Path, help='new directory, defaults to build/PROFILE-XXXX')
    parser.add_argument('-j', '--jobs', type=int, default=8)
    parser.add_argument('--verify', action='store_true', help='fail on historical hash mismatch')
    args = parser.parse_args()
    targets = args.targets or ['board']
    if args.jobs < 1 or set(targets) - set(TARGETS) or len(set(targets)) != len(targets):
        parser.error('choose distinct targets and a positive job count')
    case = CASES[args.profile]
    planned = (args.out or ROOT / 'build').resolve()
    if any(c.isspace() for c in str(planned)):
        parser.error('DPDK makefiles require a path without whitespace')
    if args.out and (args.out.exists() or args.out.is_symlink()):
        parser.error('output directory must not exist')
    if args.out:
        root = args.out.resolve()
        root.mkdir(parents=True, exist_ok=False)
    else:
        (ROOT / 'build').mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix=args.profile + '-', dir=ROOT / 'build'))
    print('Output:', root, flush=True)
    os.environ['CCACHE_DISABLE'] = '1'
    for key in ['RTE_SDK', 'CFLAGS', 'CXXFLAGS', 'LDFLAGS', 'PKG_CONFIG_PATH', 'DESTDIR']:
        os.environ.pop(key, None)
    refs = {name: sha for sha, name in (row.split() for row in
            (ROOT / 'configs/reference.sha256').read_text().splitlines())}
    src = root / 'src'
    export(args.profile, src, set(targets))
    report = dict(profile=args.profile, recipe=case, targets=targets, project=git('.', 'rev-parse', 'HEAD'),
                  sources=json.loads((src / 'revisions.json').read_text()), artifacts={}, status='building')
    manifest = root / 'manifest.json'

    def save():
        manifest.write_text(json.dumps(report, indent=2) + '\n')

    save()
    try:
        if 'board' in targets:
            report['compiler'] = subprocess.check_output(
                [network.ARM + 'gcc', '--version'], text=True).splitlines()[0]
            report['meson'] = subprocess.check_output(['meson', '--version'], text=True).strip()
        for target in targets:
            print('Building', target, flush=True)
            work = root / target
            dest = work / 'bin'
            dest.mkdir(parents=True)
            outputs = network.board(case['build'], src / target, work, dest, args.jobs)
            for path in outputs:
                key = target + '/' + path.name
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                match = sha == refs[key]
                report['artifacts'][str(path.relative_to(root))] = dict(sha256=sha, matches=match)
                print('MATCH' if match else 'DIFF', path, sha, flush=True)
                if args.verify and not match:
                    raise SystemExit('Historical fingerprint mismatch: ' + key)
        report['status'] = 'built'
    except BaseException:
        report['status'] = 'failed'
        raise
    finally:
        save()


if __name__ == '__main__':
    main()
