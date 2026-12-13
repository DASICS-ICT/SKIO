"""Coordinate two private benchmark sessions over verified SSH hosts."""
import contextlib
from datetime import datetime
import json
from pathlib import Path
import re
import secrets
import select
import shlex
import subprocess as sp
import time

from matrix import ROOT, SPEED, digest, order, require, save, udp_config
from readings import reading, records, state


def binaries(rows, peer, dirs):
    refs = {name: sha for sha, name in
            (line.split() for line in (ROOT/'configs/reference.sha256').read_text().splitlines())}
    role = 'peer' if peer else 'board'
    result = {}
    for name in sorted({c.peer if peer else c.binary for c in rows}):
        matches = [d / name for d in dirs if (d/name).is_file()]
        require(len(matches) == 1, f'Need exactly one {role}/{name}, found {matches}')
        require(digest(matches[0]) == refs[role+'/'+name], f'Unexpected {role}/{name} SHA-256')
        result[name] = matches[0]
    result['worker.py'] = Path(__file__).with_name('worker.py')
    result['pages.py'] = ROOT/'experiments/pages.py'
    return result


class Host:
    def __init__(self, host, role, out, files, image):
        self.host, self.role, self.out = host, role, out
        self.files, self.image = files, image
        self.ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                    '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=10',
                    '-o', 'ServerAliveCountMax=3', '--', host]

    def request(self, op, **kwargs):
        self.session.stdin.write(json.dumps(dict(op=op, **kwargs)) + '\n')
        self.session.stdin.flush()
        require(select.select([self.session.stdout], [], [], 105)[0], f'{self.role} {op} timeout')
        response = self.session.stdout.readline()
        if not response:
            raise RuntimeError(f'{self.role} stopped during {op}. Inspect {self.role}.stderr and {self.remote}')
        return json.loads(response)

    def __enter__(self):
        self.remote = sp.check_output(self.ssh + ['mktemp -d /tmp/skio-measure-XXXXXXXX'],
                                      text=True, timeout=30).strip()
        require(re.fullmatch('/tmp/skio-measure-[A-Za-z0-9]+', self.remote), self.remote)
        print(self.role, self.remote, flush=True)
        hashes = {name: digest(path) for name, path in self.files.items()}
        if self.image:
            for name in ('BOOT.bin', 'zynqmp.dtb'):
                hashes['/mnt/'+name] = digest(self.image/name)
        save(self.out/(self.role+'-deployment.json'),
             dict(host=self.host, remote=self.remote, files=hashes))
        for name, path in self.files.items():
            dest = shlex.quote(self.remote+'/'+name)
            with path.open('rb') as f:
                sp.run(self.ssh + [f'umask 077; cat >{dest} && chmod 700 {dest}'],
                       stdin=f, check=True, timeout=130)
        command = f'cd {self.remote} && exec python3 -u worker.py {self.role}'
        with (self.out/(self.role+'.stderr')).open('xb') as err:
            self.session = sp.Popen(self.ssh + [command], stdin=sp.PIPE, stdout=sp.PIPE,
                                    stderr=err, text=True)
        try:
            self.initial = self.request('preflight', hashes=hashes)
            save(self.out/(self.role+'-before.json'), self.initial)
            if self.image:
                state(self.initial['state'], 1325000000, 0)
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        with contextlib.suppress(BrokenPipeError):
            self.session.stdin.close()
        code = self.session.wait(timeout=90)
        require(code == 0, f'{self.role} worker failed, see {self.role}.stderr')

    def __exit__(self, kind, error, tb):
        try:
            if self.session.poll() is None:
                final = self.request('finish')
                save(self.out/(self.role+'-after.json'), final)
                if self.image:
                    state(final['state'], 1325000000, 0)
                for k in set(self.initial) - {'state'}:
                    require(self.initial[k] == final[k], f'{self.role}: {k} changed')
        finally:
            self.close()
        if kind is None:
            # Delete only this successfully archived session in a unique private directory.
            cleanup = f'''from pathlib import Path
import shutil
p = Path({self.remote!r})
if p.resolve(strict=True) != p:
    raise ValueError(p)
shutil.rmtree(p)'''
            sp.run(self.ssh+[shlex.join(['python3', '-c', cleanup])], check=True, timeout=60)


