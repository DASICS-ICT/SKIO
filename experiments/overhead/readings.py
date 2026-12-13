"""Parse both original logs and new measurements. No staging or SSH required."""
import json
import re
from statistics import mean

from matrix import require, udp_config


def records(log, marker):
    return [json.loads(x) for x in re.findall(marker + r' (\{[^\n]+\})', log)]


def hardware(data, expected=None, idle=False):
    regs = data['regs']
    require(regs['0x7c'] == 0x42433132 and data['pl_clock'] == 0x01010402 and data['delay'] == 0,
            'Unexpected BC12 signature, PL clock or delay')
    require(all(regs[hex(k)] == 0 for k in (16, 20, 24, 28)), 'Checker reported errors')
    if expected is not None:
        require(regs['0x0'] == expected, f'Checker mode should be {expected}')
    if idle:
        require(regs['0x48'] == 0, 'Checker still busy')


def state(data, hz, enable, idle=True):
    hardware(data['hardware'], enable, idle)
    clk = data['clock']
    require(clk['acpu_Hz'] == hz and abs(clk['cpu_from_registers_Hz'] - hz) <= 1
            and abs(clk['cpuinfo_cur_freq'] * 1000 - hz) < 1000 and clk['pl1_ref_Hz'] == 250000000,
            'Unexpected hardware clock')


def simple(c, repeat, base):
    a = json.loads(base('.json').read_text())
    require((a['tag'], a['direction'], a['mode'], a['size'], a['repeat']) ==
            (c.tag(repeat), c.direction, c.mode, c.size, repeat), 'Wrong case')
    for key in ('packet_c', 'hardware', 'pace_us'):
        require(a.get(key, 0) == getattr(c, 'hw' if key == 'hardware' else key), key)
    for key in ('before', 'ready', 'after'):
        state(a[key], c.hz, 3 * c.hw if key == 'ready' else 0, key != 'ready')
    board, peer = (base('_' + x + '.log').read_text() for x in ('board', 'peer'))
    require(f'STUDY_READY hardware={3*c.hw} worker_cpu=2 pmu=1' in board and
            'STUDY_READY hardware=0 worker_cpu=3 pmu=0' in peer and
            'TX_QUEUE desc=512 free_thresh=32 rs_thresh=32 offloads=0' in board and
            'RX_QUEUE desc=512 free_thresh=32 offloads=0' in board, 'Queue or core')
    mode = 'DRIVER_API' if c.mode.startswith('drv_') else 'STUDY_CONFIG'
    require(f'{mode} mode={c.mode} ' in board, 'Different PMD mode')
    if 'metadata_state' in a:
        probe = a['metadata_state']
        require(probe['one_diag_enabled'] == int(c.mode in ('diag_full', 'diag_one')) and
                (c.mode != 'diag_one' or probe['one_diag_mask'] == 0), 'Unexpected metadata probe')
    if c.formal:
        hw = records(board, 'HW_WINDOW')
        require(len(hw) == 2 and {h['group'] for h in hw} == {'cache', 'stalls'} and
                all(h['en'] == 3*c.hw and not h['errors'] for h in hw), 'HW windows')
        failures = 42 if c.mode == 'compact' and repeat == 1 else 0
        require(f'NEXT_ALLOCATION_FAILURES total={failures}' in board and
                'RX_METADATA_FAILURES total=0' in board and 'DBCHECKER: alloc failed' not in board and
                f'POLICY_CONFIG packet_nc={1-c.packet_c} queue_nc=0 hw={3*c.hw} startup_packets=512 pinned=2'
                in board, 'Unexpected checker policy or allocation error')
        if failures:
            require('DRIVER_SELFTEST passed=122' in board, 'Startup allocation self-test')
        if c.direction == 'rx':
            nic = records(board, 'RX_WINDOW_NIC')
            require(len(nic) == 2 and all(not any(n[k] for k in
                    ('rx_nombuf', 'metadata_failures', 'ierrors', 'oerrors')) for n in nic),
                    'Receive window errors')
            if c.mode.startswith('drv_'):
                require('POLICY_AUDIT live=512 unique=1 bounds=1 permissions=1 valid=1 '
                        f'packet_nc={1-c.packet_c}' in board, 'Receive policy')
    sender, receiver = (board, peer) if c.direction == 'tx' else (peer, board)
    require(f'burst=32 size={c.size} mbufs=4096 s={c.seconds}...' in sender, 'TX arguments')
    counts = []
    lost = 0
    for log, key in ((sender, 'o'), (receiver, 'i')):
        counts.append(int(re.search(r'WORKER_TOTAL packets=(\d+)', log)[1]))
        stats = {k: int(v) for k, v in re.findall(r'\b(\w+)=(\d+)', log)}
        require('speed 10000 Mbps' in log and not stats['ierrors'] and not stats['oerrors']
                and not stats['rx_mbuf_allocation_errors'] and counts[-1] == stats[key+'packets'] > 0
                and stats[key+'bytes'] == c.size * counts[-1], 'NIC counters')
        require(not any(v for k, v in stats.items() if 'xon_packets' in k or 'xoff_packets' in k),
                'Ethernet flow control')
        lost += stats['imissed']
    require(counts[0] - counts[1] == lost, 'Unexplained packet loss')
    pmu = records(board, 'WORKER_PMU')
    require(pmu == a['pmu_windows'], 'PMU data does not match board log')
    return pmu, dict(sent=counts[0], received=counts[1], imissed=lost)


