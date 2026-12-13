"""Rebuild the arm64 Image using the configuration captured from the test board."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

from sources import ROOT, REPOS, LOCK, git

LINUX = 'software/linux'
CONFIG = ROOT / 'configs/zynqmp_defconfig'
CONFIG_HASH = '81b51cc1fdae2b1e771a47f211f29492d7649c9deac5725b0eb7bf2eba58bad0'
IMAGE_HASH = 'c4b89f3eeea3a01d3107e492390d6009196dd1e6b5a2add6b1431924d7af0417'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(prog='./build.sh kernel', description=__doc__)
    parser.add_argument('--out', type=Path)
    parser.add_argument('-j', '--jobs', type=int, default=8)
    parser.add_argument('--verify', action='store_true', help='require historical Image SHA256')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('jobs must be positive')
    if args.out:
        root = args.out.resolve()
        root.mkdir(parents=True)
    else:
        (ROOT / 'build').mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix='kernel-', dir=ROOT / 'build'))
    print('Output:', root, flush=True)
    mp = REPOS['mpsoc']
    sha = git(mp, 'rev-parse', LOCK['mpsoc']['skio'] + ':' + LINUX)
    src = root / 'linux'
    src.mkdir()
    with subprocess.Popen(['git', '-C', ROOT / mp / LINUX, 'archive', sha],
                          stdout=subprocess.PIPE) as proc:
        subprocess.run(['tar', '-xf', '-', '-C', src], stdin=proc.stdout, check=True)
        if proc.wait():
            raise RuntimeError('Linux export failed')
    shutil.copy2(CONFIG, src / '.config')
    historical = Path.home() / 'vscode/mpsoc-dev/serve_hw_sw_dev/software/linux'
    mapping = f'-fdebug-prefix-map={src}={historical}'
    env = dict(os.environ, KCFLAGS=mapping, KAFLAGS=mapping, ARCH='arm64', CROSS_COMPILE='aarch64-linux-gnu-', LOCALVERSION='+',
               KBUILD_BUILD_VERSION='15', KBUILD_BUILD_TIMESTAMP='Mon Aug 24 16:09:02 CST 2026',
               CCACHE_DISABLE='1')
    # Linux 5.4 host dtc expects tentative definitions to be common symbols.
    cmd = ['make', '-C', src, 'HOSTCFLAGS=-fcommon', f'-j{args.jobs}']
    with (root / 'kernel.log').open('w') as log:
        def make(target):
            subprocess.run(cmd + [target], env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        make('olddefconfig')
        if digest(src / '.config') != CONFIG_HASH:
            raise RuntimeError('Expanded config differs from the running board, check compiler and source')
        # The empty initramfs was packed one second before the kernel banner.
        # Build it first so both timestamps and the in-tree assembly paths match.
        env['KBUILD_BUILD_TIMESTAMP'] = 'Mon Aug 24 16:09:01 CST 2026'
        make('usr/')
        env['KBUILD_BUILD_TIMESTAMP'] = 'Mon Aug 24 16:09:02 CST 2026'
        make('Image')
    image = root / 'Image'
    shutil.copy2(src / 'arch/arm64/boot/Image', image)
    report = dict(linux=sha, config=CONFIG_HASH, sha256=digest(image), reference=IMAGE_HASH,
                  compiler=subprocess.check_output([env['CROSS_COMPILE'] + 'gcc', '--version'],
                                                   text=True).splitlines()[0])
    (root / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    match = report['sha256'] == IMAGE_HASH
    print('MATCH' if match else 'DIFF', image, report['sha256'])
    if args.verify and not match:
        raise SystemExit('Historical kernel mismatch')


if __name__ == '__main__':
    main()
