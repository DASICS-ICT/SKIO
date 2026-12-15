"""Build the NF-PCIe platform in the exported MPSoC tree, never on the board."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import warnings

import implementation
from sources import ROOT, LOCK, REPOS, git

PROJECT = 'shell_nvme_nf-pcie'
FIRMWARE = ('bootstrap/fsbl/bl2.elf', 'bootstrap/pmufw/pmufw.elf',
            'software/arm-atf/bl31.elf', 'software/arm-uboot/u-boot.elf')


def checked(command, cwd, log, outputs, env=None, *, bootstrap=False):
    print(f'Running {log.stem}, log: {log}', flush=True)
    with log.open('w') as stream:
        subprocess.run(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
    # The original Vivado make rule pipes output through tee.
    with log.open(errors='replace') as stream:
        for line in stream:
            # intc_v3_12/data/intc.tcl prints this and returns normally on the
            # NF-PCIe design. Keep the diagnostic and require both firmware ELFs.
            if bootstrap and line.strip() == 'ERROR: unconnected interrupt pins in the design':
                warnings.warn(f'{log}: {line.strip()} (legacy HSI interrupt mapping)')
                continue
            if line.lstrip().startswith('ERROR:'):
                raise RuntimeError(f'{log}: {line.strip()}')
    for output in outputs:
        if not output.is_file() or not output.stat().st_size:
            raise RuntimeError(f'Missing {output}, inspect {log}')


def rtl(mp, variant, work):
    checker = mp / 'dbchecker'
    out = checker / 'build'
    out.mkdir()
    source = out / 'DBChecker.v'
    checked(['mill', '-i', 'playground.runMain', 'Elaborate', '--target-dir', out],
            checker, work / 'rtl.log', [source],
            env=dict(os.environ, DBCHECKER_VARIANT='offloading' if variant == 'offloading' else 'skio'))
    if variant == 'offloading':
        # FIRRTL source annotations contain the absolute export path.
        prefix = str(checker.resolve()).lstrip('/') + '/playground/src/'
        source.write_text(source.read_text().replace(prefix, 'playground/src/'))
    # Older integration projects read the generated file as Verilog.
    if variant not in ('skio', 'offloading'):
        subprocess.run(['sed', '-i', r's/\blogic\b/reg/g', source], check=True)
    wrapper = out / 'dbchecker_wrapper.v'
    shutil.copy2(checker / 'playground/src' / wrapper.name, wrapper)
    return [source, wrapper]


def make_args(platform):
    base = os.environ.get('SKIO_XILINX', '/opt/Xilinx_2020.2')
    return ['make', 'FPGA_PRJ=shell', 'FPGA_BD=nf-pcie', f'HW_PLATFORM={platform}',
            f'VIVADO_TOOL_BASE_HW={base}', f'VIVADO_TOOL_BASE_SW={base}']


def synthesize(mp, work, platform):
    dcp = mp / 'fpga/vivado_out' / PROJECT / 'shell_nvme/dcp'
    stages = [('dcp_gen', 'nvme pcie_ep', [dcp / 'pcie_ep.dcp']),
              ('prj_gen', 'nvme', [platform / 'system.hdf']),
              ('run_syn', 'nvme', [dcp / 'synth.dcp']),
              ('bit_gen', 'nvme', [dcp / 'route.dcp', platform / 'system.bit'])]
    env = dict(os.environ, AR_BRIDGE_EN='0', R_BRIDGE_EN='0')
    for stage, value, outputs in stages:
        checked([*make_args(platform), 'SHELL=/bin/bash', '.SHELLFLAGS=-o pipefail -c',
                 'FPGA_ACT=' + stage, 'FPGA_VAL=' + value,
                 f'VIVADO_PRJ_LOC={work / "projects"}', 'vivado_prj'],
                mp, work / (stage + '.log'), outputs, env)
    data = implementation.read(dcp.parent/'impl_rpt')
    (work/'implementation.json').write_text(json.dumps(data, indent=2)+'\n')
    if not data['setup_met']:
        warnings.warn(f"Vivado setup timing not met, WNS {data['wns_ns']} ns. See {dcp.parent/'impl_rpt'}")


def firmware(mp, variant, work, platform, dtb):
    for component in ['atf', 'uboot']:
        repo = 'software/' + component
        sha = git(REPOS['mpsoc'], 'rev-parse', LOCK['mpsoc'][variant] + ':' + repo)
        dest = mp / repo
        dest.mkdir(exist_ok=True)
        with subprocess.Popen(['git', '-C', ROOT / REPOS['mpsoc'] / repo, 'archive', sha],
                              stdout=subprocess.PIPE) as archive:
            subprocess.run(['tar', '-xf', '-', '-C', dest], stdin=archive.stdout, check=True)
            if archive.wait():
                raise RuntimeError(f'Cannot export {repo} at {sha}')
    cmd = make_args(platform) + ['FPGA_VAL=nvme']
    checked([*cmd, 'fsbl', 'pmufw'], mp, work / 'bootstrap.log',
            [mp / f for f in FIRMWARE[:2]], bootstrap=True)
    # Pass the measured DTS variant directly to U-Boot instead of regenerating it.
    install = mp / 'ready_for_download' / PROJECT
    install.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dtb, install)
    checked([*cmd, '-o', 'dt', 'atf', 'uboot'], mp, work / 'firmware.log',
            [mp / f for f in FIRMWARE[2:]])


def package(mp, dest):
    init = mp / 'bootstrap/scripts/cache_coherent.init'
    shutil.copy2(init, dest)
    bif = dest / 'boot_gen.bif'
    bif.write_text("""the_ROM_image:
{
    [init] cache_coherent.init
    [fsbl_config] a53_x64
    [bootloader] bl2.elf
    [destination_cpu = pmu] pmufw.elf
    [destination_device = pl] system.bit
    [destination_cpu = a53-0, exception_level = el-3, trustzone] bl31.elf
    [destination_cpu = a53-0, exception_level = el-2] u-boot.elf
}
""")
    boot = dest / 'BOOT.bin'
    checked(['bootgen', '-arch', 'zynqmp', '-image', bif.name, '-o', boot.name],
            dest, dest.parent / 'bootgen.log', [boot])
    return boot


def external_files(args):
    if args.platform:
        yield args.platform / 'system.bit'
        if not args.firmware:
            yield args.platform / 'system.hdf'
    if args.firmware:
        for rel in FIRMWARE:
            yield args.firmware / Path(rel).name


def build(variant, mp, work, target, args):
    dest = work / 'bin'
    outputs = []
    dtb = dest / 'zynqmp.dtb'
    if target != 'bit':
        checked(['bash', ROOT / 'scripts/build-dtb.sh', variant, dest], ROOT, work / 'dtb.log', [dtb])
        outputs.append(dtb)
    if args.platform:
        shutil.copy2(args.platform / 'system.bit', dest)
        if not args.firmware:
            shutil.copy2(args.platform / 'system.hdf', dest)
    else:
        outputs.extend(rtl(mp, variant, work))
        if target == 'hw':
            return outputs
        synthesize(mp, work, dest)
    outputs.append(dest / 'system.bit')
    if (dest / 'system.hdf').is_file():
        outputs.append(dest / 'system.hdf')
    if target == 'image':
        if not args.firmware:
            firmware(mp, variant, work, dest, dtb)
        for rel in FIRMWARE:
            source = args.firmware / Path(rel).name if args.firmware else mp / rel
            outputs.append(Path(shutil.copy2(source, dest)))
        outputs.append(package(mp, dest))
    return outputs
