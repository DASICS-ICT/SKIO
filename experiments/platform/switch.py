"""Install a verified BOOT.bin and DTB on the dedicated board and confirm reboot."""
import argparse
from pathlib import Path
import hashlib
import json
import re
import shlex
import subprocess
import time

FILES = ('BOOT.bin', 'zynqmp.dtb')
REMOTE = r"""
from pathlib import Path
import hashlib, os, shutil, socket, subprocess
lock = socket.socket(socket.AF_UNIX)
lock.bind('\0skio-overhead')
def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)
mnt = Path('/mnt')
def verify(base, want):
    for name, sha in want.items():
        require(hashlib.sha256((base/name).read_bytes()).hexdigest() == sha, str(base/name))
require(socket.gethostname() == 'mpsoc', 'Unexpected board')
require(Path('/proc/sys/kernel/random/boot_id').read_text().strip() == boot, 'Boot ID changed')
require(subprocess.check_output(['findmnt', '-n', '-o', 'SOURCE', '/mnt']).strip() == b'/dev/mmcblk0p1', 'SD mount')
require(not subprocess.check_output(['who']).strip(), 'Interactive board session')
for proc in Path('/proc').glob('[0-9]*'):
    try:
        require(not (proc/'comm').read_text().startswith(('dperf','simpleperf','dpdk-','fio','spdk')), 'Busy board')
        for fd in (proc/'fd').iterdir():
            require(not str(fd.readlink()).startswith('/dev/vfio/'), 'VFIO busy')
    except FileNotFoundError:
        continue
stage = Path(stage)
verify(mnt, old)
verify(stage, new)
backup = stage/'previous'
backup.mkdir()
for name in old:
    shutil.copyfile(mnt/name, backup/name)
os.sync()
verify(backup, old)
def install(source, want):
    for name in want:
        shutil.copyfile(source/name, mnt/name)
    os.sync()
    verify(mnt, want)
try:
    install(stage, new)
except BaseException:
    install(backup, old)
    raise
print('Verified SD boot files. Previous files saved at', backup)
"""


def hashes(directory):
    return {n:hashlib.sha256((directory/n).read_bytes()).hexdigest() for n in FILES}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--board', required=True)
    for opt in ['current','target','out']:
        cli.add_argument('--'+opt, type=Path, required=True)
    cli.add_argument('--reboot', action='store_true', required=True,
                     help='explicitly request an SD update and reboot')
    args = cli.parse_args()
    old, new = hashes(args.current), hashes(args.target)
    if old == new or not all((args.target/n).stat().st_size for n in FILES):
        cli.error('Expected a different and nonempty boot pair')
    args.out.mkdir(parents=True)
    ssh = ['ssh','-oBatchMode=yes','-oStrictHostKeyChecking=yes','-oConnectTimeout=6',
           '-oServerAliveInterval=5','-oServerAliveCountMax=3','--',args.board]

    def remote(cmd, data=None, timeout=55):
        return subprocess.check_output(ssh+[cmd],input=data,timeout=timeout).decode().strip()

    def boot_id():
        return remote('cat /proc/sys/kernel/random/boot_id', timeout=16)

    before = boot_id()
    stage = remote('test "$(hostname)" = mpsoc && mktemp -d /root/skio-boot-XXXXXXXX')
    if not re.fullmatch('/root/skio-boot-[a-zA-Z0-9]+', stage):
        raise ValueError(stage)
    state = dict(old=old, new=new, boot=before, stage=stage)
    log = args.out/'switch.json'
    log.write_text(json.dumps(state, indent=2)+'\n')
    print('Staging', stage, flush=True)
    for name in FILES:
        remote('umask 077; set -C; cat > '+shlex.quote(stage+'/'+name),
               (args.target/name).read_bytes(), timeout=185)
    print(remote('python3 -I -', ('globals().update('+repr(state)+')\n'+REMOTE).encode()), flush=True)
    state['sd_verified'] = True
    log.write_text(json.dumps(state, indent=2)+'\n')
    rc = subprocess.run(ssh+['reboot'],timeout=25).returncode
    if rc not in (0,255):
        raise RuntimeError('Could not request reboot')
    deadline = time.monotonic()+300
    while time.monotonic()<deadline:
        time.sleep(5)
        try:
            after = boot_id()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
        if after and after != before:
            break
    else:
        raise RuntimeError(f'Boot not confirmed. Recovery files are in {args.current}')
    state['new_boot'] = after
    log.write_text(json.dumps(state, indent=2)+'\n')
    check = remote("""set -eu
        for i in $(seq 1 60); do
            if systemctl is-active --quiet rc-local.service; then break; fi
            sleep 2
        done
        systemctl is-active --quiet rc-local.service
        cat /sys/class/fpga_manager/fpga0/state
        readlink /sys/bus/pci/devices/0000:01:00.0/driver
        readlink /sys/bus/platform/devices/81000000.dbchecker/driver
        grep ^HugePages /proc/meminfo
        cd /mnt && sha256sum BOOT.bin zynqmp.dtb""",timeout=145)
    state['checks'] = check
    log.write_text(json.dumps(state, indent=2)+'\n')
    if not all(t in check for t in ['operating','vfio-platform','vfio-pci',*new.values()]):
        raise RuntimeError(check)
    print('Boot verified', after, check, sep='\n')


if __name__ == '__main__':
    main()
