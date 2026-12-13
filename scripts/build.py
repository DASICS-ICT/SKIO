"""Build pinned SKIO inputs without checking out another branch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import fpga
import network
from sources import CASES, ROOT, export, git

HARDWARE = {'hw', 'bit', 'image'}
TARGETS = ('board', 'peer', 'hw', 'bit', 'image')


def main():
    parser = argparse.ArgumentParser(prog='./build.sh', description=__doc__,
                                     epilog='Default targets: board hw. No deployment or SSH.')
    parser.add_argument('profile', choices=CASES)
    parser.add_argument('targets', nargs='*', metavar='TARGET', help=', '.join(TARGETS))
    parser.add_argument('--out', type=Path, help='new directory, defaults to build/PROFILE-XXXX')
    parser.add_argument('-j', '--jobs', type=int, default=8)
    parser.add_argument('--verify', action='store_true', help='fail on historical hash mismatch')
    parser.add_argument('--platform', type=Path, help='image only: import system.bit and system.hdf')
    parser.add_argument('--firmware', type=Path, help='image only: import bl2, pmufw, bl31 and u-boot ELFs')
    parser.add_argument('--reuse', type=Path, help='image only: select archived platform and firmware by profile')
    args = parser.parse_intermixed_args()
    targets = args.targets or ['board', 'hw']
    if args.jobs < 1 or set(targets) - set(TARGETS) or len(set(targets)) != len(targets):
        parser.error('choose distinct targets and a positive job count')
    if len(HARDWARE.intersection(targets)) > 1:
        parser.error('select only one of hw, bit and image')
    case = CASES[args.profile]
    if args.reuse:
        if args.platform or args.firmware:
            parser.error('--reuse cannot be combined with --platform or --firmware')
        args.platform = args.reuse / case['hardware']
        args.firmware = args.reuse / 'firmware'
    if (args.platform or args.firmware) and 'image' not in targets:
        parser.error('external inputs require the image target')
    if args.verify and 'bit' in targets:
        parser.error('no reproducible bit-only reference, select image or omit --verify')
    for path in fpga.external_files(args):
        if not path.is_file() or not path.stat().st_size:
            parser.error(f'missing or empty input: {path}')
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
    groups = {'hardware' if t in HARDWARE else t for t in targets}
    export(args.profile, src, groups)
    report = dict(profile=args.profile, recipe=case, targets=targets, project=git('.', 'rev-parse', 'HEAD'),
                  sources=json.loads((src / 'revisions.json').read_text()), artifacts={}, status='building')
    report['external_inputs'] = {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in fpga.external_files(args)}
    report['project_modified'] = bool(git('.', 'status', '--porcelain', '--ignore-submodules=all'))
    report['jobs'] = args.jobs
    manifest = root / 'manifest.json'

    def save():
        manifest.write_text(json.dumps(report, indent=2) + '\n')

    save()
    try:
        if 'board' in targets:
            meson = network.board_meson()
            version = subprocess.check_output([meson, '--version'], text=True).strip()
            report['board_meson'] = {'command': meson, 'version': version}
            print(f'Board Meson {version} ({meson})', flush=True)
            report['compiler'] = subprocess.check_output(
                [network.ARM + 'gcc', '--version'], text=True).splitlines()[0]
        if 'peer' in targets:
            report['peer_compiler'] = subprocess.check_output(
                ['gcc', '--version'], text=True).splitlines()[0]
            report['peer_meson'] = subprocess.check_output(['meson', '--version'], text=True).strip()
        for target in targets:
            report['active_target'] = target
            save()
            print('Building', target, flush=True)
            work = root / target
            dest = work / 'bin'
            dest.mkdir(parents=True)
            if target in HARDWARE:
                outputs = fpga.build(case['hardware'], src / 'hardware/mpsoc', work, target, args)
                group = case['hardware']
            else:
                inputs = (case['build'], src / target, work, dest, args.jobs)
                if target == 'board':
                    outputs = network.board(*inputs, meson=meson)
                else:
                    outputs = network.peer(*inputs)
                    if (work / "toolchain.json").is_file():
                        report["peer_toolchain"] = json.loads((work / "toolchain.json").read_text())
                group = target
            for path in outputs:
                key = group + '/' + path.name
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                if key not in refs and (target not in HARDWARE or path.name in ('BOOT.bin', 'zynqmp.dtb')):
                    raise ValueError(f'Missing reference: {key}')
                match = sha == refs[key] if key in refs else None
                report['artifacts'][str(path.relative_to(root))] = dict(sha256=sha, matches=match)
                label = {None: 'BUILT', True: 'MATCH', False: 'DIFF'}[match]
                if match is None and path.name in {Path(p).name for p in report['external_inputs']}:
                    label = 'IMPORTED'
                print(label, path, sha, flush=True)
                if args.verify and match is False:
                    raise SystemExit('Historical fingerprint mismatch: ' + key)
        report.pop('active_target')
        report['status'] = 'built'
    except BaseException as error:
        report['error'] = str(error)
        report['status'] = 'failed'
        raise
    finally:
        save()


if __name__ == '__main__':
    main()
