#!/usr/bin/env python3
"""Compare archived ICCD26 measurements with the final paper. No board or network access."""
import argparse
import ast
import csv
from decimal import Decimal, ROUND_DOWN
import hashlib
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys

import resources

HERE = Path(__file__).resolve().parent
SIZES = (64, 128, 256, 512, 1024, 1460)
MODES = {"Native": "native", "iDMAAUTH": "dmaauth", "SKIO-NC": "skio-nc", "SKIO-C": "skio"}
inputs = {}


def require(test, context):
    if not test:
        raise ValueError(str(context))


def source(path):
    return str(path.relative_to(EXPERIMENTS.parent)) if path.is_relative_to(EXPERIMENTS.parent) else str(path)


def read(path):
    raw = path.read_bytes()
    inputs[source(path)] = hashlib.sha256(raw).hexdigest()
    return raw.decode()


def arrays(paper, script):
    """Read the actual arrays without executing any paper code."""
    path = paper / "plot_scripts" / script
    result = {}
    for node in ast.parse(read(path)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, (ast.List, ast.Dict)):
                try:
                    result[node.targets[0].id] = ast.literal_eval(node.value)
                except ValueError:
                    continue
    return result


def capture(text, pattern, context):
    match = re.search(pattern, text, re.M)
    require(match, (context, pattern))
    return match[1]


