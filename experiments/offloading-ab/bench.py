"""Paired 82599 A/B test. No deployment, no register writes outside PMD."""
from pathlib import Path
import json, re, secrets, subprocess as sp, threading, time
from lab import BASE, HOSTS, preflight, command, query, check
import shlex,sys
MODES=('native','offloading')
CASES=[(d,n) for n in (64,512,1500) for d in ('tx','rx')]
def schedule():
    for r in range(6):
        for d,n in (CASES if r%2==0 else CASES[::-1]):
            order=MODES if r%2==0 else MODES[::-1]
            for pos,m in enumerate(order):
                yield (f'p{r+1}-{d}-{n}-{pos+1}-{m}',m,d,n)
def args(d,n):
    tx=d=='tx'
    common=['--size',str(n),'--burst','32','--mbufs','4096','--seconds']
    return {
        'board':['--'+d,*common,'6','--ring-depth','512']+(['--dst-mac',HOSTS['peer']['mac']] if tx else []),
        'peer':['--rx' if tx else '--tx',*common,'13' if tx else '9']+([] if tx else ['--dst-mac',HOSTS['board']['mac']])
    }
def load_json(p): return json.loads(Path(p).read_text())
def verify(folder,mode,d,n):
    tx=d=='tx'
    inputs=load_json(folder/'inputs.json')
    a,b=[(folder/(s+'.log')).read_text() for s in ('board','peer')]
    for s,log,free in [('board',a,1024),('peer',b,2048)]:
        assert inputs[s]['app']==args(d,n)[s]
        expected = preflight(s)
        assert all(inputs[s][k] == v for k,v in expected.items() if k != 'hashes')
        assert inputs[s]['hashes']['simpleperf'] == expected['hashes']['simpleperf']
        assert f'FREE {free}' in log and 'EXIT 0' in log and 'Link Up - speed 10000 Mbps' in log
        assert 'ierrors=0   oerrors=0' in log
    assert inputs['board']['mode']==mode and HOSTS['board']['boot'] in a
    assert '250000000' in a and 'REG after'+' 0'*11+'\n' in a
    assert 'offloading halt=0 state=3 error=0 qs=00000000 addr=0000000000000000 denied=0' in a
    assert 'STUDY_READY hardware=0 worker_cpu=3 pmu=0' in b
    start,run,halt=[int(re.search('AB_'+s+r' path=([a-f0-9]{8})',a)[1],16) for s in ('START','RUN','HALT')]
    expected=0x41420000 | (7 if mode=='native' else 0x58 if tx else 0x68)
    assert (start & 0xffffff01)==(expected & 0xffffff01) and run==expected and halt==(expected&~1),(hex(start),hex(run),hex(halt))
    conf='rx=none tx=ixgbe_xmit_pkts_simple rx_free=0 tx_free=32 rs=32 depth=512' if tx else 'rx=ixgbe_recv_pkts tx=none rx_free=8 tx_free=0 rs=0 depth=512'
    assert conf in a and f'cpu=0 direction={d} size={n} burst=32 mbufs=4096' in a
    if tx: assert 'offloading TX Scalar simple RS=32 free=32 WB_RO=0' in a
    cpu=re.search(r'CPU_KHZ (\S+)',a)[1]
    raw,=re.findall('^AB_RESULT (.*)$',a,re.M)
    fields={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',raw)}
    sec=fields['ticks']/fields['hz']
    assert 2<=fields['warm_ticks']/fields['hz']<2.01 and 6<=sec<6.01
    assert fields['warm'] and fields['packets'] and not fields['errors'] and not fields['nombuf']
    assert abs(fields['packets']-fields['nic'])<4096
    assert fields['total']==fields['final']
    def counter(log,key): return int(re.search(r'\b'+key+r'=(\d+)',log)[1])
    assert fields['final']==counter(a,'opackets' if tx else 'ipackets')
    assert fields['final_missed']==counter(a,'imissed')
    remote=counter(b,'ipackets' if tx else 'opackets')
    missed=counter(b,'imissed')
    worker=int(re.search(r'WORKER_TOTAL packets=(\d+)',b)[1])
    assert remote==worker and remote*n==counter(b,'ibytes' if tx else 'obytes')
    assert (remote+missed==fields['final'] if tx else remote==fields['final']+fields['final_missed']),(remote,missed,fields)
    mpps=fields['packets']/sec/1e6
    return dict(case=folder.name,mode=mode,direction=d,size=n,seconds=sec,cpu_khz=cpu,path=hex(run),**fields,
                peer=remote,peer_missed=missed,Mpps=mpps,Gbps=mpps*n*8/1000,wire_Gbps=mpps*(n+24)*8/1000)


def one(name,mode,d,n):
    assert mode in MODES and (d,n) in CASES and re.fullmatch('[a-z0-9-]+',name)
    folder=BASE/'runs'/name
    folder.mkdir(parents=True,exist_ok=False)
    cfg={k:preflight(k) for k in ('board','peer')}
    cfg['board']['mode']=mode
    gate='ready-'+secrets.token_hex(9)+'.go'
    for role in cfg:
        cfg[role].update(app=args(d,n)[role],kind='simpleperf',prefix='skio-'+secrets.token_hex(5))
    (folder/'inputs.json').write_text(json.dumps(dict(cfg,gate=gate),indent=2))
    procs={}; threads=[]; logs={'board':[],'peer':[]}
    def reader(role):
        with (folder/(role+'.log')).open('x') as out:
            for line in procs[role].stdout:
                logs[role].append(line)
                out.write(line); out.flush()
    try:
        for role in ('board','peer'):
            cmd=command(cfg[role])
            if role=='peer' and d=='rx':
                cmd[-1]='export BC_START_FILE='+gate+'; '+cmd[-1]
            procs[role]=sp.Popen(cmd,stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.STDOUT,text=True,bufsize=1)
            t=threading.Thread(target=reader,args=(role,),daemon=True)
            threads.append(t); t.start()
        deadline=time.monotonic()+30
        while 'AB_READY' not in ''.join(logs['board']) or 'STUDY_READY' not in ''.join(logs['peer']):
            assert time.monotonic()<deadline and all(p.poll() is None for p in procs.values()),name
            time.sleep(.01)
        if d=='tx':
            procs['board'].stdin.write('go\n'); procs['board'].stdin.flush()
        else:
            query('peer','cd '+shlex.quote(cfg['peer']['path'])+' && umask 077 && set -C && : > '+gate)
    finally:
        for p in procs.values():
            p.stdin.close()
        for p in procs.values():
            p.wait(timeout=108)
        for t in threads: t.join()
    assert all(p.returncode==0 for p in procs.values())
    row=verify(folder,mode,d,n)
    (folder/'result.json').write_text(json.dumps(row,indent=2)+'\n')
    print(name,round(row['Mpps'],5),'Mpps',row['path'],'missed',row['missed'],'peer_missed',row['peer_missed'],flush=True)

if __name__ == '__main__':
    if sys.argv[1:] != ['matrix']:
        raise SystemExit('Usage: bench.py matrix')
    (BASE/'runs').mkdir()
    check()
    for case in schedule():
        one(*case)
    check()
