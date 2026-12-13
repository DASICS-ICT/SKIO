"""Read the routing and max-delay summaries produced by the NF-PCIe Vivado flow."""
import argparse
import json
from pathlib import Path
import re


def read(directory):
    status = (directory / 'post_route_status.rpt').read_text()

    def nets(name):
        return int(re.search(re.escape(name) + r'\.+\s*:\s*(\d+)', status)[1])

    total = nets('routable nets')
    routed = nets('fully routed nets')
    errors = nets('nets with routing errors')
    with (directory/'post_route_timing.rpt').open() as f:
        for line in f:
            if line.strip().startswith('WNS(ns)') and 'TNS(ns)' in line:
                next(f)
                wns, tns, failed, endpoints, *_ = next(f).split()
                break
        else:
            raise ValueError('Timing report lacks a WNS/TNS summary')
    if total != routed or not total or errors:
        raise ValueError(f'Incomplete routing: {routed}/{total}, {errors} errors')
    return dict(routable=total, fully_routed=routed, routing_errors=errors,
                wns_ns=float(wns), tns_ns=float(tns), setup_failing=int(failed),
                setup_endpoints=int(endpoints), setup_met=float(wns) >= 0 and int(failed) == 0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    data = read(parser.parse_args().directory)
    print(json.dumps(data, indent=2))
    if not data['setup_met']:
        raise SystemExit(2)
