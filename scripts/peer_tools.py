"""Assemble historical peer compilers in the build tree, without installing packages."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

from sources import ROOT

HASHES = ROOT / 'configs/peer-tools.sha256'


def check_tools(directory):
    files = {}
    for line in HASHES.read_text().splitlines():
        digest, name = line.split()
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'Compiler input checksum mismatch: {name}')
        files[name] = digest
    return files


def cores():
    """GCC -march=native records the L1 data cache size of the compiling core."""
    groups = {'48K': [], '32K': []}
    for cpu in sorted(os.sched_getaffinity(0)):
        cache = Path(f'/sys/devices/system/cpu/cpu{cpu}/cache/index0')
        if (cache / 'type').read_text().strip() == 'Data':
            size = (cache / 'size').read_text().strip()
            if size in groups:
                groups[size].append(cpu)
    return groups


def prepare(work, simple):
    """Use the peer bundle if present. An unpacked developer checkout can build natively."""
    default = ROOT.parent / 'peer-tools'
    if 'SKIO_PEER_TOOLS' not in os.environ and not default.is_dir():
        print('No peer tool bundle found. Using the host compiler.', flush=True)
        return None
    tools = Path(os.environ.get('SKIO_PEER_TOOLS', default)).resolve()
    files = check_tools(tools)
    cpus = cores()
    if not cpus['48K'] or (not simple and not cpus['32K']):
        raise ValueError(f'Expected the original hybrid traffic host CPU classes, got {cpus}')
    compiler = work / 'compiler'
    compiler.mkdir()
    for name in files:
        if name.endswith('.deb'):
            subprocess.run(['dpkg-deb', '-x', tools / name, compiler], check=True)
        elif simple:
            subprocess.run(['tar', '-xzf', tools / name, '-C', compiler,
                            'gcc-old/cc1', 'gcc-old/cc1plus'], check=True)

    # Compile the app with the historical frontend and startup objects. Keep
    # system paths for headers, which are visible in debug information.
    usr = compiler / 'usr'
    driver = usr / 'bin'
    for name in ['gcc', 'cc']:
        (driver / name).symlink_to('x86_64-linux-gnu-gcc-14')
    runtime = compiler / 'application'
    runtime.mkdir()
    (runtime / 'cc1').symlink_to(usr / 'libexec/gcc/x86_64-linux-gnu/14/cc1')
    for obj in (usr / 'lib/gcc/x86_64-linux-gnu/14').glob('crt*.o'):
        (runtime / obj.name).symlink_to(obj)

    root = Path(os.environ.get('SKIO_PEER_ROOT', Path('/data') / Path.home().name))
    if not root.is_absolute():
        raise ValueError('SKIO_PEER_ROOT must be absolute')
    version = subprocess.check_output([driver / 'gcc', '--version'], text=True).splitlines()[0]
    info = {'files': files, 'cpus': cpus, 'root': str(root), 'gcc': version}
    (work / 'toolchain.json').write_text(json.dumps(info, indent=2) + '\n')
    print(f'Isolated compiler {version}, CPUs by L1D {cpus}', flush=True)
    return root, cpus, driver, runtime


def compile_dperf(app, install, env, root, cpus, runtime):
    """Use upstream make flags and reproduce each translation unit's recorded tuning."""
    env['CFLAGS'] = (f'-ffile-prefix-map={app}={root}/dperf '
                     f'-ffile-prefix-map={install}={root}/build/x86/dpdk/install')
    command = ['make', '-Bn', 'CC=gcc', f'PKGCONF=pkg-config --define-variable=prefix={install}']
    lines = subprocess.check_output(command, cwd=app, env=env, text=True).splitlines()
    line, = [line for line in lines if line.startswith('gcc ')]
    args = shlex.split(line)
    start, end = args.index('src/main.c'), args.index('-o')
    flags = args[1:start]
    if not any(flag.startswith(f'-I{install}/') for flag in flags):
        raise ValueError('DPDK headers not found in the staged installation')
    # These units used the smaller L1D. The remaining units used the larger one.
    small = {'main', 'socket', 'config', 'client', 'mbuf_cache', 'udp', 'port', 'mbuf'}
    build = app / 'build'
    build.mkdir()
    objects = []
    gcc = ['gcc', f'-B{runtime}/', *flags]
    for src in args[start:end]:
        name = Path(src).stem
        cpu = cpus['32K' if name in small else '48K'][0]
        obj = build / (name + '.o')
        # Match GCC's implicit option for a single compile-and-link invocation.
        subprocess.run(['taskset', '-c', str(cpu), *gcc, '-foffload-options=-l_GCC_m',
                        '-c', src, '-o', obj], cwd=app, env=env, check=True)
        objects.append(obj)
    subprocess.run([*gcc, *objects, *args[end:]], cwd=app, env=env, check=True)
