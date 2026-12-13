"""Prepare, collect and verify the read-only Figure 6 workloads."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess as sp
import tempfile

from storage_build import CONFIG, ROOT, TOOL, digest
from storage_worker import check_state, fio_config, require

MODES = CONFIG['modes']
JOBS = CONFIG['workloads']


def options(workload):
    rw, bs, runtime = JOBS[workload]
    require(rw in ('read', 'randread') and re.fullmatch(r'[1-9][0-9]*k', bs), 'Invalid job')
    return dict(thread=1, group_reporting=1, direct=1, verify=0, bs=bs, rw=rw,
                iodepth=int(CONFIG['qd']), numjobs=1, time_based=1,
                ramp_time=int(CONFIG['ramp_seconds']), runtime=int(runtime))


def check(build):
    build = build.resolve()
    sp.run(['sha256sum', '--quiet', '-c', 'SHA256SUMS'], cwd=build, check=True)
    manifest = json.loads((build / 'manifest.json').read_text())
    require(manifest['config'] == CONFIG, 'Changed storage configuration')
    qemu = ['qemu-aarch64', '-L', build / TOOL / 'aarch64-none-linux-gnu/libc',
            '-E', f'LD_LIBRARY_PATH={build}/lib', '-E', f'OPENSSL_CONF={build}/lib/openssl.cnf',
            build / 'bin/fio', '--readonly', '--parse-only']
    with tempfile.TemporaryDirectory() as temp:
        conf = Path(temp) / 'job.fio'
        for mode in manifest['modes']:
            engine = build / 'bin' / ('spdk_nvme_' + mode)
            for workload in JOBS:
                conf.write_text(fio_config(engine, options(workload)))
                sp.run([*qemu, conf], check=True, timeout=30)
            print(f'{mode} parsed {len(JOBS)} read workloads under QEMU')


def metric(raw, workload):
    start = re.search(r'(?m)^\{', raw)
    require(start, 'Missing fio JSON')
    data, _ = json.JSONDecoder().raw_decode(raw[start.start():])
    for key, value in options(workload).items():
        require(data['global options'][key] == str(value), f'Unexpected {key}')
    job, = data['jobs']
    require(job['job options']['filename'] == 'trtype=PCIe traddr=0000.01.00.0 ns=1',
            'Unexpected NVMe target')
    read = job['read']
    require(job['error'] == 0 and read['io_bytes'] > 0, 'fio read failure')
    require(not any(job[k]['io_bytes'] for k in ('write', 'trim')), 'Write or trim detected')
    require(read['runtime'] >= JOBS[workload][2] * 1000 - 50, 'Incomplete measurement')
    return read['iops'] / 1000 if workload == 'rr' else read['bw_bytes'] / 1048576


def summary(rows, historic=False):
    grouped = defaultdict(list)
    for mode, workload, value in rows:
        grouped[workload, mode].append(value)
    require(grouped, 'No samples')
    values = {}
    for (job, mode), samples in sorted(grouped.items()):
        unit = 'KIOPS' if job == 'rr' else 'MiB/s'
        value = statistics.median(samples)
        values[job, mode] = value
        ref = CONFIG['reference'][job][mode]
        deviation = value / ref - 1
        print(f'{job:8} {mode:8} n={len(samples)} {value:.3f} {unit} '
              f'ref={ref} deviation={deviation:+.2%}')
        if historic:
            require(round(value, 3 if job == 'rr' else 2) == ref, 'Archive mismatch')
    for job in JOBS:
        if (job, 'skio-c') in values and (job, 'idmauth') in values:
            print(f"{job} SKIO-C/iDMAAUTH = {values[job,'skio-c']/values[job,'idmauth']:.4f}x")
    if not historic and any(abs(value / CONFIG['reference'][job][mode] - 1) > 0.05
                            for (job, mode), value in values.items()):
        raise SystemExit('A median differs by more than 5% from Figure 6')


def history(path):
    sp.run(['sha256sum', '--quiet', '-c', 'SHA256SUMS'], cwd=path, check=True)
    rows = []
    for mode in MODES:
        for job in JOBS:
            raw = (path / f'{mode}_{job}.log').read_text()
            if mode.startswith('skio'):
                registers = {k: int(v, 16) for k, v in re.findall(r'REG (\w+) (0x\w+)', raw)}
                require('FIO_EXIT_STATUS=0' in raw and registers['en'] == 3
                        and registers['mmio_delay'] == 19 and registers['refill_cfg'] == 1
                        and registers['err_count'] == 0, 'Register or exit status mismatch')
                value = metric(raw, job)
            else:
                # Only the textual fio summary survives for these two baselines.
                require(re.search(r'err=\s*0:', raw) and 'iodepth=64' in raw
                        and re.search(r'issued rwts: total=[1-9]\d*,0,0,0 ', raw), 'Bad fio output')
                pattern = r'read: IOPS=([.\d]+)k,' if job == 'rr' else r'READ: bw=([.\d]+)MiB/s'
                value = float(re.search(pattern, raw).group(1))
            rows.append((mode, job, value))
    print('Historical text-only Native and iDMAAUTH have no MMIO snapshots.')
    summary(rows, True)


def samples(path):
    sp.run(['sha256sum', '--quiet', '-c', 'SHA256SUMS'], cwd=path, check=True)
    settings = json.loads((path / 'settings.json').read_text())
    mode, job = settings['mode'], settings['workload']
    records = [json.loads(line) for line in (path / 'raw.jsonl').read_text().splitlines()]
    require([r.get('run') for r in records] ==
            [None] * 3 + list(range(1, settings['runs'] + 1)), 'Missing samples')
    require(records[0]['pci']['device'] == '0x3500', 'Wrong SSD')
    check_state(records[1]['before'], 0, CONFIG['mmio_delay'])
    for row in records[3:]:
        require('spdk_nvme_' + mode in row['log'], 'Unexpected NVMe engine')
        require(row['rc'] == 0 and len(row['samples']) == 2, 'Incomplete run')
        check_state(row['after'], 0, CONFIG['mmio_delay'])
        for state in row['samples']:
            check_state(state, MODES[mode]['enable'], CONFIG['mmio_delay'])
        yield mode, job, metric(row['log'], job)


def fingerprints(path, paths):
    (path / 'SHA256SUMS').write_text(''.join(f'{digest(path / name)}  {name}\n' for name in paths))


def run(args):
    require(args.runs > 0 and not args.host.startswith('-'), 'Invalid host or run count')
    sp.run(['sha256sum', '--quiet', '-c', 'SHA256SUMS'], cwd=args.build, check=True)
    manifest = json.loads((args.build / 'manifest.json').read_text())
    mode = MODES[args.mode]
    require(args.mode in manifest['modes'] and manifest['config'] == CONFIG,
            'Missing mode or changed storage configuration')
    if args.image:
        image = json.loads((args.image / 'manifest.json').read_text())
        require(image['recipe']['hardware'] == mode['hardware'] and image['status'] == 'built',
                'Wrong hardware variant')
        images = {n: image['artifacts']['image/bin/' + n]['sha256']
                  for n in ('BOOT.bin', 'zynqmp.dtb')}
    else:
        refs = {k: v for v, k in (l.split() for l in
                                  (ROOT / 'configs/reference.sha256').read_text().splitlines())}
        images = {n: refs[mode['hardware'] + '/' + n] for n in ('BOOT.bin', 'zynqmp.dtb')}
    settings = dict(mode=args.mode, prepare=args.prepare, images=images, runs=args.runs,
                    enable=mode['enable'], workload=args.workload, options=options(args.workload),
                    delay=CONFIG['mmio_delay'])
    args.out.mkdir(parents=True)
    (args.out / 'settings.json').write_text(json.dumps(settings, indent=2) + '\n')
    shutil.copy2(args.build / 'manifest.json', args.out / 'manifest.json')
    worker = Path(__file__).with_name('storage_worker.py').read_text()
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as payload:
        stage = Path(folder)
        (stage / 'lib').mkdir()
        for name in manifest['artifacts']:
            if Path(name).parent == Path('lib'):
                shutil.copy2(args.build / name, stage / name)
        (stage / 'bin').mkdir()
        for name in ('fio', 'spdk_nvme_' + args.mode):
            shutil.copy2(args.build / 'bin' / name, stage / 'bin' / name)
        shutil.copy2(args.out / 'settings.json', stage / 'settings.json')
        fingerprints(stage, sorted(p.relative_to(stage) for p in stage.rglob('*') if p.is_file()))
        sp.run(['tar', 'cf', '-', '.'], cwd=stage, stdout=payload, check=True)
        payload.seek(0)
        with (args.out / 'raw.jsonl').open('xb') as out, (args.out / 'stderr.log').open('xb') as err:
            sp.run(['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
                    '-oConnectTimeout=10', args.host, 'python3 -c ' + shlex.quote(worker)],
                   stdin=payload, stdout=out, stderr=err, check=True, timeout=100 + 90 * args.runs)
    fingerprints(args.out, ['manifest.json', 'settings.json', 'raw.jsonl', 'stderr.log'])
    summary(samples(args.out))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='command', required=True)
    test = sub.add_parser('run', help='SSH to a prepared MPSoC with NVMe attached')
    test.add_argument('--host', required=True)
    test.add_argument('--build', type=Path, required=True)
    test.add_argument('--prepare', action='store_true',
                      help='temporarily set 4096 huge pages, refill mode and MMIO delay')
    test.add_argument('--image', type=Path, help='optional fresh image build root')
    test.add_argument('--mode', choices=MODES, required=True)
    test.add_argument('--workload', choices=JOBS, default='sr_16k')
    test.add_argument('--runs', type=int, default=3)
    test.add_argument('--out', required=True, type=Path)
    sub.add_parser('history').add_argument('archive', type=Path)
    sub.add_parser('check').add_argument('build', type=Path)
    sub.add_parser('analyze').add_argument('results', nargs='+', type=Path)
    args = ap.parse_args()
    if args.command == 'check':
        check(args.build)
    elif args.command == 'history':
        history(args.archive)
    elif args.command == 'run':
        run(args)
    else:
        require(len({p.resolve() for p in args.results}) == len(args.results), 'Duplicate result')
        summary(row for folder in args.results for row in samples(folder))


if __name__ == '__main__':
    main()
