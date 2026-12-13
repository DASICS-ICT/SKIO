"""Run via SSH in a private directory. Keep ownership of the benchmark until exit."""
import fcntl
import pages
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import select
import signal
import socket
import struct
import subprocess as sp
import sys
import time

FREQ = Path('/sys/devices/system/cpu/cpu2/cpufreq')
PAGES = Path('/dev/hugepages')
POOL = Path('/sys/kernel/mm/hugepages/hugepages-2048kB')
KMEM = Path('/sys/kernel/debug/kmemleak')


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def registers():
    with open('/dev/mem', 'rb', buffering=0, opener=lambda p, flags: os.open(p, flags | os.O_SYNC)) as f:
        def values(base, offsets):
            with mmap.mmap(f.fileno(), 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=base) as page:
                return {hex(off): struct.unpack_from('<I', page, off)[0] for off in offsets}

        return dict(regs=values(0x81000000, [0, 4, 16, 20, 24, 28, 32, 36, 40,
                                             64, 68, 72, 76, 80, 84, 88, 92, 96, 100, 104, 108, 124]),
                    delay=values(0x81800000, [0])['0x0'],
                    pl_clock=values(0xff5e0000, [196])['0xc4'], board_monotonic=time.monotonic())


def clock():
    clk = {k: int((FREQ/k).read_text()) for k in ('scaling_setspeed', 'cpuinfo_cur_freq')}
    for line in Path('/sys/kernel/debug/clk/clk_summary').read_text().splitlines():
        fields = line.split()
        if fields and fields[0] in ('acpu', 'apll', 'pl1_ref'):
            clk[fields[0] + '_Hz'] = int(fields[4])
    with open('/dev/mem', 'rb', buffering=0) as f:
        with mmap.mmap(f.fileno(), 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xfd1a0000) as page:
            ctrl = struct.unpack_from('<I', page, 0x60)[0]
    check(ctrl & 7 == 0, 'Not using APLL')
    clk['cpu_from_registers_Hz'] = clk['apll_Hz'] // ((ctrl >> 8) & 63)
    return clk


def snapshot():
    return {'hardware': registers(), 'clock': clock()}


def scanner():
    return sp.run(['pgrep', '-x', 'kmemleak'], stdout=sp.DEVNULL).returncode == 0


def idle():
    for path in Path('/proc').glob('[0-9]*/comm'):
        try:
            check(not path.read_text().startswith(('simpleperf', 'dperf', 'dpdk-')),
                  'Existing benchmark ' + str(path))
        except (FileNotFoundError, ProcessLookupError):
            pass


def preflight(board, hashes):
    idle()
    dev = Path('/sys/bus/pci/devices') / ('0000:01:00.0' if board else '0000:02:00.0')
    group = (dev/'iommu_group').resolve(strict=True).name
    check((dev/'vendor').read_text().strip() == '0x8086' and
          (dev/'device').read_text().strip() == '0x10fb', 'Expected Intel 82599')
    check((dev/'driver').resolve().name == 'vfio-pci', 'VFIO driver')
    for path in [PAGES, '/dev/vfio/vfio', '/dev/vfio/' + group]:
        check(os.access(path, os.R_OK | os.W_OK), str(path))
    free = int((POOL/'free_hugepages').read_text())
    check(free == int((POOL/'nr_hugepages').read_text()) == (1024 if board else 2048),
          'Unexpected free 2 MiB hugepages: %d' % free)
    check(not list(PAGES.glob('rtemap_*')), 'Existing default-prefix EAL pages')
    result = dict(host=socket.gethostname(), boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                  pci=dev.name, vfio_group=group, pages=free, hashes={})
    for name, expect in hashes.items():
        actual = hashlib.sha256(Path(name).read_bytes()).hexdigest()
        check(actual == expect, name + ' SHA-256 mismatch')
        result['hashes'][name] = actual
    if board:
        check(Path('/sys/class/fpga_manager/fpga0/state').read_text().strip() == 'operating', 'FPGA state')
        check(Path('/sys/bus/platform/devices/81000000.dbchecker/driver').resolve().name == 'vfio-platform',
              'Expected vfio-platform')
        check((FREQ/'scaling_governor').read_text().strip() == 'userspace', 'Need userspace governor')
        result.update(state=snapshot(), kmemleak=scanner())
    return result


def collect_pages(pid, owned):
    # Only the child's own mapped inode can be released at the end of this session.
    for line in Path('/proc/%d/maps' % pid).read_text().splitlines():
        cols = line.split()
        if len(cols) == 6 and re.fullmatch(r'/dev/hugepages/skio-[a-z0-9]+map_\d+', cols[5]):
            owned[Path(cols[5])] = int(cols[4])