def samples(path, field, depth=None):
    """Use the same eleven seconds as the original UDP and scalability collectors."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", read(path))
    require("DBCHECKER: error detected" not in text, path)
    if depth:
        require(f"Effective queue depth: RXD={depth} TXD={depth}" in text, path)
    values = []
    missed = []
    for second, block in re.findall(r"^seconds\s+(\d+)\b([\s\S]*?)(?=^seconds |\Z)", text, re.M):
        if 15 <= int(second) <= 25:
            def count(k):
                return int(capture(block, rf"\b{k}\s+([\d,]+)", (path, second)).replace(",", ""))
            require(count("dropTx") == count("ierrors") == count("oerrors") == 0, (path, second))
            values.append((int(second), count(field)))
            missed.append(count("imissed"))
    require([sec for sec, _ in values] == list(range(15, 26)), path)
    require(min(v for _, v in values) > 0, path)
    return statistics.mean(v for _, v in values) / 1e9, max(missed)


def registers(stem, delay, enabled, perf=False):
    status = read(stem.with_suffix(".status")).strip()
    if perf:
        # Both collector and archived analyzer accept a bounded traffic client (timeout 124).
        require(status in ("client_rc=124\nperf_rc=0", "client_rc=0\nperf_rc=0"), stem)
    else:
        require(status == "run_rc=0", stem)
    lines = read(Path(str(stem) + "_registers.log")).splitlines()
    expect = {"ERR_CNT": 0, "ERR_ADDR_LO": 0, "ERR_ADDR_HI": 0, "ERR_INFO": 0,
              "REFILL_CFG": 1, "MMIO_DELAY": {20: 0, 96: 19}[delay]}
    enables = set()
    for line in lines:
        d = {k: int(v, 16) for k, v in re.findall(r"(\w+)=(0x[0-9A-Fa-f]+)", line)}
        require(all(d.get(k) == v for k, v in expect.items()), (stem, line))
        enables.add(d["EN"])
    require((3 in enables if enabled else enables == {0}), (stem, enables))


def result(raw, plotted, digits, truncate=False):
    if raw is None:
        return "plot_only"
    if truncate:
        # The old run.sh invokes bc with scale=3, not printf rounding.
        computed = Decimal(str(raw)).quantize(Decimal("0.001"), rounding=ROUND_DOWN)
    else:
        computed = round(raw, digits)
    return "match" if float(computed) == plotted else "different"


def mmio_table(paper):
    """Table II has rounded input latencies. Check the arithmetic only."""
    tex = read(paper / "tex/introduction.tex")
    table = tex.split(r"\label{tab:latency_comparison}")[1].split(r"\end{table}")[0]
    rows = []
    for item in table.splitlines():
        fields = item.strip().rstrip("\\").split(" & ")
        if len(fields) != 4 or not fields[1][0].isdigit():
            continue
        platform = fields[0].split("\\")[0]
        llc, mmio, ratio = map(float, fields[1:])
        rows.append(dict(platform=platform, llc_ns=llc, mmio_ns=mmio, paper_ratio=ratio,
                         recomputed_ratio=mmio/llc, comparison=result(mmio/llc, ratio, 2),
                         evidence="paper_arithmetic_only"))
    require(len(rows) == 5, "Table II entries")
    return rows


def network(paper):
    ref = arrays(paper, "net_thpt_sensitivity.py")
    require(tuple(map(int, ref["packet_sizes"])) == SIZES, "paper packet sizes")
    rows = []
    for delay, subdir in [(20, "no-mmio-delay"), (96, "rerun")]:
        panel = ref[f"data_{delay}ns"]
        for name, mode in MODES.items():
            for n, size in enumerate(SIZES):
                target = panel[name][n]
                raw = missed = None
                paths = []
                rule = "nearest_0.001"
                proof = "register_log"
                if name.startswith("SKIO"):
                    stem = UDP / ("20260911-new-hardware-full-" + subdir) / f"{mode}_{size}B"
                    registers(stem, delay, True)
                    paths = [Path(str(stem) + "_server.log")]
                    raw, missed = samples(paths[0], "bitsTx")
                elif name == "Native":
                    # run1 dates to September. run2/run3 predate it. The old run1 is unavailable.
                    runs = [1] if delay == 20 else [2, 3]
                    paths = [UDP / f"native_{size}B_run{r}_server.log" for r in runs]
                    measurements = [samples(p, "bitsTx") for p in paths]
                    require(all(result(v, target, 3, True) == "match" for v, _ in measurements),
                            ("Native candidates disagree at plot precision", paths))
                    raw = statistics.mean(v for v, _ in measurements)
                    missed = max(m for _, m in measurements)
                    proof = "candidate_no_delay_log"
                    rule = "truncate_0.001"
                elif delay == 20:
                    paths = [UDP / f"dmaauth_{size}B_run1_server.log"]
                    raw, missed = samples(paths[0], "bitsTx")
                    proof = "candidate_no_delay_log"
                else:
                    proof = "plot_only"
                    rule = ""
                rows.append(dict(mmio_ns=delay, udp_payload_B=size, mode=name, plot_Gbps=target,
                                 plot_pct_native=100 * target / panel["Native"][n],
                                 archive_Gbps=raw, imissed_max=missed, display_rule=rule,
                                 comparison=result(raw, target, 3, rule.startswith("truncate")),
                                 evidence=proof, inputs="|".join(map(source, paths))))
    ratios = []
    for size in SIZES:
        for delay in (20, 96):
            group = {r["mode"]: r for r in rows if r["udp_payload_B"] == size and r["mmio_ns"] == delay}
            base = group["iDMAAUTH"]
            for mode in ("SKIO-NC", "SKIO-C"):
                r = group[mode]
                ratios.append(dict(mmio_ns=delay, udp_payload_B=size, mode=mode,
                                   plot_ratio_idmaauth=r["plot_Gbps"]/base["plot_Gbps"],
                                   archive_ratio_idmaauth=(r["archive_Gbps"]/base["archive_Gbps"]
                                                            if base["archive_Gbps"] else None),
                                   denominator_evidence=base["evidence"]))
    return rows, ratios


def scalability(paper):
    thpt = arrays(paper, "net_scale_thpt.py")
    perf = arrays(paper, "net_scale_perf.py")
    require(thpt["desc_total"] == perf["desc_total"] == ["2048", "4096", "8192", "16384"], "depths")
    rows = []
    for mode, key in [("native", "n"), ("skio-nc", "snc")]:
        for n, total in enumerate(thpt["desc_total"]):
            depth = int(total) // 2
            base = SCALE / f"20260911-latest-hardware-mmio96ns-{mode}-1k-8k"
            stem = base / f"{mode}_qd{depth}"
            registers(stem, 96, mode == "skio-nc", perf=True)
            log = stem.with_suffix(".log")
            speed, missed = samples(log, "bitsRx", depth)
            counters = Path(str(stem)+"_perf.log")
            text = read(counters)
            def event(name):
                return int(capture(text, rf"^\s*([\d,]+)\s+{name}\b", counters).replace(",", ""))
            hits = 100 * (1 - event("l2d_cache_refill") / event("l2d_cache"))
            ipc = event("inst_retired") / event("cpu_cycles")
            for metric, value, plot_value, path in [
                    ("Gbps", speed, thpt[key+"_thpt"][n], log),
                    ("L2D_hit_pct", hits, perf[key+"_l2d"][n], counters),
                    ("IPC", ipc, perf[key+"_ipc"][n], counters)]:
                rows.append(dict(mode=mode, descriptors=int(total), RXD=depth, TXD=depth,
                                 metric=metric, plot=plot_value, archive=value,
                                 comparison=result(value, plot_value, 2), imissed_max=missed,
                                 input=source(path)))
    return rows


def storage(paper):
    seq = arrays(paper, "sto_seq.py")
    rand = arrays(paper, "sto_iops.py")
    require(seq["blocks"] == ["4K", "8K", "16K", "32K", "64K", "128K"], "block sizes")
    require(rand["labels"] == list(MODES), "IOPS labels")
    rows = []
    for name, mode in MODES.items():
        for block in [b.lower() for b in seq["blocks"]] + ["rr"]:
            random = block == "rr"
            workload = "rr" if random else "sr_"+block
            if random:
                target = rand["iops"][rand["labels"].index(name)]
            else:
                key = {"skio":"skio_c", "skio-nc":"skio_nc"}.get(mode, mode)
                target = seq[key][seq["blocks"].index(block.upper())]
            if mode.startswith("skio"):
                path = STORAGE / "20260910-fixed-hardware-mmio96ns" / f"{mode}_{workload}.log"
                text = read(path)
                for key, expected in [("en",3),("err_count",0),("refill_cfg",1),("mmio_delay",19)]:
                    require(int(capture(text,rf"^REG {key} (0x\w+)", path),16)==expected, path)
                data, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
                options = data["global options"]
                require(options["iodepth"]=="64" and options["bs"]==("4k" if random else block)
                        and options["rw"]==("randread" if random else "read"), path)
                job, = data["jobs"]
                require(job["error"] == 0, path)
                r = job["read"]
                value = r["iops"]/1000 if random else r["bw_bytes"]/2**20
                digits = 3 if random else 2
                proof = "register_log"
            else:
                path = STORAGE / f"{mode}_{workload}.log"
                text = read(path)
                require("iodepth=64" in text and "err= 0:" in text, path)
                require(("rw=randread" if random else "rw=read") in text, path)
                key = r"read: IOPS=([\d.]+)k" if random else r"read: IOPS=\S+, BW=([\d.]+)MiB/s"
                value = float(capture(text, key, path))
                digits = 0
                proof = "fio_text_no_delay_log"
            rows.append(dict(mode=name, workload=workload, unit="KIOPS" if random else "MiB/s",
                             plot=target, archive=value, comparison=result(value, target, digits),
                             evidence=proof, input=source(path)))
    return rows


def latency():
    rows = []
    for smmu, log in [("on", "smmu-on-20260824/latest-cci-l2.log"),
                      ("off", "noiommu-20260907/dbte-noiommu-l2hit-20260907.log")]:
        path = CDMA / log
        text = read(path)
        def number(name):
            return int(capture(text,rf"\b{name}=(\d+)",path))
        require("mode=l2-hot" in text and number("anomalous")==number("total_hit")==0, path)
        cycles = number("total_penalty")
        misses = number("total_miss")
        clock = float(capture(text,r"clock=([\d.]+) MHz",path))
        require(misses==2*number("samples") and clock==250, path)
        snoop = int(capture(text,r"^\s*(\d+)\s+CCI_400_r1/si_r_data_last_hs_snoop",path))
        requests = int(capture(text,r"^\s*(\d+)\s+CCI_400_r1/si_rrq_hs_inner_or_outershareable",path))
        rows.append(dict(smmu=smmu, penalty_cycles=cycles, misses=misses, clock_MHz=clock,
                         archive_ns=cycles/misses*1000/clock, snoop=snoop, shareable=requests,
                         snoop_pct=100*snoop/requests if requests else None, input=source(path)))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True, help='baseline measurements directory')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.archive = args.archive.resolve()
    args.out.mkdir(parents=True)
    subprocess.run(['sha256sum', '--quiet', '-c', 'SHA256SUMS'], cwd=args.archive, check=True)
    global EXPERIMENTS, UDP, SCALE, STORAGE, CDMA
    EXPERIMENTS = args.archive / 'experiments'
    UDP = EXPERIMENTS / 'udp-flood/results'
    SCALE = EXPERIMENTS / 'metadata-scalability/results'
    STORAGE = EXPERIMENTS / 'fio-spdk/results'
    CDMA = EXPERIMENTS / 'dbte-latency/results'
    args.paper = args.archive / 'iccd26'
    prev = EXPERIMENTS / 'reproduction-20261203'
    resources.summary(prev/'resources', args.out)
    for subdir, runs in [('original', EXPERIMENTS/'dbchecker-pipelined-check'), ('replay', prev/'board/runs')]:
        subprocess.run([sys.executable, HERE/'overhead/main.py', 'archive', '--runs', runs,
                        '--out', args.out/subdir], check=True)
    read(args.paper / "tex/evaluation.tex")
    read(args.paper / "plot_scripts/net_scale.py")
    read(args.paper / "plot_scripts/sto_perf.py")
    read(EXPERIMENTS / "udp-flood/scripts/run.sh")
    net, ratios = network(args.paper)
    tables = {"table2.csv": mmio_table(args.paper), "fig4.csv": net, "fig4-ratios.csv": ratios,
              "fig5.csv": scalability(args.paper), "fig6.csv": storage(args.paper), "refill.csv": latency()}
    args.out.mkdir(parents=True, exist_ok=True)
    differences = []
    for name, rows in tables.items():
        with (args.out/name).open("w",newline="") as out:
            writer = csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(name, len(rows), "rows")
        differences.extend(r for r in rows if r.get("comparison") == "different")
    with (args.out/"inputs.sha256").open("w") as out:
        for path, digest in sorted(inputs.items()):
            out.write(f"{digest}  {path}\n")
    require(not differences, differences)
    print("64 B SKIO-NC / iDMAAUTH using the rounded values in Fig. 4:")
    for r in ratios:
        if r["udp_payload_B"] == 64 and r["mode"] == "SKIO-NC":
            print(f'{r["mmio_ns"]} ns: {r["plot_ratio_idmaauth"]:.2f}x ({r["denominator_evidence"]})')
    print("Missing raw throughput logs:", sum(r["comparison"] == "plot_only" for r in net))


if __name__ == "__main__":
    main()
