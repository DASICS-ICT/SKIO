"""Run one image at a time on the isolated X520 link or analyze completed captures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import time
from results import ROOT, PAPER, analyze, digest, require, read_trial

HERE = Path(__file__).resolve().parent
LINK = json.loads((ROOT/'configs/udp/link.json').read_text())
REFS = {name: sha for sha, name in (l.split() for l in (ROOT/'configs/reference.sha256').read_text().splitlines())}
SSH = ['ssh', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=7', '-oServerAliveInterval=5',
       '-oServerAliveCountMax=3']


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + '\n')


def plan(a):
    full = a.suite == 'all'
    modes = ['dmaauth'] if a.platform == 'idmauth' else ['native', 'skio-nc', 'skio']
    cases = []
    if a.figure != '5':
        for ns in LINK['delays_ns']:
            for mode in modes:
                for size in LINK['payloads'] if full else [64]:
                    key = f'{mode}-{ns}ns-{size}B'
                    methods = ['board', 'ssh'] if mode.startswith('skio') else ['board']
                    for method in methods:
                        cases.append(dict(key=key, mode=mode, ns=ns, size=size, queue=None, sampling=method))
    if a.figure != '4' and a.platform == 'skio':
        for mode in ['native', 'skio-nc']:
            for q in LINK['queue_depths']:
                cases.append(dict(key=f'{mode}-qd{q}', mode=mode, ns=96, size=64, queue=q, sampling='ssh'))
    require(a.repeats > 0, 'Invalid repeat count')
    result = []
    for i in range(1, a.repeats+1):
        for c in (cases if i % 2 else reversed(cases)):
            tag = c['key'] + '-' + c['sampling']
            require(c['key'] in PAPER, c)
            if not a.only or tag in a.only:
                result.append(dict(c, id=f'{tag}-{i}'))
    require(result and (not a.only or len(result) == len(set(a.only))*a.repeats), 'Invalid selection')
    return result


def config(role, c):
    item = LINK[role]
    queue = '1024'
    if c['queue']:
        n = 4096 if role == 'client' else c['queue']
        queue = f'{n} {n}'
    extra = 'cps 1m\nslow_start 10\nlaunch_num 128\nflood\n' if role == 'client' else ''
    return (f"mode {role}\ncpu {item['cpu']}\nprotocol udp\nport {item['port']}\n"
            "client 10.100.0.2 1\nserver 10.100.0.1 1\nlisten 80 33\n"
            f"duration {item['duration']}s\npayload_size {c['size']}\ntx_burst 32\n"
            f"queue_depth {queue}\n" + extra)


def binary(c):
    return 'dperf-' + c['mode'] + ('-q8192' if c['queue'] else '')


def request(host, cmd, data=None, timeout=80):
    return sp.check_output(SSH + ['--', host, cmd], input=data, timeout=timeout)


def checked_hash(host, remote, sha):
    require(request(host, 'sha256sum ' + remote).decode().split()[0] == sha, remote)


def deploy(host, role, folder, files):
    bdf = LINK['server' if role == 'board' else 'client']['port'].split()[0]
    cmd = f"""set -eu
    cd /sys/bus/pci/devices/{bdf}
    test "$(cat vendor)" = 0x8086 && test "$(cat device)" = 0x10fb || exit 1
    test "$(basename "$(readlink driver)")" = vfio-pci
    test "$(cat /sys/kernel/mm/hugepages/hugepages-2048kB/free_hugepages)" = {1024 if role == 'board' else 2048}
    for pattern in 'dperf.*' 'simpleperf.*' fio 'dpdk-.*' 'spdk.*'; do
        if pgrep -x "$pattern" >/dev/null; then exit 1; else test "$?" -eq 1; fi
    done
    cat /proc/sys/kernel/random/boot_id
    mktemp -d /tmp/skio-udp-XXXXXXXX"""
    boot, tmp = request(host, cmd).decode().splitlines()
    require(re.fullmatch('/tmp/skio-udp-[a-zA-Z0-9]+', tmp), tmp)
    hashes = {}
    for name in sorted(files):
        sha = digest(folder/name)
        require(sha == REFS[role+'/'+name], name)
        put(host, tmp+'/'+name, (folder/name).read_bytes())
        checked_hash(host, tmp+'/'+name, sha)
        hashes[name] = sha
    return dict(host=host, boot=boot, tmp=tmp, hashes=hashes)


def put(host, filename, contents):
    request(host, 'umask 077; set -eC; cat > ' + filename + ' && chmod 700 ' + filename, contents)


def measure(a, board):
    probe = a.out/'measure'
    sp.run(['aarch64-linux-gnu-gcc', '-O2', HERE/'measure.c', '-o', probe], check=True)
    target = board['tmp']+'/measure'
    put(a.board, target, probe.read_bytes())
    checked_hash(a.board, target, digest(probe))
    cmd = shlex.join(['python3', '-I', '-', target, board['boot'], a.platform])
    log = request(a.board, cmd, (HERE/'latency.py').read_bytes(), 120)
    (a.out/'latency.jsonl').write_bytes(log)
    values = [json.loads(row)['median'] for row in log.splitlines()]
    print('MMIO ns', values, flush=True)
    require(len(values) == 3 and all(abs(n-ref) < 3 for n, ref in zip(values, [20,96,20])), values)


def poll(host, path, queue):
    # Each sample opens a fresh SSH session as in the historical scripts.
    offsets = [0,16,20,24,28,44,0x800000] if queue else [0,16,20,24,28,32,36,40,44,0x800000,64,68,72,76,88]
    cmd = 'set -e; ' + '; '.join(f'busybox devmem {hex(0x81000000+i)} 32' for i in offsets)
    with path.open('x') as log:
        for _ in range(35 if queue else 45):
            data = sp.check_output(SSH + ['-S', 'none', '--', host, cmd], timeout=12)
            values = [int(x, 16) for x in data.split()]
            print(json.dumps(values), file=log, flush=True)
            require(len(values) == len(offsets) and not any(values[1:5]), values)
            time.sleep(1)


def trial(a, c, board, peer):
    out = a.out/c['id']
    out.mkdir()
    name = '/' + c['id'] + '.conf'
    server, client = board['tmp']+name, peer['tmp']+name
    pools = [('board', board, server, 1024), ('peer', peer, client, 2048)]
    helper = (HERE.parent/'pages.py').read_bytes()
    for role, host, _, expected in pools:
        count = request(host['host'], 'python3 -I -', helper + b'\nprint(empty())\n')
        require(int(count) == expected, f'{role} pool changed before launch')
    for role, host, conf in [('server', a.board, server), ('client', a.peer, client)]:
        text = config(role, c)
        (out/(role+'.conf')).write_text(text)
        put(host, conf, text.encode())
    cmd = shlex.join(['python3', '-I', '-', c['mode'], str(19 if c['ns']==96 else 0),
                      server, board['tmp']+'/'+binary(c), board['boot'], str(c['queue'] or 0)])
    with ThreadPoolExecutor(1) as pool, (out/'registers.jsonl').open('xb') as regs, (out/'server.err').open('xb') as err:
        p = sp.Popen(SSH + ['--', a.board, cmd], stdin=sp.PIPE, stdout=regs, stderr=err)
        p.stdin.write((HERE/'worker.py').read_bytes())
        p.stdin.close()
        observer = None
        try:
            if c['sampling'] == 'ssh' and not c['queue']:
                observer = pool.submit(poll, a.board, out/'poll.jsonl', False)
            time.sleep(5)
            require(p.poll() is None, out/'server.err')
            if c['queue']:
                observer = pool.submit(poll, a.board, out/'poll.jsonl', True)
            cmd = shlex.join([peer['tmp']+'/dperf-peer', '-c', client])
            with (out/'client.log').open('xb') as log:
                rc = sp.run(SSH + ['--', a.peer, cmd], stdout=log, stderr=sp.STDOUT, timeout=78).returncode
        finally:
            brc = p.wait(timeout=100)
            (out/'server.log').write_bytes(request(a.board, 'cat '+server+'.log'))
            if c['queue'] and not brc:
                (out/'perf.log').write_bytes(request(a.board, 'cat '+server+'.perf'))
        for role, host, conf, count in pools:
            code = f'\nimport time\nprint(reclaim(Path({conf!r}).stat().st_mtime_ns, time.time_ns(), {count}))\n'
            released = request(host['host'], 'python3 -I -', helper + code.encode())
            (out/(role+'.released')).write_bytes(released)
        require(rc == brc == 0, (rc, brc))
        if observer:
            observer.result()
    result = read_trial(out, c)
    save(out/'metrics.json', result)
    print(c['id'], result, flush=True)


def collect(a, cases):
    a.out.mkdir(parents=True)
    save(a.out/'plan.json', cases)
    image = {name:digest(a.image_dir/name) for name in ['BOOT.bin', 'zynqmp.dtb']}
    variant = 'baseline/idmauth' if a.platform == 'idmauth' else 'archive/refill-64b'
    if image['BOOT.bin'] != REFS[variant+'/BOOT.bin']:
        manifest = json.loads((a.image_dir.parents[1]/'manifest.json').read_text())
        require(manifest['recipe']['hardware'] == variant and manifest['status'] == 'built', variant)
        for name, sha in image.items():
            require(manifest['artifacts']['image/bin/'+name]['sha256'] == sha, name)
    require(image['zynqmp.dtb'] == REFS[variant+'/zynqmp.dtb'], 'Wrong device tree')
    for name, sha in image.items():
        checked_hash(a.board, '/mnt/'+name, sha)
    check = request(a.board, "hostname; grep -wE 'acpu|pl1_ref' /sys/kernel/debug/clk/clk_summary")
    require(check.startswith(b'mpsoc\n') and b'1325000000' in check and b'250000000' in check, check)
    board = deploy(a.board, 'board', a.board_bin, {binary(c) for c in cases})
    peer = deploy(a.peer, 'peer', a.peer_bin, ['dperf-peer'])
    save(a.out/'deployment.json', dict(image=image, board=board, peer=peer, platform=a.platform,
                                      clock=check.decode(), link=LINK,
                                      sources={p.name:digest(p) for p in
                                               [*HERE.glob('*.py'), HERE/'measure.c', HERE.parent/'pages.py']}))
    measure(a, board)
    for c in cases:
        trial(a, c, board, peer)
    for host in [board, peer]:
        require(request(host['host'], 'cat /proc/sys/kernel/random/boot_id').decode().strip()==host['boot'], host)
    (a.out/'SHA256SUMS').write_text(''.join(f'{digest(p)}  {p.relative_to(a.out)}\n'
                                 for p in sorted(a.out.rglob('*')) if p.is_file()))
    (a.out/'DONE').touch()
    analyze([a.out], a.out/'summary')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    for action in ['plan','run','analyze']:
        p = sub.add_parser(action)
        if action != 'plan':
            p.add_argument('--out', required=True, type=Path)
        if action == 'analyze':
            p.add_argument('captures', type=Path, nargs='+')
            continue
        p.add_argument('--platform', choices=['idmauth','skio'], required=True)
        p.add_argument('--figure', choices=['4','5','both'], default='both')
        p.add_argument('--suite', choices=['all','core'], default='core')
        p.add_argument('--repeats', type=int, default=3)
        p.add_argument('--only', nargs='+', help='case-sampling labels from plan')
        if action == 'run':
            for role in ['board','peer']:
                p.add_argument('--'+role, required=True)
                p.add_argument('--'+role+'-bin', required=True, type=Path)
            p.add_argument('--image-dir', required=True, type=Path)
    a = cli.parse_args()
    if a.action == 'analyze':
        return analyze(a.captures, a.out)
    cases = plan(a)
    if a.action == 'plan':
        print(*(c['id'] for c in cases), sep='\n')
        return
    with (Path('/tmp')/f'skio-udp-{os.getuid()}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        collect(a, cases)


if __name__ == '__main__':
    main()