def launch(c, r, tag, prefix, peer):
    binary = './' + (c.peer if peer else c.binary)
    args = ['env']
    if c.simple:
        args.extend([f'BC_PMU={int(not peer)}', f'BC_START_FILE={tag}.go'])
    if not peer:
        args.append('BC_MODE=' + c.mode)
    if not c.simple:
        if not peer and c.group == 'cache-core':
            args.append(f'BC_HW={c.hw}')
        return dict(tag=tag, args=args+[binary, '-c', tag+'.conf'], conf=udp_config(c, peer))
    if c.formal and not peer:
        args.extend([f'BC_PACKET_C={c.packet_c}', f'BC_HW_ENABLE={c.hw}', f'BC_PACE_US={c.pace_us}'])
        if c.mode == 'compact' and r == 1:
            args.append('BC_SELFTEST=1')
    tx = (c.direction == 'rx') == peer
    args.extend(['stdbuf', '-oL', '-eL', binary, '--lcores=0@' + ('3' if peer else '2'),
                 '-a', '0000:02:00.0' if peer else '0000:01:00.0', '--file-prefix=' + prefix,
                 '--no-telemetry', '--', '--tx' if tx else '--rx', '--size', str(c.size),
                 '--burst', '32', '--mbufs', '4096', '--seconds', str(c.seconds if tx else 3600)])
    return dict(tag=tag, args=args, conf=None)


def one(c, r, out, board, peer, prefix, number):
    tag = c.tag(r)
    raw = c.folder(out/'runs')
    raw.mkdir(parents=True, exist_ok=True)

    def file(suffix):
        return raw / (tag + suffix)

    def wait(host, suffix, stop=False):
        result = host.request('wait', stop=stop)
        file('_'+suffix+'.log').write_text(result['log'])
        require(result['rc'] == 0, f'{tag}: {host.role} rc={result["rc"]}')
        return result

    before = board.request('speed', khz=SPEED[c.hz])
    state(before, c.hz, 0)
    commands = {host.role: launch(c, r, f't{number}', prefix, host == peer)
                for host in (board, peer)}
    data = dict(c.identity(), hardware=c.hw, tag=tag, repeat=r, before=before,
                started=datetime.now().astimezone().isoformat(), commands=commands)
    save(file('_config.json'), data)
    board.request('launch', **commands['board'])
    if c.simple:
        peer.request('launch', **commands['peer'])
        data['ready'] = board.request('ready', marker='STUDY_READY', delay=0)
        peer.request('ready', marker='STUDY_READY', delay=0)
        state(data['ready'], c.hz, 3*c.hw, False)
        tx, rx = (board, peer) if c.direction == 'tx' else (peer, board)
        rx.request('go')
        tx.request('go')
        results = {tx: wait(tx, tx.role)}
        time.sleep(.2)
        results[rx] = wait(rx, rx.role, True)
        data['after'] = results[board]['state']
        data['pmu_windows'] = records(results[board]['log'], 'WORKER_PMU')
    else:
        for role, suffix in [('board', 'server'), ('peer', 'client')]:
            file('_'+suffix+'.conf').write_text(commands[role]['conf'])
        marker = 'STUDY_READY' if c.group == 'cache-core' else 'BREAKDOWN_MODE mode='+c.mode
        ready = board.request('ready', marker=marker, delay=5)
        state(ready, c.hz, 3*c.hw, False)
        save(file('_mode.json'), ready['hardware'])
        peer.request('launch', **commands['peer'])
        peer.request('ready', marker='', delay=5)
        wait(peer, 'client')
        result = wait(board, 'server')
        state(result['state'], c.hz, 0)
        file('_monitor.jsonl').write_text(result['samples'])
        save(file('_registers.json'), dict(before=before['hardware'], after=result['state']['hardware'],
             clock=before['clock'], samples=list(map(json.loads, result['samples'].splitlines())),
             monitor_errors=[]))
    save(file('.json'), data)
    return reading(c, r, out/'runs')


def capture(args, rows):
    out = args.out
    files = [binaries(rows, which, dirs) for which, dirs in
             [(False, args.board_bin), (True, args.peer_bin)]]
    prefix = 'skio-' + secrets.token_hex(5)
    with contextlib.ExitStack() as stack:
        peer = stack.enter_context(Host(args.peer, 'peer', out, files[1], None))
        board = stack.enter_context(Host(args.board, 'board', out, files[0], args.image_dir))
        if args.action == 'preflight':
            return
        for i, (c, r) in enumerate(order(rows, args.repeats), 1):
            print(f'{i}/{len(rows)*args.repeats} {c.group} {c.tag(r)}', flush=True)
            result = one(c, r, out, board, peer, prefix, i)
            print(f"  {result['Mpps']:.4f} Mpps  {result['cycles']:.2f} cycles/pkt", flush=True)
