"""Offline regressions against both archived sets, including the supplemental TX runs."""
import csv
import json
from math import isclose
from pathlib import Path
import shlex
import sys
from tempfile import TemporaryDirectory

from capture import launch
from matrix import METRICS, cases, order, require
from report import analyze


def endpoint_check(raw, rows):
    for case, repeat in order(rows, 2):
        if not case.simple:
            # dperf configurations are validated when reading each raw sample.
            continue
        record = case.folder(raw) / (case.tag(repeat) + '.json')
        commands = json.loads(record.read_text())['commands']
        for peer in (False, True):
            marker = '--lcores=0@3' if peer else '--lcores=0@2'
            legacy = next(cmd for cmd in commands.values() if marker in cmd)
            original = shlex.split(shlex.split(legacy)[2].split('exec ')[1])
            current = launch(case, repeat, 'test', 'skio-test', peer)['args']
            for args in (original, current):
                args[args.index('stdbuf')+3] = 'program'
                for name in ('BC_START_FILE=', '--file-prefix='):
                    pos, = [i for i, a in enumerate(args) if a.startswith(name)]
                    args[pos] = name
            require(original == current, record)


def reference_check(means, baseline, label):
    def read(path):
        with path.open() as f:
            return list(csv.DictReader(f))

    data = baseline/'reproduction-20261203'
    index = {(d['experiment'], d['direction'] or 'udp', d['size'] or d['payload_bytes'],
              d['mode'] or d['allocator'], d['cores'] or '1', d['hardware'] or '0',
              d['packet_c'] or '0', d['pace_us'] or '0'): d for d in read(data/'board/configurations.csv')}
    low = {(d['frame_bytes'], d['mode_or_difference']): d for d in read(data/'proposal/p26-comparison.csv')}
    for d in read(means):
        if d['group'] == 'low-tx':
            row = low[d['size'], d['mode']]
            wanted = row['archive' if label == 'historical' else label]
            require(isclose(float(d['Mpps']), float(wanted)), d)
        else:
            key = tuple(d[k] for k in ('group', 'direction', 'size', 'mode', 'cores', 'hw',
                                      'packet_c', 'pace_us'))
            for k in METRICS:
                require(isclose(float(d[k]), float(index[key][label+'_'+k]), abs_tol=1e-11),
                        (key, label, k))


def main(root):
    rows = cases('all', None, None)
    require(len(rows) == 221 and len(cases('formal', None, None)) == 215
            and len(cases('core', None, None)) == 21, 'Changed matrix')
    replay = root/'reproduction-20261203/board/runs'
    endpoint_check(replay, rows)
    for label, runs in [('historical', root/'dbchecker-pipelined-check'), ('replay', replay)]:
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/'report'
            require(not analyze(runs, out, rows, 2), label)
            reference_check(out/'means.csv', root, label)
    print('Both archived matrices and launch settings match')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
