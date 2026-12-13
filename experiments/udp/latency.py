"""Board-side check of both MMIO settings while idle and with the checker off."""
import json
from pathlib import Path
import socket
import statistics
import subprocess
import sys

probe, boot, platform = sys.argv[1:]
lock = socket.socket(socket.AF_UNIX)
lock.bind('\0skio-overhead')
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() == boot
error = 0x10 if platform == 'idmauth' else 0x1c


def get(a):
    return int(subprocess.check_output(['busybox', 'devmem', hex(a), '32']), 16)


def put(v):
    subprocess.run(['busybox', 'devmem', '0x81800000', '32', str(v)], check=True)
    assert get(0x81800000) == v


for link in Path('/proc').glob('[0-9]*/fd/*'):
    try:
        assert not str(link.readlink()).startswith('/dev/vfio/')
    except FileNotFoundError:
        pass
assert get(0xff5e00c4) == 0x01010402 and get(0x81000000) == get(0x81000000 + error) == 0
assert get(0x81800000) == 0
try:
    for v in (0, 19, 0):
        put(v)
        samples = list(map(float, subprocess.check_output(
            ['taskset', '-c', '2', probe], timeout=30, text=True).splitlines()))
        assert len(samples) == 3 and get(0x81000000) == get(0x81000000 + error) == 0
        print(json.dumps(dict(delay=get(0x81800000), ns=samples, median=statistics.median(samples))), flush=True)
finally:
    put(0)
