"""Copy a committed SKIO checkout, only its peer Git inputs and offline GCC tools."""
import argparse
from pathlib import Path
import shutil
import subprocess

from peer_tools import check_tools
from sources import ROOT, REPOS, CASES, git, selection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--tools', required=True, type=Path)
    args = parser.parse_args()
    files = check_tools(args.tools)
    if git('.', 'status', '--porcelain', '--untracked-files=no', '--ignore-submodules=all'):
        parser.error('Commit tracked SKIO changes before packing')
    args.directory.mkdir(parents=True, exist_ok=False)
    root = args.directory.resolve() / 'SKIO'
    subprocess.run(['git', 'clone', '--no-tags', '--depth=1', ROOT.as_uri(), root], check=True)
    subprocess.run(['git', '-C', root, 'remote', 'remove', 'origin'], check=True)
    if git(root, 'rev-parse', 'HEAD') != git('.', 'rev-parse', 'HEAD'):
        raise RuntimeError('Checkout changed while packing')
    required = {(component, sha) for case in CASES.values()
                for path, component, sha in selection(case) if path.startswith('peer/')}
    for component, sha in sorted(required):
        source = ROOT / REPOS[component]
        target = root / REPOS[component] / '.git'
        if not target.exists():
            subprocess.run(['git', 'init', '--bare', '-q', target], check=True)
        subprocess.run(['git', '-C', target, 'fetch', '-q', '--no-tags', '--depth=1',
                        '--no-write-fetch-head', source.as_uri(), f'{sha}:refs/heads/pin-{sha}'],
                       check=True)
        print('Packed', component, sha)
    tools = args.directory / 'peer-tools'
    tools.mkdir()
    for name in files:
        shutil.copy2(args.tools / name, tools / name)
    print(f'Peer bundle ready at {args.directory.resolve()}')


if __name__ == '__main__':
    main()
