"""Only run inside the private stage after image, port and occupancy checks."""
from pathlib import Path
import os,sys,signal,time,hashlib,mmap,struct,socket,subprocess as sp,json
args=json.loads(sys.argv[1])
isboard=args['role']=='board'
assert socket.gethostname()==args['hostname']
assert (Path.cwd().stat().st_uid==os.geteuid() and Path.cwd().stat().st_mode & 0o077==0)
lock=socket.socket(socket.AF_UNIX)
lock.bind('\0skio-overhead')
def sha(f):
    return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def idle():
    for proc in Path('/proc').glob('[0-9]*/comm'):
        try:
            assert not proc.read_text().startswith(('simpleperf','dperf','dpdk-','ringcheck','spdk','fio')),str(proc)
        except (FileNotFoundError, ProcessLookupError): pass
    pages=Path('/sys/kernel/mm/hugepages/hugepages-2048kB')
    free=int((pages/'free_hugepages').read_text())
    total=int((pages/'nr_hugepages').read_text())
    assert free==total==(1024 if isboard else 2048),(free,total)
    return free
for file,digest in args['hashes'].items(): assert sha(file)==digest
pci=Path('/sys/bus/pci/devices')/('0000:01:00.0' if isboard else '0000:02:00.0')
assert (pci/'device').read_text().strip()=='0x10fb' and (pci/'vendor').read_text().strip()=='0x8086'
assert (pci/'driver').resolve().name=='vfio-pci'
group=(pci/'iommu_group').resolve(strict=True).name
for f in ('/dev/hugepages','/dev/vfio/vfio','/dev/vfio/'+group):
    assert os.access(f,os.R_OK | os.W_OK), f
boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
print('IDLE',boot,group,idle())
if isboard:
    assert not sp.check_output(['who']).strip()
    assert Path('/sys/class/fpga_manager/fpga0/state').read_text().strip()=='operating'
    assert Path('/sys/bus/platform/devices/81000000.dbchecker/driver').resolve().name=='vfio-platform'
    assert boot==args['boot']
    for k,v in args['sd'].items(): assert sha('/mnt/'+k)==v
    clk=[l.split() for l in Path('/sys/kernel/debug/clk/clk_summary').read_text().splitlines() if l.strip().startswith('pl1_ref ')]
    print('PL',clk)
    assert len(clk)==1 and clk[0][4]=='250000000'
if args['kind']=='check': sys.exit(0)
def status(label):
    if not isboard: return [0]*6
    with open('/dev/mem','rb',buffering=0,opener=lambda p,f: os.open(p,f|os.O_SYNC)) as fd:
        with mmap.mmap(fd.fileno(),4096,mmap.MAP_SHARED,mmap.PROT_READ,offset=0x81000000) as m:
            data=[struct.unpack_from('<I',m,o)[0] for o in (4,8,12,16,20,24,0x10c,0x110,0x114,0x12c,0x130)]
    print('REG',label,*data)
    return data
assert not any(status('before'))
prog=args['kind']
assert prog == 'simpleperf'
cmd=['stdbuf','-oL','-eL','./'+prog,'--lcores=0@'+('2' if isboard else '3'),'-a',pci.name,'--no-telemetry','--file-prefix='+args['prefix'],'--huge-unlink=always','-m','128','--']+args['app']
print('CMD',*cmd)
env=dict(os.environ,BC_PMU='0')
if isboard:
    env['SKIO_AB']=args.get('mode','offloading')
    assert env['SKIO_AB'] in ('native','offloading')
    freq=Path('/sys/devices/system/cpu/cpu2/cpufreq/scaling_cur_freq')
    print('CPU_KHZ',freq.read_text().strip() if freq.exists() else 'unavailable')
child=sp.Popen(cmd,env=env)
start=time.monotonic()
observed=set()
cancel=False
while child.poll() is None:
    elapsed=time.monotonic()-start
    if isboard:
        with open('/dev/mem','rb',buffering=0,opener=lambda p,f: os.open(p,f|os.O_SYNC)) as fd:
            with mmap.mmap(fd.fileno(),4096,mmap.MAP_SHARED,mmap.PROT_READ,offset=0x81000000) as m:
                state=struct.unpack_from('<I',m,4)[0]
        if state not in observed and state not in (0,5):
            status('during')
            observed.add(state)
    if elapsed>85 and not cancel:
        cancel=True
        child.send_signal(signal.SIGINT)
    if elapsed>100:
        print('Timed out, preserving process state',child.pid)
        sys.exit(92)
    time.sleep(.05)
print('EXIT',child.returncode)
assert not any(status('after'))
print('FREE',idle())
sys.exit(child.returncode)
