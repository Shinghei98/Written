"""7e. Offline queue projections for a hypothetical pool of ready profile workers.

The production worker takes one job and exits. These projections assume healthy,
reusable slots before the first ready import, immediate pickup and no restarts.
They do not authorize capacity or model calls. See cohort.py for the existing
one-shot, minute-tick baseline and the separate database measurements.
"""
import argparse
from fractions import Fraction
from heapq import heapreplace
import json
from math import ceil


# Ready imports, seconds apart. Use the same regular spacing as cohort.py.
SCENARIOS = {"25_in_30m": (25, 72), "50_in_30m": (50, 36), "25_at_once": (25, 0)}
WAIT_SECONDS, PROFILE_SECONDS = 120, 900


def project(durations, spacing, workers, starts_per_minute=None):
    """FIFO, one job per slot. Optional global pacing spaces starts evenly.

    Durations are whole seconds of slot occupancy in arrival order, including
    any provider waits. The first job can start at time zero. Report nearest-
    rank p95 rounded up to a whole second, as measured from ready submission.
    """
    if not durations or any(type(d) is not int or d <= 0 for d in durations):
        raise ValueError("expected positive service times")
    if type(spacing) is not int or spacing < 0 or type(workers) is not int or workers < 1:
        raise ValueError("invalid arrival interval or worker count")
    if starts_per_minute is not None and (type(starts_per_minute) is not int or starts_per_minute < 1):
        raise ValueError("invalid start rate")
    gap = Fraction(60, starts_per_minute) if starts_per_minute else 0
    available = [0] * min(workers, len(durations))
    next_start = 0
    waits, finishes = [], []
    for index, duration in enumerate(durations):
        arrival = index * spacing
        start = max(arrival, available[0], next_start)
        heapreplace(available, start + duration)
        next_start = start + gap
        waits.append(start - arrival)
        finishes.append(start + duration - arrival)

    rank = ceil(len(durations) * 0.95) - 1
    wait = ceil(sorted(waits)[rank])
    finish = ceil(sorted(finishes)[rank])
    expired = sum(duration >= 7200 for duration in finishes)
    return dict(wait_p95_s=wait, finish_p95_s=finish, past_expiry=expired,
                fits_modeled_targets=wait <= WAIT_SECONDS and finish <= PROFILE_SECONDS and not expired)


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=positive, nargs="+", default=[4, 8, 16])
    parser.add_argument("--busy-seconds", type=positive, nargs="+", default=[45, 90, 150, 300, 537],
                        help="each value runs a separate constant-duration scenario")
    parser.add_argument("--starts-per-minute", type=positive,
                        help="optional evenly spaced pool-wide start limit, first start at t=0")
    args = parser.parse_args()
    cases = {}
    for name, (count, spacing) in SCENARIOS.items():
        cases[name] = {
            seconds: {n: project([seconds] * count, spacing, n, args.starts_per_minute)
                      for n in args.workers}
            for seconds in args.busy_seconds
        }
    print(json.dumps(dict(
        mode="offline hypothetical ready pool", live_calls=0,
        assumptions="FIFO from ready import, instant slot reuse, no retries, outages or quota stalls. "
                    "Null starts_per_minute means unlimited starts. Service times are scenarios.",
        starts_per_minute=args.starts_per_minute,
        targets_s=dict(wait_p95=WAIT_SECONDS, finish_p95=PROFILE_SECONDS),
        scenario_by_busy_seconds_by_worker_count=cases,
    ), indent=2))


if __name__ == "__main__":
    main()
