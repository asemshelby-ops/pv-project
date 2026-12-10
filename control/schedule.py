"""Generate /schedule.csv for the ESP32 spray-block scheduler (Part 7, ENABLE_BLOCKS 1).

Duties come from control.design.sequence() (the exact same seeded block randomization used by
pv_ctrl_logic.c), so scheduled blocks stay balanced across arms and are 100 % reproducible from
the seed alone.

    python -m control.schedule --seed 12345 --start 2026-12-15 --days 5 \\
        --times 07:00,08:30,10:00,11:30 --minutes 2 --arms 0 30 50 70 100 -o schedule.csv
"""
import argparse
import datetime as dt
import pathlib
import sys

from control import design

HEADER = "date,start_utc,minutes,duty"


def generate_rows(seed, start_date, n_days, times_utc, minutes, arms=(0, 30, 50, 70, 100)):
    """Return list of (date_str, start_utc, minutes, duty) tuples from seeded block randomization."""
    if n_days < 1:
        raise ValueError("n_days must be >= 1")
    if minutes < 1:
        raise ValueError("minutes must be >= 1")
    if not times_utc:
        raise ValueError("times_utc must not be empty")
    if len(arms) < 2 or len(arms) > 8:
        raise ValueError("arms must have 2 to 8 duties")
    d0 = dt.date.fromisoformat(start_date)
    slots = []
    for day_off in range(n_days):
        day = (d0 + dt.timedelta(days=day_off)).isoformat()
        for t in times_utc:
            parts = t.strip().split(":")
            if len(parts) not in (2, 3):
                raise ValueError(f"bad UTC time {t!r}; expected HH:MM or HH:MM:SS")
            hh, mm = int(parts[0]), int(parts[1])
            ss = int(parts[2]) if len(parts) == 3 else 0
            if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
                raise ValueError(f"time out of range: {t!r}")
            slots.append((day, f"{hh:02d}:{mm:02d}" + (f":{ss:02d}" if len(parts) == 3 else "")))
    seq = design.sequence(seed, list(arms), len(slots))
    return [(day, t_utc, int(minutes), int(duty)) for (day, t_utc), (_, _, duty) in zip(slots, seq)]


def format_csv(seed, start_date, n_days, times_utc, minutes, arms=(0, 30, 50, 70, 100)):
    rows = generate_rows(seed, start_date, n_days, times_utc, minutes, arms)
    meta = f"# seed={seed} arms={' '.join(str(a) for a in arms)}"
    body = [f"{d},{t},{m},{duty}" for d, t, m, duty in rows]
    return "\n".join([meta, HEADER, *body]) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, required=True, help="block-randomization seed")
    ap.add_argument("--start", required=True, help="first UTC date (YYYY-MM-DD)")
    ap.add_argument("--days", type=int, default=5, help="number of UTC days")
    ap.add_argument("--times", default="07:00,08:30,10:00,11:30",
                    help="comma-separated UTC start times (HH:MM)")
    ap.add_argument("--minutes", type=int, default=2, help="spray duration per block (minutes)")
    ap.add_argument("--arms", type=int, nargs="+", default=[0, 30, 50, 70, 100],
                    help="arm duties in percent (default: 0 30 50 70 100)")
    ap.add_argument("-o", "--out", default=None, help="output path (default: stdout)")
    a = ap.parse_args(argv)
    text = format_csv(a.seed, a.start, a.days, [t for t in a.times.split(",") if t.strip()],
                      a.minutes, a.arms)
    if a.out:
        pathlib.Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
