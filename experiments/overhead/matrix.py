"""BC12 experiment matrix, original file layout, immutable run identities."""
import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'configs' / 'overhead.csv'
# Short labels identify archived groups. The low-frequency supplement uses the same build.
GROUPS = {
    'complete': ('simpleperf-complete', '20261016-simpleperf-complete'),
    'rx-stream': ('simpleperf-rx-stream', '20261016-simpleperf-rx-stream'),
    'one-entry': ('simpleperf-one-entry', '20261008-simpleperf-one-entry'),
    'low-tx': ('simpleperf-one-entry', '20261008-simpleperf-throughput-cpu331'),
    'cache-core': ('dperf-cache-core', '20260922-cache-core-study'),
    'breakdown': ('dperf-breakdown', '20260922-dperf-breakdown'),
}
SPEED = {1325000000: 1199999, 662500000: 599999, 441666667: 399999, 331250000: 299999}
METRICS = ('Mpps', 'cycles', 'instructions', 'l2d_refills')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as src:
        result = hashlib.sha256()
        for block in iter(lambda: src.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def table(path, rows):
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)),
                           lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


@dataclass(frozen=True)
class Case:
    group: str
    direction: str
    size: int
    mode: str
    cores: int
    hw: int
    packet_c: int
    pace_us: int
    hz: int
    seconds: int
    core: int
    Mpps: float
    cycles: float
    instructions: float
    l2d_refills: float

    @property
    def profile(self):
        return GROUPS[self.group][0]

    @property
    def simple(self):
        return self.direction != 'udp'

    @property
    def formal(self):
        return self.group in ('complete', 'rx-stream')

    @property
    def binary(self):
        profiles = json.loads((ROOT / 'configs' / 'experiments.json').read_text())
        base = profiles[self.profile]['build']['output']
        return base + ('-off' if self.mode.endswith('_off') else '')

    @property
    def peer(self):
        return 'simpleperf-peer.debug' if self.simple else 'dperf-peer'

    def tag(self, repeat):
        if self.simple:
            knobs = f'_c{self.packet_c}_h{self.hw}_p{self.pace_us}' if self.formal else ''
            return f'{self.direction}_{self.mode}_{self.size}B{knobs}_r{repeat}'
        knobs = f'_c{self.cores}_h{self.hw}' if self.group == 'cache-core' else ''
        return f'{self.mode}{knobs}_{self.size}B_run{repeat}'

    def folder(self, runs):
        return runs / GROUPS[self.group][1] / ('formal' if self.formal else 'raw')

    def identity(self):
        return {k: v for k, v in vars(self).items() if k not in METRICS and k != 'core'}


def cases(suite, groups, sizes):
    rows = []
    with CONFIG.open() as src:
        for row in csv.DictReader(src):
            c = Case(**{k: (v if k in ('group', 'mode', 'direction')
                            else float(v) if k in METRICS else int(v)) for k, v in row.items()})
            require(c.hz in SPEED and c.hw in (0, 1) and c.cores in (1, 2, 4), c)
            if suite == 'core' and not c.core or suite == 'formal' and c.group == 'low-tx':
                continue
            if groups and c.group not in groups or sizes and c.size not in sizes:
                continue
            rows.append(c)
    require(rows and len({(c.group, c.tag(1)) for c in rows}) == len(rows),
            'Empty selection or duplicate case')
    return rows


def order(rows, repeats):
    for group in GROUPS:
        for size in sorted({c.size for c in rows if c.group == group}):
            batch = [c for c in rows if c.group == group and c.size == size]
            for r in range(1, repeats + 1):
                for case in (batch if r % 2 else reversed(batch)):
                    yield case, r


def udp_config(c, peer):
    study = c.group == 'cache-core'
    cpu = '3' if peer else {1: '2', 2: '1 2', 4: '0 1 2 3'}[c.cores]
    ip = '10.100.0.16' if study else '10.100.0.1'
    port = (f'0000:02:00.0 10.100.0.2 {ip} 90:E2:BA:88:84:B0' if peer else
            f'0000:01:00.0 {ip} 10.100.0.2 00:1B:21:BD:86:FC')
    conf = f"""mode {'client' if peer else 'server'}
cpu {cpu}
protocol udp
port {port}
client 10.100.0.2 1
server {ip} {c.cores}
listen 80 {128//c.cores+1 if study else 65}
duration {c.seconds if peer else 33}s
payload_size {c.size}
tx_burst 32
queue_depth 1024
"""
    return conf + (f'cps {4 if study else 2}m\nslow_start 10\nlaunch_num 128\nflood\n' if peer else '')
