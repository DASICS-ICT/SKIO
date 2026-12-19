"""Re-read each raw log and report adjacent paired contrasts."""
from bench import BASE, schedule, CASES, MODES, verify, load_json
import statistics as st
import csv,json,math,sys
partial='--partial' in sys.argv
data=[]
for name,mode,d,n in schedule():
    folder=BASE/'runs'/name
    if partial and not (folder/'result.json').exists(): continue
    row=verify(folder,mode,d,n)
    assert row==load_json(folder/'result.json')
    data.append(row)
print(len(data),'validated trials')
if not partial:
    assert len(data)==72 and len(set(r['hz'] for r in data))==1
    with (BASE/'measurements.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys())
        w.writeheader()
        w.writerows(data)
stats=[]
for d,n in CASES:
    a,b=[[r for r in data if r['mode']==mode and (r['direction'],r['size'])==(d,n)] for mode in MODES]
    num=min(len(a),len(b))
    if not num: continue
    a,b=a[:num],b[:num]
    row=dict(direction=d,size=n,pairs=num)
    for x,y in zip(a,b):
        assert x['case'].split('-')[0]==y['case'].split('-')[0] and x['hz']==y['hz']
    for mode,group in zip(MODES,[a,b]):
        vals=[r['Mpps'] for r in group]
        row[mode]=dict(Mpps=st.mean(vals),median=st.median(vals),min=min(vals),max=max(vals),
            Gbps=st.mean(r['Gbps'] for r in group),wire_Gbps=st.mean(r['wire_Gbps'] for r in group),
            received_Mpps=st.mean(r['nic']/r['seconds']/1e6 for r in group),
            offered_Mpps=st.mean((r['nic']+r['missed'])/r['seconds']/1e6 for r in group),
            missed_pct=100*sum(r['missed'] for r in group)/sum(r['missed']+r['nic'] for r in group),
            peer_missed=sum(r['peer_missed'] for r in group))
    paired=[100*(1-y['Mpps']/x['Mpps']) for x,y in zip(a,b)]
    row.update(overhead_pct=100*(1-row['offloading']['Mpps']/row['native']['Mpps']),
        paired_pct=paired,paired_mean=st.mean(paired),paired_median=st.median(paired))
    if num==6:
        width=2.570582*st.stdev(paired)/math.sqrt(6)
        row.update(paired_95=[st.mean(paired)-width,st.mean(paired)+width],
                   native_first=st.mean(paired[::2]),offloading_first=st.mean(paired[1::2]))
    stats.append(row)
    print(d,n,num,*[round(row[m]['Mpps'],5) for m in MODES],round(row['overhead_pct'],4),'%', [round(v,4) for v in paired])
if not partial:
    (BASE/'summary.json').write_text(json.dumps(stats,indent=2)+'\n')
