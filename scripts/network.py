"""Network application builds. All installation prefixes are staged under work."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess

import peer_tools
from sources import ROOT

ARM = 'aarch64-linux-gnu-'


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def board_meson():
    override = os.environ.get('SKIO_BOARD_MESON')
    if override:
        return override
    # The reference ARM builds used Meson 1.9.1. Keep native peer tooling independent.
    for tool in [shutil.which('meson'), Path.home() / 'miniconda3/envs/dpdk/bin/meson']:
        if tool and os.access(tool, os.X_OK):
            if subprocess.check_output([tool, '--version'], text=True).strip() == '1.9.1':
                return str(tool)
    return 'meson'


def setup(work, src, jobs, flags, *, target=None, prefix=None, env=None, build=None, meson='meson'):
    build = build or work / 'dpdk-build'
    options = ['--prefix', prefix] if prefix else []
    run(meson, 'setup', build, src, *flags, *options, env=env)
    run('ninja', '-C', build, '-j', str(jobs), *([target] if target else []), env=env)
    if target:
        return build / target
    run(meson, 'install', '--no-rebuild', '-C', build, '--destdir', work / 'stage', env=env)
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


def board(recipe, src, work, dest, jobs, meson):
    flags = ['--cross-file', ROOT / 'configs/cross-arm64.ini']
    original = Path(recipe['root']).expanduser()
    output = dest / recipe['output']
    if recipe['kind'] == 'simpleperf':
        # DWARF contains the relative path from dpdk-build to dpdk-src.
        (src / 'dpdk').rename(work / 'dpdk-src')
        mode = '-Denable_offloading=true' if recipe.get('offloading') else '-Denable_dbchecker=true'
        flags += ['-Dc_args=-fdebug-prefix-map=' + str(work) + '=' + str(original),
                  mode, '-Dbuildtype=debugoptimized', '-Doptimization=3',
                  '-Ddefault_library=static', '-Dexamples=simpleperf', '-Dtests=false',
                  '-Denable_drivers=net/intel/ixgbe,mempool/ring,bus/pci,bus/vdev,bus/platform']
        binary = setup(work, work / 'dpdk-src', jobs, flags, target='examples/dpdk-simpleperf',
                       meson=meson)
        shutil.copy2(binary, output)
        return [output]

    diag = recipe['kind'] == 'diagnostic'
    if diag or recipe['checker']:
        flags.append('-Denable_dbchecker=true')
    if diag or recipe['strip']:
        flags.append('-Dbuildtype=release')
    prefix = Path(recipe['prefix']).expanduser()
    # DPDK embeds __FILE__ relative to the Meson build directory, even after strip.
    if diag or recipe['strip']:
        source, build = work / 'dpdk-src', work / 'dpdk-build'
    else:
        source, build = work / 'dpdk', work / 'build/arm64/dpdk/build'
    (src / 'dpdk').rename(source)
    install = setup(work, source, jobs, flags, prefix=prefix, build=build, meson=meson)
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


def peer(recipe, src, work, dest, jobs):
    """Native build on the traffic host. No SSH or traffic generation."""
    env = os.environ.copy()
    dpdk = src / 'dpdk'
    simple = recipe['kind'] == 'simpleperf'
    tools = peer_tools.prepare(work, simple)
    task = []
    cc = ['cc']
    if tools:
        root, cpus, driver, runtime = tools
        for key in ('CC', 'CXX'):
            env.pop(key, None)
        cc.append(f'-B{runtime}/')
    if simple:
        old = str(root / 'fpga_eval/dpdk') if tools else str(dpdk)
        frontend = env.get('SKIO_DPDK_GCC')
        if tools:
            frontend = work / 'compiler/gcc-old'
            task = ['taskset', '-c', ','.join(map(str, cpus['48K']))]
        if frontend:
            env.update(CC=f'gcc-14 -B{frontend}/', CXX=f'g++-14 -B{frontend}/')
        build = dpdk / 'build'
        run(*task, 'meson', 'setup', build, dpdk, '-Dexamples=all', env=env)
        listing = subprocess.check_output(['ninja', '-C', build, '-t', 'targets', 'all'], text=True)
        archives = [s.split(':')[0] for s in listing.splitlines()
                    if s.startswith(('lib/librte_', 'drivers/librte_')) and '.a:' in s]
        if not archives:
            raise ValueError('No DPDK static targets found')
        run(*task, 'ninja', '-j', str(jobs), '-C', build, *archives, env=env)
        app = src / 'application/examples/simpleperf'
        pc = build / 'meson-uninstalled'
        if not (pc / 'libdpdk-uninstalled.pc').is_file():
            raise FileNotFoundError(pc / 'libdpdk-uninstalled.pc')
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', '--static', 'libdpdk'],
                                        env=dict(os.environ, PKG_CONFIG_PATH=str(pc)), text=True)
        output = dest / 'simpleperf-peer.debug'
        old = os.environ.get('SKIO_PEER_SOURCE', old)
        run(*task, *cc, '-D_GNU_SOURCE', '-DALLOW_EXPERIMENTAL_API', '-O3', '-g',
            f'-fdebug-prefix-map={app}=/tmp/dbchecker-simpleperf-20261007',
            f'-fdebug-prefix-map={dpdk}={old}', 'simpleperf.c', '-o', output,
            *shlex.split(flags), '-lm', cwd=app)
    else:
        # DPDK embeds the relative path from this out-of-tree build to source.
        prefix = (root / 'build/x86/dpdk/install') if tools else Path('/opt/skio/dpdk')
        source = work / 'dpdk'
        dpdk.rename(source)
        if tools:
            env.update(PATH=f"{driver}:{env['PATH']}", PYTHONDONTWRITEBYTECODE='1')
        install = setup(work, source, jobs, [], prefix=prefix, env=env,
                        build=work / 'build/x86/dpdk/build')
        app = src / 'dperf'
        if tools:
            peer_tools.compile_dperf(app, install, pkg_env(install), root, cpus, runtime)
        else:
            run('make', '-B', 'CC=gcc', f'PKGCONF=pkg-config --define-variable=prefix={install}',
                cwd=app, env=pkg_env(install))
        output = dest / 'dperf-peer'
        shutil.copy2(app / 'build/dperf', output)
    return [output]
