"""Compare fixed conditions. For small increments report their absolute difference."""
from statistics import mean

from matrix import METRICS, order, require, table
from readings import reading


def contrasts(items):
    """Only compare cases from the same board binary family, size and clock."""
    for group, direction, size in sorted({(c.group, c.direction, c.size) for c in items}):
        eligible = [c for c in items if (c.group, c.direction, c.size) == (group, direction, size)
                    and not c.packet_c and not c.pace_us and c.cores == 1]
        lookup = {(c.mode, c.hw): c for c in eligible}
        if group in ('complete', 'rx-stream'):
            mode = 'drv_current' if group == 'complete' else 'drv_rx_all_ok'
            pairs = [('maintenance', 'native_direct', mode), ('checker', mode, mode)]
        elif group in ('one-entry', 'low-tx'):
            pairs = [('hot_record', 'diag_full', 'diag_one'),
                     ('residual', 'native_direct', 'diag_one'),
                     ('original', 'native_direct', 'original')]
        elif group == 'cache-core':
            pairs = [('compact', 'original', 'compact'), ('checker', 'fast', 'fast')]
        else:
            pairs = [('maintenance', 'native', 'original'), ('hot_with_barrier', 'full_on', 'single_on'),
                     ('hot_without_barrier', 'full_off', 'single_off'),
                     ('remove_barrier_full', 'full_on', 'full_off'),
                     ('remove_barrier_single', 'single_on', 'single_off')]
        for label, left, right in pairs:
            first = lookup.get((left, 0))
            second = lookup.get((right, int(label == 'checker')))
            if not first or not second:
                continue
            require(first.hz == second.hz, 'Frequency mismatch')
            row = dict(group=group, direction=direction, size=size, hz=first.hz, effect=label,
                       before=first.tag(1).rsplit('_', 1)[0], after=second.tag(1).rsplit('_', 1)[0])
            for metric in METRICS:
                a, b = getattr(first, metric), getattr(second, metric)
                x, y = items[first][metric], items[second][metric]
                if metric == 'Mpps':
                    metric = 'rate_pct'
                    old, delta = 100*(b/a-1), 100*(y/x-1)
                else:
                    old, delta = b-a, y-x
                row['historical_'+metric] = old
                row['measured_'+metric] = delta
                row['difference_'+metric] = delta-old
            yield row


def analyze(runs, out, rows, repeats):
    out.mkdir(parents=True, exist_ok=False)
    samples = {c: [] for c in rows}
    trials = []
    for c, r in order(rows, repeats):
        try:
            v = reading(c, r, runs)
        except Exception as err:
            raise ValueError(f'{c.group}/{c.tag(r)}: {err}') from err
        trials.append(dict(c.identity(), repeat=r, **v))
        samples[c].append(v)
    table(out/'trials.csv', trials)
    summaries = {}
    for c, runs_for_case in samples.items():
        result = c.identity()
        result['repeats'] = len(runs_for_case)
        for key in runs_for_case[0]:
            values = [v[key] for v in runs_for_case]
            result[key] = mean(values)
            if key in METRICS:
                ref = result['historical_'+key] = getattr(c, key)
                result['span_'+key] = max(values)-min(values)
                result['delta_'+key] = result[key]-ref
                if key in ('cycles', 'Mpps'):
                    result['delta_pct_'+key] = 100*(result[key]/ref-1)
        result['review'] = any(abs(result['delta_pct_'+key]) > 5 for key in ('Mpps', 'cycles'))
        summaries[c] = result
    table(out/'means.csv', list(summaries.values()))
    comparisons = list(contrasts(summaries))
    table(out/'contrasts.csv', comparisons)
    review = sum(row['review'] for row in summaries.values())
    print(f'{len(rows)} conditions, {len(trials)} trials, {review} over 5% (cycles or Mpps)')
    for v in comparisons:
        if v['size'] == 64:
            print(f"{v['group']} {v['direction']} {v['effect']} "
                  f"cycles/pkt {v['historical_cycles']:+.2f} -> {v['measured_cycles']:+.2f}, "
                  f"rate {v['historical_rate_pct']:+.2f}% -> {v['measured_rate_pct']:+.2f}%")
    return review
