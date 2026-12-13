"""Recompute ICCD26 resource deltas from the archived Vivado post-route reports."""
import csv
import hashlib
import re
from decimal import Decimal
from pathlib import Path

METRICS = {'CLB LUTs': '0.59', 'CLB Registers': '1.19', 'Block RAM Tile': '0.33', 'URAM': ''}


def read_variant(root, name):
    directory = root / name
    status = (directory / 'post_route_status.rpt').read_text()
    def nets(label):
        return int(re.search(re.escape(label) + r'\.+\s*:\s*(\d+)', status)[1])
    assert nets('routable nets') == nets('fully routed nets') > 0
    assert nets('nets with routing errors') == 0
    text = (directory / 'post_route_util.rpt').read_text()
    for field, want in [('Design', 'xiangshan_wrapper'), ('Device', 'xcvu37pfsvh2892-2L'),
                        ('Design State', 'Physopt postRoute')]:
        assert re.search(r'^\| ' + field + r'\s*:\s*(.*)$', text, re.M)[1] == want
    counts = {}
    for metric in METRICS:
        # The last table reports separate counts for SLR0, SLR1 and SLR2.
        rows = [line.split('|')[2:-1] for line in text.splitlines()
                if line.startswith('|') and line.split('|')[1].strip() == metric]
        counts[metric], = {Decimal(row[0]) for row in rows if len(row) == 4}
        region, = [row for row in rows if len(row) == 6]
        assert sum(map(Decimal, region[:3])) == counts[metric], metric
    return counts


def summary(root, out):
    for line in (root / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split()
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest
    baseline = read_variant(root, 'native')
    checked = read_variant(root, 'skio')
    rows = []
    for metric, reported in METRICS.items():
        old, new = baseline[metric], checked[metric]
        percent = 100 * (new - old) / old
        if reported:
            assert round(percent, 2) == Decimal(reported), metric
        rows.append([metric, old, new, new-old, round(percent, 6), reported])
    with (out / 'resources.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['resource', 'native', 'skio', 'added', 'increase_pct', 'paper_pct'])
        writer.writerows(rows)
