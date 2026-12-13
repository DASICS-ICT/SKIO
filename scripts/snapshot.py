"""Create an offline Git snapshot for this local SKIO checkout and its submodules."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess

from sources import git, ROOT, REPOS, LOCK, verify


def command(*args):
    subprocess.run(['git', *args], check=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('target', type=Path, help='new directory outside SKIO')
    args = cli.parse_args()
    target = args.target.resolve()
    if target.is_relative_to(ROOT) or target.exists():
        cli.error('Select a new directory outside the checkout')
    if git('.', 'status', '--porcelain') or git('.', 'branch', '--show-current') != 'develop':
        cli.error('Snapshot a clean develop checkout')
    verify()
    os.umask(0o077)
    os.environ['GIT_ALLOW_PROTOCOL'] = 'file'
    head = git('.', 'rev-parse', 'HEAD')
    target.mkdir(parents=True)
    records = {}
    modules = [row.split()[1] for row in git('.', 'submodule', 'status', '--recursive').splitlines()]
    for rel in ['.', *modules]:
        repo = ROOT / rel
        url = 'https://github.com/DASICS-ICT/SKIO' if rel=='.' else git(rel, 'config', 'remote.origin.url')
        if not re.fullmatch(r'https://github.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', url):
            raise ValueError(f'Unsupported origin for {rel}')
        mirror = target/url.removeprefix('https://')
        sha = git(rel, 'rev-parse', 'HEAD')
        records[rel] = dict(commit=sha, url=url)
        if not mirror.exists():
            mirror.parent.mkdir(exist_ok=True, parents=True)
            command('clone', '--quiet', '--bare', '--no-hardlinks', repo, mirror)
            command('-C', mirror, 'remote', 'remove', 'origin')
            if (mirror/'objects/info/alternates').exists():
                raise RuntimeError(f'{rel}: object database is not independent')
        refs = {'develop': head} if rel == '.' else {'snapshot/'+rel:sha}
        for component, checkout in REPOS.items():
            if rel == checkout:
                refs.update(LOCK[component])
        for name, revision in refs.items():
            command('-C', mirror, 'update-ref', 'refs/heads/'+name, revision)
        print(rel, sha, flush=True)
    if git('.', 'rev-parse', 'HEAD') != head:
        raise RuntimeError('Checkout changed during snapshot')
    shutil.copy2(ROOT/'scripts/restore.sh', target/'restore.sh')
    (target/'repositories.json').write_text(json.dumps(records,indent=2)+'\n')
    with (target/'SHA256SUMS').open('x') as sums:
        for f in sorted(target.rglob('*')):
            if f.is_file() and f != target/'SHA256SUMS':
                if f.is_symlink():
                    raise RuntimeError(f'Unexpected link {f}')
                with f.open('rb') as stream:
                    sha = hashlib.file_digest(stream, 'sha256').hexdigest()
                print(sha, ' '+str(f.relative_to(target)), file=sums)


if __name__ == '__main__':
    main()
