"""Run only on a preconfigured, isolated pair of lab hosts. No deployment."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp

from build import EXPECTED

if not __debug__:
    raise RuntimeError("Run without -O so workload and device checks are active")
HERE = Path(__file__).resolve().parent
BASE = Path(os.environ['SKIO_AB_DIR']).resolve()
HOSTS = json.loads((BASE / 'hosts.json').read_text())
REFS = {key: sha for sha, key in (s.split() for s in
        (HERE.parents[1] / 'configs/reference.sha256').read_text().splitlines() if s.strip())}


def preflight(role):
    host = HOSTS[role]
    assert role in ('board', 'peer')
    assert re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', host['mac'])
    assert Path(host['path']).is_absolute()
    digest = EXPECTED if role == 'board' else REFS['peer/simpleperf-peer.debug']
    data = dict(role=role, path=host['path'], hostname=host['hostname'],
                hashes={'simpleperf': digest})
    if role == 'board':
        sd = {f: REFS['offloading/' + f] for f in ('BOOT.bin', 'zynqmp.dtb')}
        sd['Image'] = host['kernel_sha256']
        data.update(boot=host['boot'], sd=sd)
    return data


def ssh(role, cmd):
    return ['ssh', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=7',
            '-oServerAliveInterval=8', '-oServerAliveCountMax=3', '--', HOSTS[role]['ssh'], cmd]


def command(data):
    cmd = shlex.join(['python3', '-I', '-u', '-c', (HERE/'remote.py').read_text(), json.dumps(data)])
    return ssh(data['role'], 'cd ' + shlex.quote(data['path']) + ' && exec ' + cmd)


def check():
    for role in ('board', 'peer'):
        sp.run(command(dict(preflight(role), kind='check')), stdin=sp.DEVNULL, timeout=30, check=True)


def query(role, cmd):
    sp.run(ssh(role, cmd), stdin=sp.DEVNULL, timeout=30, check=True)
