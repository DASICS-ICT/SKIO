"""Recompute the six mean rates and paired changes from the archived CSV."""
import csv
import math
from pathlib import Path
import statistics
import sys

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name('v0.11.csv')
with path.open(newline='') as f:
    rows = list(csv.DictReader(f))
rates = {}
for row in rows:
    key = (int(row['size']), row['direction'], row['mode'], row['case'].split('-')[0])
    if key in rates or int(row['errors']) or int(row['nombuf']):
        raise ValueError(row['case'])
    total, peer = int(row['final']), int(row['peer'])
    if total != int(row['total']) or total + int(row['final_missed']) != peer + int(row['peer_missed']):
        raise ValueError('Unaccounted packets in ' + row['case'])
    rate = int(row['packets']) * int(row['hz']) / int(row['ticks']) / 1e6
    if not math.isclose(rate, float(row['Mpps'])):
        raise ValueError('Invalid rate in ' + row['case'])
    rates[key] = rate
if len(rates) != 72:
    raise ValueError('Expected 72 measurements')

print('bytes dir native_Mpps offloading_Mpps mean_change_pct paired_95_low paired_95_high')
for size in (64, 512, 1500):
    for d in ('tx', 'rx'):
        a, b = [[rates[size, d, mode, f'p{i}'] for i in range(1, 7)]
                for mode in ('native', 'offloading')]
        x, y = statistics.mean(a), statistics.mean(b)
        deltas = [100 * (v / u - 1) for u, v in zip(a, b)]
        delta = statistics.mean(deltas)
        width = 2.570582 * statistics.stdev(deltas) / math.sqrt(6)
        print(size, d, f'{x:.5f} {y:.5f} {100*(y/x-1):+.4f} {delta-width:+.4f} {delta+width:+.4f}')
