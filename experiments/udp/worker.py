"""Run on the board only. Record the register layout of the selected image."""
from pathlib import Path
import json, mmap, os, struct, subprocess, sys, time

import socket
lock = socket.socket(socket.AF_UNIX)
lock.bind('\0skio-overhead')
mode, delay, filename, binary, expect, queue = sys.argv[1:]
queue = int(queue)
assert queue in (0, 1024, 2048, 4096, 8192)
assert mode in ('dmaauth','native','skio-nc','skio')
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==expect
delay=int(delay)
assert delay in (0,19)
auth=mode=='dmaauth'
en=1 if auth else (0 if mode=='native' else 3)
fd=os.open('/dev/mem',os.O_RDONLY|os.O_SYNC)
def page(addr):
    return mmap.mmap(fd,4096,mmap.MAP_SHARED,mmap.PROT_READ,offset=addr)
regs,lat,clock=map(page,[0x81000000,0x81800000,0xff5e0000])
def get(page,off=0): return struct.unpack_from('<I',page,off)[0]
def write(addr,val):
    subprocess.run(['busybox','devmem',hex(addr),'32',hex(val)],check=True)
def measure(phase):
    values=dict(phase=phase,monotonic=time.monotonic(),enable=get(regs),delay=get(lat),clock=get(clock,0xc4),
                errors=list(struct.unpack_from('<4I',regs,4 if auth else 16)))
    if not auth: values['refill']=get(regs,0x2c)
    print(json.dumps(values),flush=True)
    assert not any(values['errors']) and values['clock']==0x01010402
    if phase!='before':
        assert values['delay']==delay
        if not auth:assert values['refill']==1
    return values['enable']
assert measure('before')==0
assert get(lat)==0
for link in Path('/proc').glob('[0-9]*/fd/*'):
    try:
        assert not str(link.readlink()).startswith('/dev/vfio/')
    except FileNotFoundError:
        pass
initial_refill = None if auth else get(regs, 0x2c)
try:
    if not auth:
        write(0x81000004,0x80010000)
        write(0x81000000,0)
        write(0x81000004,0xc0000000)
        write(0x8100002c,1)
    write(0x81800000,delay)
    assert measure('prepared')==0
    env=dict(os.environ)
    if mode.startswith('skio'):
        env.update(DBCHECKER_LEGACY_ALLOC='0',DBCHECKER_TRACE='0',DBCHECKER_FORCE_CLEAN='0')
    perf=None
    with open(filename+'.log','xb') as out:
        start=time.monotonic()
        p=subprocess.Popen([binary,'-c',filename],stdout=out,stderr=subprocess.STDOUT,env=env)
        try:
            while p.poll() is None:
                elapsed=time.monotonic()-start
                if queue and elapsed >= 17 and perf is None:
                    events='l1d_cache,l1d_cache_refill,l2d_cache,l2d_cache_refill,cpu_cycles,inst_retired'
                    with open(filename+'.perf','xb') as log:
                        perf=subprocess.Popen(['perf','stat','-e',events,'-p',str(p.pid),'--','sleep','10'],
                                              stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, LC_ALL='C'))
                status=measure('running')
                if 4<=elapsed<=30: assert status==en, (elapsed,status,en)
                assert elapsed<85
                time.sleep(1)
            assert p.returncode==0,p.returncode
            assert time.monotonic()-start>=30
            if queue:
                assert perf is not None and perf.wait(timeout=12)==0
            final=measure('finished')
            assert final in (0,en)
            if final==en and en:write(0x81000000,0)
            assert measure('idle')==0
        finally:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=15)
            if perf is not None and perf.poll() is None:
                perf.wait(timeout=12)
finally:
    if get(regs) == en and en:
        write(0x81000000,0)
    assert get(regs)==0
    write(0x81800000,0)
    if not auth:
        write(0x8100002c,initial_refill)
    assert get(lat)==0
