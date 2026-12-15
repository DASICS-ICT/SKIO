"""Verify the locked checkouts or export isolated experiment inputs."""
import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / 'configs/sources.json').read_text())
CASES = json.loads((ROOT / 'configs/experiments.json').read_text())
REPOS = {'mpsoc': 'hardware/mpsoc', 'rtl': 'hardware/mpsoc/dbchecker',
         **{name: 'software/' + name for name in ('dpdk', 'dperf', 'spdk', 'fio')}}


def git(repo, *args):
    return subprocess.check_output(['git', '-C', ROOT / repo, *args], text=True).strip()


def selection(case):
    hw = case['hardware']
    for component in ('mpsoc', 'rtl'):
        yield REPOS[component], component, LOCK[component][hw]
    for role in ('board', 'peer'):
        for name, version in case[role].items():
            component = 'dpdk' if name == 'application' else name
            yield role + '/' + name, component, LOCK[component][version]


def verify():
    status = subprocess.check_output(['git', '-C', ROOT, 'submodule', 'status', '--recursive'],
                                     text=True).splitlines()
    bad = [line for line in status if not line.startswith(' ')]
    if bad or not status:
        raise SystemExit(f'Submodules missing or at unexpected commits: {bad}')
    for component, versions in LOCK.items():
        repo = REPOS[component]
        # The offloading branch pins these three gitlinks together. Existing
        # experiments still export the original skio revision from the lock.
        checkout = {'fio': 'master', 'mpsoc': 'offloading', 'rtl': 'offloading',
                    'dpdk': 'offloading'}.get(component, 'skio')
        if git(repo, 'rev-parse', 'HEAD') != versions[checkout]:
            raise SystemExit(f'Unexpected HEAD in {repo}')
        for name, sha in versions.items():
            if git(repo, 'rev-parse', '--verify', sha + '^{commit}') != sha:
                raise SystemExit(f'Missing {component} {name}')
    for name, case in CASES.items():
        list(selection(case))
        hw = case['hardware']
        if git(REPOS['mpsoc'], 'rev-parse', LOCK['mpsoc'][hw] + ':dbchecker') != LOCK['rtl'][hw]:
            raise SystemExit(f'Wrong RTL in {name}')
    print(f'{len(status)} submodules, {sum(map(len, LOCK.values()))} pinned revisions, '
          f'{len(CASES)} experiment profiles OK')


def export(name, out, groups=None):
    items = [item for item in selection(CASES[name])
             if groups is None or item[0].split('/')[0] in groups]
    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"Output already exists: {out}")
    for path, component, sha in items:
        dest = out / path
        dest.mkdir(parents=True, exist_ok=True)
        cmd = ['git', '-C', ROOT / REPOS[component], 'archive', sha]
        if path == 'peer/application':
            cmd.append('examples/simpleperf')
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as source:
            subprocess.run(['tar', '-xf', '-', '-C', dest], stdin=source.stdout, check=True)
            if source.wait():
                raise SystemExit(f'Export failed for {path}')
        print(path, sha)
    (out / 'revisions.json').write_text(json.dumps({p: s for p, _, s in items}, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', nargs='?', choices=CASES)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if bool(args.profile) != bool(args.out):
        parser.error('supply both PROFILE and --out NEW_DIR or neither')
    if args.profile:
        export(args.profile, args.out)
    else:
        verify()