def release(owned):
    idle()
    released = 0
    for path, ino in owned.items():
        if not path.exists():
            continue
        with os.fdopen(os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
            st = os.fstat(f.fileno())
            check(st.st_ino == ino and st.st_uid == os.geteuid() and st.st_nlink == 1, str(path))
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            check(path.lstat().st_ino == ino, 'Changed hugepage')
            path.unlink()
            released += 1
    return released


class Worker:
    def __init__(self, board):
        self.board = board
        self.process = self.monitor = self.initial = None
        self.owned = {}
        self.reservation = None
        self.restore_cpu = self.restore_scan = False
        self.lock = socket.socket(socket.AF_UNIX)
        self.lock.bind('\0skio-overhead')

    def stop(self):
        p = self.process
        if p is not None and p.poll() is None:
            p.send_signal(signal.SIGINT)
            p.wait(timeout=20)

    def stop_monitor(self):
        if self.monitor is not None:
            self.monitor.stdin.close()
            check(self.monitor.wait(timeout=12) == 0, 'Register monitor failed')
            self.monitor = None

    def restore(self):
        try:
            self.stop()
        finally:
            try:
                self.stop_monitor()
            finally:
                try:
                    if self.restore_cpu:
                        (FREQ/'scaling_setspeed').write_text(str(self.initial['state']['clock']['scaling_setspeed']))
                        self.restore_cpu = False
                finally:
                    if self.restore_scan:
                        KMEM.write_text('scan=on')
                        self.restore_scan = False
        self.release_trial()

    def release_trial(self):
        if self.owned:
            released = release(self.owned)
            self.owned.clear()
        elif self.reservation is not None:
            start, count = self.reservation
            released = pages.reclaim(start, time.time_ns(), count)
            self.reservation = None
        else:
            return 0
        check(pages.empty() == self.initial['pages'], 'Page pool not restored after trial')
        return released

    def handle(self, op, **kw):
        if op == 'preflight':
            self.initial = preflight(self.board, kw['hashes'])
            return self.initial
        check(self.initial, 'Preflight required')
        if op == 'finish':
            self.restore()
            return preflight(self.board, self.initial['hashes'])
        if op == 'speed':
            check(self.board and kw['khz'] in (1199999, 599999, 399999, 299999), op)
            if self.initial['kmemleak'] and not self.restore_scan:
                self.restore_scan = True
                KMEM.write_text('scan=off')
                check(not scanner(), 'kmemleak still running')
            self.restore_cpu = True
            (FREQ/'scaling_setspeed').write_text(str(kw['khz']))
            return snapshot()
        if op == 'launch':
            check(not self.process or self.process.poll() is not None, 'Previous benchmark active')
            idle()
            self.base = Path(kw['tag'])
            self.log = self.base.with_suffix('.log')
            self.start = self.base.with_suffix('.go')
            if kw['conf']:
                free = pages.empty()
                conf = self.base.with_suffix('.conf')
                conf.write_text(kw['conf'])
                self.reservation = (conf.stat().st_mtime_ns, free)
                if self.board:
                    with self.base.with_suffix('.jsonl').open('xb') as f:
                        self.monitor = sp.Popen([sys.executable, '-u', __file__, 'monitor'],
                                                stdin=sp.PIPE, stdout=f)
            with self.log.open('xb') as f:
                self.process = sp.Popen(kw['args'], stdin=sp.DEVNULL, stdout=f, stderr=sp.STDOUT)
            return self.process.pid
        if op == 'ready':
            start = time.monotonic()
            if kw['delay']:
                time.sleep(kw['delay'])
            while kw['marker'] not in self.log.read_text():
                check(self.process.poll() is None and time.monotonic()-start < 63, 'Startup failed')
                time.sleep(.1)
            if self.reservation is None:
                collect_pages(self.process.pid, self.owned)
            return snapshot() if self.board else None
        if op == 'go':
            self.start.touch(exist_ok=False)
        elif op == 'wait':
            if kw['stop']:
                self.stop()
            status = self.process.wait(timeout=75)
            self.stop_monitor()
            data = dict(log=self.log.read_text(), rc=status, released=self.release_trial())
            if self.board:
                data['state'] = snapshot()
                monitor = self.base.with_suffix('.jsonl')
                if monitor.exists():
                    data['samples'] = monitor.read_text()
            return data
        else:
            raise RuntimeError(op)


if __name__ == '__main__':
    if sys.argv[1] == 'monitor':
        os.sched_setaffinity(0, {0})
        while True:
            print(json.dumps(registers()), flush=True)
            if select.select([sys.stdin], [], [], 3)[0]:
                break
    else:
        worker = Worker(sys.argv[1] == 'board')
        try:
            for command in sys.stdin:
                value = worker.handle(**json.loads(command))
                print(json.dumps(value), flush=True)
        finally:
            worker.restore()
