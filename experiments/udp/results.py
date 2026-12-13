"""Recompute the plotted metrics from steady state, independently for each capture."""
import csv
import hashlib
import json
from pathlib import Path
import re
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parents[2]
PAPER = json.loads((ROOT / 'configs/udp/paper.json').read_text())
ENABLE = {'native': 0, 'skio-nc': 3, 'skio': 3, 'dmaauth': 1}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(file):
    with file.open('rb') as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
        return h.hexdigest()


def throughput(file):
    text = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', file.read_text())
    require(not re.search('DBCHECKER: error detected|rte_eal_init fail|dpdk init fail|EAL: Cannot', text), file)
    starts = list(re.finditer(r'seconds\s+(\d+)\s+cpuUsage\s+(\d+)', text))
    rows = []
    for i, m in enumerate(starts):
        sec = int(m[1])
        if not 15 <= sec <= 25:
            continue
        body = text[m.end():starts[i+1].start() if i+1 < len(starts) else len(text)]
        row = {'second': sec}
        for key in ('pktRx', 'pktTx', 'bitsRx', 'bitsTx', 'dropTx', 'ierrors', 'oerrors', 'imissed'):
            value = re.search(r'\b' + key + r'\s+([\d,]+)', body)
            require(value, (file, sec, key))
            row[key] = int(value[1].replace(',', ''))
        require(row['pktRx'] > 0 and row['bitsTx'] > 0 and not row['ierrors'] and not row['oerrors'], row)
        rows.append(row)
    require([r['second'] for r in rows] == list(range(15, 26)), file)
    return rows


def pmu(file):
    events = {k: int(n.replace(',', '')) for n, k in
              re.findall(r'^\s*([0-9,]+)\s+(l2d_cache|l2d_cache_refill|cpu_cycles|inst_retired)\b',
                         file.read_text(), re.M)}
    require(len(events) == 4 and min(events.values()) > 0, (file, events))
    return dict(L2D_hit_pct=100*(1-events['l2d_cache_refill']/events['l2d_cache']),
                IPC=events['inst_retired']/events['cpu_cycles'])


def read_trial(folder, c):
    regs = [json.loads(s) for s in (folder/'registers.jsonl').read_text().splitlines()]
    require(regs[-1]['phase'] == 'idle' and regs[-1]['enable'] == 0, folder)
    running = [r for r in regs if r['phase'] == 'running']
    require(sum(r['enable'] == ENABLE[c['mode']] for r in running) >= 25, folder)
    require(all(not any(r['errors']) and r['clock'] == 0x01010402 for r in regs), folder)
    require(all(r['delay'] == (19 if c['ns'] == 96 else 0) for r in regs[1:]), folder)
    if c['sampling'] == 'ssh':
        samples = [json.loads(s) for s in (folder/'poll.jsonl').read_text().splitlines()]
        require(len(samples) == (35 if c['queue'] else 45), folder)
        require(all(not any(r[1:5]) for r in samples), folder)
        require(sum(r[0] == ENABLE[c['mode']] for r in samples) >= 15, folder)
    server = throughput(folder/'server.log')
    peer = throughput(folder/'client.log')
    require(all(r['dropTx'] == 0 for r in server), folder)
    key = 'bitsRx' if c['queue'] else 'bitsTx'
    result = dict(Gbps=mean(r[key] for r in server)/1e9,
                  imissed_max=max(r['imissed'] for r in server),
                  peer_drop_max=max(r['dropTx'] for r in peer))
    if c['queue']:
        q = c['queue']
        require(f'Effective queue depth: RXD={q} TXD={q}' in (folder/'server.log').read_text(), folder)
        result.update(pmu(folder/'perf.log'))
    return result


def write(file, rows):
    require(rows, file)
    with file.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def analyze(dirs, dest):
    runs = {}
    checks = {}
    for d in dirs:
        require((d/'DONE').is_file(), f'Incomplete capture {d}')
        for row in (d/'SHA256SUMS').read_text().splitlines():
            sha, name = row.split('  ', 1)
            require(digest(d/name) == sha, name)
        for c in json.loads((d/'plan.json').read_text()):
            case = c['key'], c['sampling']
            images = json.loads((d/'deployment.json').read_text())['image']
            require(checks.setdefault(case, images) == images, 'Inconsistent images')
            runs.setdefault(case, []).append(read_trial(d/c['id'], c))
    summary = []
    for (key, method), trials in runs.items():
        for metric, ref in PAPER[key].items():
            values = [r[metric] for r in trials]
            delta = 100*(mean(values)/ref-1)
            summary.append(dict(case=key, sampling=method, metric=metric, n=len(values),
                                measured=mean(values), sd=stdev(values) if len(values)>1 else '',
                                paper=ref, delta_pct=delta, review=abs(delta)>5,
                                max_imissed=max(r['imissed_max'] for r in trials)))
    dest.mkdir(parents=True)
    write(dest/'comparison.csv', summary)
    ratios = []
    for (key, method), trials in runs.items():
        if 'ns-' not in key or not key.startswith('skio'):
            continue
        denom = 'dmaauth-' + key.split('-', 2 if key.startswith('skio-nc') else 1)[-1]
        base = runs.get((denom, 'board'))
        if base:
            ratio = mean(t['Gbps'] for t in trials)/mean(t['Gbps'] for t in base)
            ref = PAPER[key]['Gbps']/PAPER[denom]['Gbps']
            ratios.append(dict(case=key, sampling=method, ratio=ratio, paper=ref,
                               delta_pct=100*(ratio/ref-1)))
    if ratios:
        write(dest/'ratios.csv', ratios)
    print(len(summary), 'measurements,', sum(x['review'] for x in summary), 'outside 5%,',
          len(ratios), 'ratios. See', dest)
