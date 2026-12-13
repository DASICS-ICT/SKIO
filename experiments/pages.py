"""Release residual DPDK default-prefix hugepages on the exclusive test port."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

PAGES = Path('/dev/hugepages')
POOL = Path('/sys/kernel/mm/hugepages/hugepages-2048kB')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def empty():
    require(not list(PAGES.glob('rtemap_*')), 'Default-prefix files already exist')
    return int((POOL/'free_hugepages').read_text())


def unused(names):
    # The board has no fuser. Root can inspect every mapping and open descriptor.
    root = os.geteuid() == 0
    for p in Path('/proc').glob('[0-9]*'):
        try:
            require(not (p/'comm').read_text().startswith(('simpleperf','dperf','dpdk-','fio','spdk')),
                    f'Active benchmark {p}')
            if root:
                for line in (p/'maps').read_text().splitlines():
                    require(line.split()[-1] not in names, f'Mapped by {p}')
                for fd in (p/'fd').iterdir():
                    try:
                        require(os.readlink(fd) not in names, f'Open by {p}')
                    except FileNotFoundError:
                        continue
        except (ProcessLookupError, FileNotFoundError):
            continue
    if not root:
        fuser = shutil.which('fuser')
        require(fuser, 'Cannot confirm file users')
        r = subprocess.run([fuser, *sorted(names)], capture_output=True, timeout=20)
        require(r.returncode == 1 and not r.stdout.strip() and not r.stderr.strip(), 'Files in use')


def reclaim(start_ns, end_ns, expected, *, dry=False):
    """Require an initially empty namespace and a completed launch window."""
    files = sorted(PAGES.glob('rtemap_*'))
    free = int((POOL/'free_hugepages').read_text())
    require(free + len(files) == expected, f'Page accounting changed: {free} + {len(files)} != {expected}')
    if not files:
        return 0
    require(set(subprocess.check_output(['findmnt','-n','-o','FSTYPE','-T',str(PAGES)]).split())
            == {b'hugetlbfs'}, 'Wrong mount')
    unused({str(p) for p in files})
    with ExitStack() as stack:
        owned = {}
        for p in files:
            require(re.fullmatch('rtemap_[0-9]+',p.name), p)
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            st = os.fstat(fd)
            require(st.st_nlink==1 and stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
                    and st.st_size==2097152 and start_ns <= st.st_ctime_ns <= end_ns, p)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            owned[p] = st.st_ino
        for p, inode in owned.items():
            require(p.lstat().st_ino==inode, f'Changed page {p}')
        if not dry:
            for p in owned:
                p.unlink()
    if not dry:
        require(empty() == expected, 'Free page count not restored')
    return len(files)