def udp_window(log):
    log = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', log)
    seconds = re.split(r'seconds\s+(\d+)\s+cpuUsage', log)
    rows = []
    for sec, block in zip(seconds[1::2], seconds[2::2]):
        if 15 <= int(sec) <= 25:
            read = {k: int(v.replace(',', '')) for k, v in re.findall(
                r'\b(pktRx|pktTx|bitsRx|bitsTx|dropTx|ierrors|oerrors|imissed)\s+([\d,]+)', block)}
            require(read['pktRx'] > 0 and read['bitsTx'] > 0 and not read['ierrors']
                    and not read['oerrors'], f'Invalid UDP sample {sec}')
            rows.append(dict(second=int(sec), **read))
    require([r['second'] for r in rows] == list(range(15, 26)), 'Missing UDP sample')
    return rows


def dperf(c, repeat, base):
    for client, side in ((True, 'client'), (False, 'server')):
        conf = base('_' + side + '.conf').read_text().split()
        require(conf == udp_config(c, client).split(), f'Unexpected {side} configuration')
    regs = json.loads(base('_registers.json').read_text())
    monitor = list(map(json.loads, base('_monitor.jsonl').read_text().splitlines()))
    require(monitor == regs['samples'], 'Monitor output differs from saved readings')
    require(not regs['monitor_errors'] and len(regs['samples']) >= 10, 'Register monitor')
    for key in ('before', 'after'):
        hardware(regs[key], 0, True)
    hardware(json.loads(base('_mode.json').read_text()), 3*c.hw)
    after = regs['after']['regs']
    require(after['0x4c'] == after['0x50'], 'Checker accepted and retired counts differ')
    for sample in regs['samples']:
        hardware(sample)
    if c.hw:
        require(any(s['regs']['0x0'] == 3 for s in regs['samples']), 'No active checker samples')
    if 'clock' in regs:
        state(dict(clock=regs['clock'], hardware=regs['before']), c.hz, 0)
    board, peer = (base('_' + x + '.log').read_text() for x in ('server', 'client'))
    require('Effective queue depth: RXD=1024 TXD=1024' in board, 'UDP queue depth')
    if c.group == 'breakdown':
        require(f'BREAKDOWN_MODE mode={c.mode} hardware=off' in board, 'Breakdown mode')
    else:
        require(f'STUDY_CONFIG mode={c.mode} workers={c.cores} ' in board
                and f'STUDY_READY hardware={c.hw}' in board, 'Cache mode')
    server, client = udp_window(board), udp_window(peer)
    return records(board, 'WORKER_PMU'), dict(
        peer_received_Mpps=mean(s['pktRx'] for s in client)/1e6,
        board_drop_pps=mean(s['dropTx'] for s in server),
        board_imissed_pps=mean(s['imissed'] for s in server))


def reading(c, repeat, runs):
    tag = c.tag(repeat)
    prefix = c.folder(runs)

    def base(suffix):
        return prefix / (tag + suffix)

    ps, result = (simple if c.simple else dperf)(c, repeat, base)
    require(len(ps) == 2 * c.cores, 'PMU record count')
    field = 'packets' if c.simple else 'rx_packets'
    minimum = 1000000 if c.group == 'breakdown' else 10000
    for p in ps:
        require(p['enabled_ns'] == p['running_ns'] > 0 and p[field] > minimum,
                'Incomplete PMU window or insufficient traffic')
        require(abs(p['elapsed_ns'] - 6e9) < (1e8 if c.simple else 2e8), 'PMU elapsed time')
        if c.simple:
            require(p['complete'] == 1 and p['cpu'] == 2 and p['direction'] == c.direction and
                    p['packets'] * c.size == p['bytes'] and not p['bad_packets'] and not p['alloc_retry'],
                    'Invalid simpleperf PMU window')
            if c.pace_us:
                require(not p['tx_partial'] and not p['tx_zero'], 'Backpressure during pacing')
    for key in ('cache', 'stalls'):
        group = [p for p in ps if p['group'] == key]
        require(len(group) == c.cores and len({p.get('lcore') for p in group}) == c.cores, key)
        n = sum(p[field] for p in group)
        if key == 'stalls':
            result['Mpps'] = sum(p[field] * 1000 / p['elapsed_ns'] for p in group)
            for name in ('cycles', 'instructions', 'load_stall', 'store_stall', 'icache_stall', 'agu_stall'):
                result[name] = sum(p[name] for p in group) / n
        if key == ('cache' if c.group == 'cache-core' else 'stalls'):
            result['l2d_refills'] = sum(p['l2d_refill'] for p in group) / n
    return result
