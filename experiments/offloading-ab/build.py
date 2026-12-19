"""Build the measured two-mode application without modifying the normal PMD."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import network
import sources

# Exact preimages are required because the patch omits context lines.
INPUTS = {
    'drivers/net/intel/ixgbe/ixgbe_offloading.h': '42f42e390c84c4491fcca05186fdafa92dd6b12e75ee6006d19e6fac23831ed0',
    'examples/simpleperf/simpleperf.c': '9e3a524685522100757200d9701c237b531bcc0469aceab2b08f4fdb73569db5',
}
EXPECTED = '5671f61442f29d7331011812b17d1aedca5d0a498c38659521e0dccd982c4edd'


def build(work, jobs):
    work.mkdir(parents=True)
    src = work / 'src'
    sources.export('offloading', src, {'board'})
    repo = src / 'board/dpdk'
    for name, digest in INPUTS.items():
        if hashlib.sha256((repo / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'Unexpected input for lab patch: {name}')
    subprocess.run(['patch', '-p1', '--batch', '--fuzz=0', '-i', HERE / 'lab-sw.patch'],
                   cwd=repo, check=True)
    dest = work / 'bin'
    dest.mkdir()
    binary, = network.board(sources.CASES['offloading']['build'], src / 'board',
                            work, dest, jobs, meson=network.board_meson())
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    print(digest, binary)
    if digest != EXPECTED:
        raise ValueError('Different binary from v0.11 A/B measurements')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path, help='New build directory')
    parser.add_argument('-j', type=int, default=8)
    args = parser.parse_args()
    build(args.out.resolve(), args.j)
