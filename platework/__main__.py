"""Command line entry points for the plate-review desk.

Examples (run from /workspace):

    python3 -m platework review examples/workshop-grants.json \
        examples/plate-bad-base.json --targets examples/base-jobs.json

    python3 -m platework design examples/workshop-grants.json \
        examples/base-jobs.json --strategy by-service

    python3 -m platework demo --out out
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .authority import load_authority
from .demo import run_demo
from .layout import design_layout
from .model import Grant, PlateSpec
from .review import review_plate


def _load_jobs(path: Path) -> list[Grant]:
    raw = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(raw, dict):
        raw = raw['jobs']
    return [Grant.from_dict(item) for item in raw]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python3 -m platework', description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)

    review_cmd = sub.add_parser('review', help='review one proposed plate')
    review_cmd.add_argument('grants', type=Path)
    review_cmd.add_argument('plate', type=Path)
    review_cmd.add_argument('--targets', type=Path, help='optional intended job list JSON')

    design_cmd = sub.add_parser('design', help='design a <=2-plate layout for jobs')
    design_cmd.add_argument('grants', type=Path)
    design_cmd.add_argument('jobs', type=Path)
    design_cmd.add_argument('--strategy', choices=['auto', 'by-service', 'by-process'],
                            default='auto')
    design_cmd.add_argument('--plates', type=int, default=2)
    design_cmd.add_argument('--prefix', default='PL')

    demo_cmd = sub.add_parser('demo', help='run the full local narrative simulation')
    demo_cmd.add_argument('--out', type=Path, default=Path('out'))

    options = parser.parse_args(argv)
    try:
        if options.action == 'review':
            authority = load_authority(options.grants)
            plate = PlateSpec.from_dict(json.loads(options.plate.read_text(encoding='utf-8')))
            targets = _load_jobs(options.targets) if options.targets else []
            report = review_plate(plate, authority, targets)
            print('\n'.join(report.explain_lines()))
            print('\n' + json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            return 0 if report.approved else 3
        if options.action == 'design':
            authority = load_authority(options.grants)
            jobs = _load_jobs(options.jobs)
            plan = design_layout(jobs, authority, max_plates=options.plates,
                                 strategy=options.strategy, prefix=options.prefix)
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
            return 0 if plan.feasible and plan.approved else 4
        if options.action == 'demo':
            result = run_demo(options.out)
            print(result.console_summary())
            return 0 if result.all_checks_passed else 5
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
