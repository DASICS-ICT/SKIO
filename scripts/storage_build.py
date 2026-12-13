"""Isolated ARM fio + SPDK NVMe builds for Figure 6."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from sources import LOCK, ROOT, git

CONFIG = json.loads((ROOT / 'configs/storage.json').read_text())
TOOL = 'gcc-arm-10.2-2020.11-x86_64-aarch64-none-linux-gnu'
LIBS = ('libnuma.so.1', 'libbsd.so.0', 'libmd.so.0', 'libaio.so.1', 'libuuid.so.1',
        'libcrypto.so.4', 'libssl.so.4')
DRIVER = 'lib/nvme/nvme_pcie_common.c'
# Stable, installation-independent path strings in diagnostics and PMD lookup.
# Keep the original prefix length to preserve ARM instruction offsets.
PREFIX = Path('/opt/skio/experiment/arm64/apps')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for buf in iter(lambda: f.read(1048576), b''):
            h.update(buf)
    return h.hexdigest()


def export(repo, revision, dest, *files):
    dest.mkdir(parents=True, exist_ok=True)
    with sp.Popen(['git', '-C', ROOT / repo, 'archive', revision, *files],
                  stdout=sp.PIPE) as archive:
        sp.run(['tar', '-xf', '-', '-C', dest], stdin=archive.stdout, check=True)
        if archive.wait():
            raise RuntimeError(f'Failed exporting {repo} {revision}')


def run(cwd, log, env, *commands):
    print(f'Building {log.stem}, log {log}', flush=True)
    with log.open('x') as stream:
        for command in commands:
            sp.run(command, cwd=cwd, env=env, check=True, stdout=stream, stderr=sp.STDOUT)


def build_dpdk(work, spdk, dpdk, env, jobs, base_path):
    src, target = work / 'src', work / 'src/build-arm64'
    export('software/dpdk', dpdk, src)
    prefix = base_path / 'spdk/dpdk-install'
    scripts = spdk / 'scripts'
    flags = ['-Denable_dbchecker=true', '-Ddisable_apps=*', '-Dtests=false']
    if dpdk == LOCK['dpdk']['baseline/idmauth']:
        # The June build used the same GCC 9.2 cross file as the network DPDK.
        cross = ROOT / 'configs/cross-arm64.ini'
        flags += ['-Denable_drivers=bus/pci,mempool/ring,power/*']
    else:
        cross = scripts / 'spdk_arm64_gcc10.ini'
        flags += ['-Dplatform=generic', '-Denable_cdma=false', '--buildtype', 'release',
                  '-Denable_libs=dbchecker,platform_vfio_helper',
                  '-Denable_drivers=bus/pci,mempool/ring']
    run(work, work / 'dpdk.log', dict(env, PATH=f"{scripts}:{env['PATH']}"),
        ['meson', 'setup', target, src, '--cross-file', cross,
         '--prefix', prefix, '--libdir', 'lib', *flags],
        ['ninja', '-C', target, '-j', str(jobs)],
        ['meson', 'install', '-C', target, '--no-rebuild', '--destdir', work / 'stage'])
    install = work / 'stage' / prefix.relative_to('/')
    for pc in (install / 'lib/pkgconfig').glob('*.pc'):
        pc.write_text(pc.read_text().replace(f'prefix={prefix}', f'prefix={install}'))
    return install


def build(root, args):
    archive = args.toolchain.resolve()
    if digest(archive) != CONFIG['toolchain_sha256']:
        raise ValueError('Unexpected storage compiler archive digest')
    sp.run(['tar', 'xzf', archive, '-C', root], check=True)
    gcc = root / TOOL
    env = dict(os.environ, CCACHE_DISABLE='1', GIT_CEILING_DIRECTORIES=str(root),
               BUILD_JOBS=str(args.jobs), SKIO_ARM_GCC=str(gcc))
    for name in ('CFLAGS', 'CXXFLAGS', 'LDFLAGS', 'PKG_CONFIG_PATH', 'PKG_CONFIG_LIBDIR',
                 'PKG_CONFIG_SYSROOT_DIR', 'DESTDIR', 'CC', 'LD', 'AR', 'CXX',
                 'CONFIG_ISAL', 'CONFIG_ISAL_CRYPTO', 'MAKEFLAGS', 'GIT_DIR', 'GIT_WORK_TREE'):
        env.pop(name, None)
    meson = Path.home() / 'miniconda3/envs/dpdk/bin'
    env['PATH'] = f"{gcc}/bin:{meson}:{env['PATH']}"
    src, lib, bin_dir = root / 'fio', root / 'lib', root / 'bin'
    lib.mkdir()
    bin_dir.mkdir()
    for name in (*LIBS, 'openssl.cnf'):
        shutil.copy2(gcc / 'aarch64-none-linux-gnu/libc/usr/lib' / name, lib / name)
    fio = LOCK['fio']['master']
    export('software/fio', fio, src)
    version = git('software/fio', 'describe', '--match', 'fio-[0-9]*', '--abbrev=4', fio)
    (src / 'version').write_text(version + '\n')
    run(src, root / 'fio.log', env, ['./configure', '--prefix=build', '--cc=aarch64-linux-gnu-gcc'],
        ['make', '-j', str(args.jobs), 'fio'])
    shutil.copy2(src / 'fio', bin_dir / 'fio')
    base = LOCK['spdk']['skio']
    repos = ('isa-l', 'isa-l-crypto', 'dpdk')
    pins = {r: git('software/spdk', 'rev-parse', base + ':' + r) for r in repos}
    report = dict(project=git('.', 'rev-parse', 'HEAD'), config=CONFIG, fio=fio,
                  fio_version=version, spdk=base, submodules=pins, modes={}, tools={})
    for tool in ('aarch64-linux-gnu-gcc', 'aarch64-none-linux-gnu-gcc', 'meson', 'ninja'):
        report['tools'][tool] = sp.check_output([tool, '--version'], env=env,
                                                text=True).splitlines()[0]
    libraries = {}
    modes = list(CONFIG['modes']) if args.mode == 'all' else [args.mode]
    if 'idmauth' in modes:
        modes.append('idmauth-original')
    for mode in modes:
        original = mode == 'idmauth-original'
        spec = CONFIG['modes']['idmauth' if original else mode]
        dest = root / mode
        spdk = dest / 'spdk'
        nvme = LOCK['spdk'][spec['driver']]
        if original:
            # The archived experiment linked VFIO support from a local env.mk change.
            export('software/spdk', nvme, spdk)
            export('software/spdk', base, spdk, 'scripts/arm_cross_compile.sh', 'lib/env_dpdk/env.mk')
        else:
            export('software/spdk', base, spdk)
        for repo in ('isa-l', 'isa-l-crypto'):
            export('software/spdk/' + repo, pins[repo], spdk / repo)
        dpdk = pins['dpdk']
        base_path = PREFIX
        if nvme != base:
            # The old driver uses the generic iDMAAUTH API. Keep the VFIO link and
            # EAL cleanup order from the working SKIO environment.
            if not original:
                export('software/spdk', nvme, spdk, DRIVER)
            dpdk = LOCK['dpdk'][spec['driver']]
            base_path = PREFIX.with_name('storage')
        if dpdk not in libraries:
            libraries[dpdk] = build_dpdk(root / dpdk[:12], spdk, dpdk,
                                          env, args.jobs, base_path)
        (spdk / 'dpdk-install').symlink_to(libraries[dpdk], target_is_directory=True)
        (dest / 'fio').symlink_to(src, target_is_directory=True)
        (dest / 'cross_compiling').mkdir()
        (dest / 'cross_compiling' / TOOL).symlink_to(gcc, target_is_directory=True)
        flags = f"{spec['cflags']} -ffile-prefix-map={dest}={base_path}"
        compiler_env = dict(env)
        if nvme != base:
            compiler_env.update(CONFIG_ISAL='n', CONFIG_ISAL_CRYPTO='n')
        if original:
            flags += f' -DSPDK_GIT_COMMIT={nvme[:9]}'
        run(dest, root / (mode + '.log'), dict(compiler_env, SPDK_EXTRA_CFLAGS=flags),
            ['bash', spdk / 'scripts/arm_cross_compile.sh', '--spdk-only'])
        plugin = bin_dir / ('spdk_nvme_' + mode)
        shutil.copy2(spdk / 'build/fio/spdk_nvme', plugin)
        if original:
            report['archive_only'] = dict(spdk=nvme, dpdk=dpdk, plugin=plugin.name)
        else:
            report['modes'][mode] = dict(nvme=nvme, dpdk=dpdk, flags=spec['cflags'])
    paths = sorted([*bin_dir.iterdir(), *lib.iterdir()])
    for path in paths:
        if path.suffix != '.cnf':
            header = sp.check_output(['readelf', '-h', path], text=True)
            if 'AArch64' not in header:
                raise RuntimeError(f'Not AArch64: {path}')
    report['text_sha256'] = {}
    refs = {name: sha for sha, name in (line.split() for line in
            (ROOT / 'configs/storage-text.sha256').read_text().splitlines())}
    for path in bin_dir.iterdir():
        code = sp.check_output(['aarch64-linux-gnu-objcopy', '-j', '.text', '-O', 'binary',
                                path, '/dev/stdout'])
        if not code:
            raise RuntimeError(f'Missing .text: {path}')
        actual = hashlib.sha256(code).hexdigest()
        report['text_sha256'][path.name] = actual
        if args.verify and path.name != 'spdk_nvme_idmauth':
            if refs[path.name.removesuffix('-original')] != actual:
                raise RuntimeError(f'Historical instruction section mismatch: {path.name}')
            print(f'MATCH .text {path.name} {actual}', flush=True)
    if args.verify:
        qemu = ['qemu-aarch64', '-L', gcc / 'aarch64-none-linux-gnu/libc',
                '-E', f'LD_LIBRARY_PATH={lib}', '-E', f'OPENSSL_CONF={lib}/openssl.cnf',
                bin_dir / 'fio', '--readonly']
        if sp.check_output(qemu + ['--version'], text=True).strip() != version:
            raise RuntimeError('fio version mismatch')
        for mode in modes:
            plugin = bin_dir / ('spdk_nvme_' + mode)
            help_text = sp.check_output(qemu + [f'--enghelp={plugin}'], text=True)
            if 'enable_wrr' not in help_text:
                raise RuntimeError(f'SPDK plugin not loaded: {plugin}')
            print(f'ARM fio engine loaded under QEMU: {mode}')
        report['qemu'] = 'fio version and NVMe engine options verified'
    report['artifacts'] = {str(p.relative_to(root)): digest(p) for p in paths}
    (root / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    (root / 'SHA256SUMS').write_text(''.join(f'{digest(p)}  {p.relative_to(root)}\n'
                                            for p in [*paths, root / 'manifest.json']))
    print(f'Storage programs ready in {bin_dir}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--mode', choices=['all', *CONFIG['modes']], default='all')
    ap.add_argument('--out', type=Path)
    ap.add_argument('--verify', action='store_true', help='verify historic .text and load ARM plugins under QEMU')
    ap.add_argument('-j', '--jobs', type=int, default=8)
    ap.add_argument('--toolchain', type=Path,
                    default=ROOT.parent / 'SKIO-archive/verification/storage-local/arm-gcc10.tar.gz')
    args = ap.parse_args()
    if args.jobs < 1:
        ap.error('jobs must be positive')
    if args.out:
        root = args.out.resolve()
        root.mkdir(parents=True)
    else:
        (ROOT / 'build').mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix='storage-', dir=ROOT / 'build'))
    print(f'Output: {root}', flush=True)
    if any(c.isspace() for c in str(root)):
        ap.error('use a path without whitespace')
    build(root, args)


if __name__ == '__main__':
    main()
