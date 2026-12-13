"""Private board-side worker. Accept only a preconfigured NVMe namespace."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import tempfile
import time

SSD = Path('/sys/bus/pci/devices/0000:01:00.0')
HP = Path('/sys/kernel/mm/hugepages/hugepages-2048kB')


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def read(path):
    return Path(path).read_text().strip()


def reg(offset):
    return int(sp.check_output(['busybox', 'devmem', hex(offset), '32']), 16)


def snapshot(auth):
    state = dict(enable=reg(0x81000000), delay=reg(0x81800000),
                 errors=reg(0x81000010 if auth else 0x8100001c), clock=reg(0xff5e00c4))
    if not auth:
        state['refill'] = reg(0x8100002c)
    return state


def probe(settings):
    require(socket.gethostname() == 'mpsoc', 'Unexpected machine')
    info = {k: read(SSD / k) for k in ('class', 'vendor', 'device', 'current_link_speed',
                                        'current_link_width')}
    print(json.dumps(dict(pci=info)), flush=True)
    require(info['class'] == '0x010802' and info['vendor'] == '0x1e95'
            and info['device'] == '0x3500', 'Expected CA5-8D256 NVMe, not a NIC')
    require((SSD / 'driver').resolve().name == 'vfio-pci', 'NVMe not bound to vfio-pci')
    require(info['current_link_speed'].startswith('8 GT/s') and info['current_link_width'] == '4',
            'Expected PCIe Gen3 x4')
    require(sp.check_output(['findmnt', '-n', '-o', 'SOURCE', '/mnt']).strip()
            == b'/dev/mmcblk0p1', 'Expected mounted boot partition')
    for name, expected in settings['images'].items():
        require(hashlib.sha256((Path('/mnt') / name).read_bytes()).hexdigest() == expected,
                'Unexpected image ' + name)
    handles = list(Path('/dev/vfio').glob('[0-9]*'))
    require(handles and sp.call(['fuser', *handles], stdout=sp.DEVNULL) == 1, 'VFIO busy')
    require(sp.call(['pgrep', '-x', 'fio|dperf|simpleperf']) == 1, 'Experiment already active')
    require(read(HP / 'nr_hugepages') == read(HP / 'free_hugepages')
            and int(read(HP / 'resv_hugepages')) == 0, 'Huge pages in use')
    require(sp.check_output(['findmnt', '-n', '-o', 'FSTYPE', '/dev/hugepages']).strip()
            == b'hugetlbfs', 'Missing hugetlbfs')
    return dict(boot=read('/proc/sys/kernel/random/boot_id'), kernel=os.uname().release,
                freq=read('/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq'))


def check_state(state, enable, delay):
    require(state['errors'] == 0 and state['enable'] == enable, state)
    require(state['clock'] == 0x01010402 and state['delay'] == delay, state)
    require(state.get('refill', 1) == 1, state)


def set_register(addr, value):
    sp.run(['busybox', 'devmem', hex(addr), '32', hex(value)], check=True)
    require(reg(addr) == value, f'Unexpected register readback at {addr:#x}')


def set_pages(number):
    (HP / 'nr_hugepages').write_text(str(number) + '\n')
    require(int(read(HP / 'nr_hugepages')) == number, 'Huge page allocation failed')


def measure(settings):
    current = probe(settings)
    auth = settings['mode'] == 'idmauth'
    initial = snapshot(auth)
    require(initial['enable'] == initial['errors'] == 0 and initial['clock'] == 0x01010402,
            initial)
    count = int(read(HP / 'nr_hugepages'))
    current.update(initial=initial, initial_hugepages=count)
    with contextlib.ExitStack() as cleanup:
        if settings['prepare']:
            if count != 4096:
                cleanup.callback(set_pages, count)
                set_pages(4096)
            if not auth and initial['refill'] != 1:
                cleanup.callback(set_register, 0x8100002c, initial['refill'])
                set_register(0x8100002c, 1)
            if initial['delay'] != settings['delay']:
                cleanup.callback(set_register, 0x81800000, initial['delay'])
                set_register(0x81800000, settings['delay'])
        require(int(read(HP / 'free_hugepages')) == 4096, 'Need 4096 free 2 MiB huge pages')
        run_jobs(settings, current)
    require(snapshot(auth) == initial, 'Final register state mismatch')


def fio_config(engine, options):
    require(options['rw'] in ('read', 'randread'), 'Only reads are supported')
    require(all('\n' not in str(value) and '\r' not in str(value)
                for value in options.values()), 'Malformed fio option')
    conf = '[global]\nioengine=' + str(engine) + '\n'
    conf += ''.join(f'{key}={value}\n' for key, value in options.items())
    conf += '[test_job]\nfilename=trtype=PCIe traddr=0000.01.00.0 ns=1\n'
    return conf


def run_jobs(settings, current):
    mode = settings['mode']
    auth = mode == 'idmauth'
    before = snapshot(auth)
    print(json.dumps(dict(machine=current, before=before)), flush=True)
    check_state(before, 0, settings['delay'])
    conf = fio_config(Path.cwd() / 'bin' / ('spdk_nvme_' + mode), settings['options'])
    Path('job.fio').write_text(conf)
    print(json.dumps(dict(job=conf)), flush=True)
    env = dict(os.environ, OPENSSL_CONF=str(Path.cwd() / 'lib/openssl.cnf'),
               LD_LIBRARY_PATH=str(Path.cwd() / 'lib'), DBCHECKER_LEGACY_ALLOC='0',
               DBCHECKER_TRACE='0', DBCHECKER_FORCE_CLEAN='0')
    for number in range(1, settings['runs'] + 1):
        check_state(snapshot(auth), 0, settings['delay'])
        with open('fio.log', 'wb') as f:
            proc = sp.Popen(['bin/fio', '--readonly', '--output-format=json', 'job.fio'],
                            env=env, stdout=f, stderr=sp.STDOUT)
            samples = []
            try:
                start = time.monotonic()
                for second in (7, 12):
                    time.sleep(max(0, start + second - time.monotonic()))
                    require(proc.poll() is None, 'fio exited before steady state')
                    samples.append(snapshot(auth))
                    check_state(samples[-1], settings['enable'], settings['delay'])
                proc.wait(timeout=50)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except sp.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                after = snapshot(auth)
                print(json.dumps(dict(run=number, rc=proc.returncode, samples=samples,
                                      after=after, log=read('fio.log'))), flush=True)
        require(proc.returncode == 0, 'fio exited with an error')
        check_state(after, 0, settings['delay'])
    require(read('/proc/sys/kernel/random/boot_id') == current['boot'], 'Boot changed')


def main():
    with tempfile.TemporaryDirectory(prefix='skio-fio-') as path, socket.socket(socket.AF_UNIX) as lock:
        lock.bind('\0skio-overhead')
        os.chdir(path)
        sp.run(['tar', '-xf', '-'], check=True)
        sp.run(['sha256sum', '-c', 'SHA256SUMS'], check=True, stdout=sp.DEVNULL)
        measure(json.loads(read('settings.json')))


if __name__ == '__main__':
    main()
