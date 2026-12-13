"""Network application builds. All installation prefixes are staged under work."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from sources import ROOT

ARM = 'aarch64-linux-gnu-'


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def setup(work, src, jobs, flags, *, target=None, prefix=None, env=None):
    build = work / 'dpdk-build'
    options = ['--prefix', prefix] if prefix else []
    run('meson', 'setup', build, src, *flags, *options, env=env)
    run('ninja', '-C', build, '-j', str(jobs), *([target] if target else []), env=env)
    if target:
        return build / target
    run('meson', 'install', '--no-rebuild', '-C', build, '--destdir', work / 'stage', env=env)
    return work / 'stage' / prefix.relative_to('/')


def pkg_env(install):
    pc, = install.rglob('libdpdk.pc')
    return dict(os.environ, PKG_CONFIG_PATH=str(pc.parent))


def diagnostic(app, install, env):
    def pkg(flag):
        return shlex.split(subprocess.check_output(
            ['pkg-config', '--define-variable=prefix=' + str(install), '--static', flag, 'libdpdk'],
            text=True, env=env))

    obj, lib = app / 'dbchecker.o', app / 'libdiagnostic.a'
    run(ARM + 'gcc', '-O3', '-fPIC', *pkg('--cflags'), '-c', app / 'rte_dbchecker.c', '-o', obj)
    run(ARM + 'ar', 'rcs', lib, obj)
    libs = pkg('--libs')
    if libs.count('-l:librte_dbchecker.a') != 1:
        raise ValueError('Expected exactly one static DBChecker library')
    libs[libs.index('-l:librte_dbchecker.a')] = str(lib)
    libs.extend(['-lpthread', '-lrte_net_bond', '-lrte_bus_pci', '-lrte_bus_vdev'])
    return 'LDFLAGS=' + shlex.join(libs)


def board(recipe, src, work, dest, jobs):
    flags = ['--cross-file', ROOT / 'configs/cross-arm64.ini']
    original = Path(recipe['root']).expanduser()
    output = dest / recipe['output']
    if recipe['kind'] == 'simpleperf':
        # DWARF contains the relative path from dpdk-build to dpdk-src.
        (src / 'dpdk').rename(work / 'dpdk-src')
        flags += ['-Dc_args=-fdebug-prefix-map=' + str(work) + '=' + str(original),
                  '-Denable_dbchecker=true', '-Dbuildtype=debugoptimized', '-Doptimization=3',
                  '-Ddefault_library=static', '-Dexamples=simpleperf', '-Dtests=false',
                  '-Denable_drivers=net/intel/ixgbe,mempool/ring,bus/pci,bus/vdev,bus/platform']
        binary = setup(work, work / 'dpdk-src', jobs, flags, target='examples/dpdk-simpleperf')
        shutil.copy2(binary, output)
        return [output]

    diag = recipe['kind'] == 'diagnostic'
    if diag or recipe['checker']:
        flags.append('-Denable_dbchecker=true')
    if diag or recipe['strip']:
        flags.append('-Dbuildtype=release')
    prefix = Path(recipe['prefix']).expanduser()
    install = setup(work, src / 'dpdk', jobs, flags, prefix=prefix)
    app = src / 'dperf'
    env = pkg_env(install)
    env['CFLAGS'] = f'-fdebug-prefix-map={install}={prefix} -fdebug-prefix-map={app}={original}'
    args = [diagnostic(app, install, env)] if diag else []
    run('make', '-B', 'CC=' + ARM + 'gcc', f'PKGCONF=pkg-config --define-variable=prefix={install}',
        *args, cwd=app, env=env)
    binary = app / 'build/dperf'
    shutil.copy2(binary, output)
    if diag or recipe['strip']:
        shutil.copy2(binary, str(output) + '.debug')
        run(ARM + 'strip', output)
    if recipe.get('barrier_control'):
        run('python3', ROOT / 'scripts/barrier-off.py', dest.parent)
        return [output, dest / 'dperf-breakdown-off']
    return [output]
