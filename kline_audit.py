"""Audit one continuous, fixed-interval OHLCV series offline."""
import argparse
import csv
import io
import json
import re
import sys
import zipfile
import zlib
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
SCALES = {10: 1_000_000, 13: 1_000, 16: 1}
HEADER = ["open", "high", "low", "close", "volume"]


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def interval(text):
    match = re.fullmatch(r"([1-9][0-9]{0,4})([smhd])", text)
    if not match:
        raise argparse.ArgumentTypeError("use a fixed interval such as 1m or 4h")
    seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]
    if 86400 % seconds:
        raise argparse.ArgumentTypeError("interval must divide a UTC day exactly")
    return seconds


def instant(text):
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None or dt.microsecond or not 2001 <= dt.year <= 2285:
            raise ValueError
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        raise argparse.ArgumentTypeError("use an ISO timestamp with offset and whole seconds, e.g. 2025-01-01T00:00Z")


@contextmanager
def input_stream(path):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            members = [x for x in archive.infolist() if x.filename.lower().endswith(".csv")]
            if len(members) != 1:
                raise ValueError("ZIP must contain exactly one CSV")
            with archive.open(members[0]) as raw:
                with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
                    yield stream
    else:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield stream


def audit(stream, step, *, start=None, end=None, limit=10):
    """Count all findings. Bound examples separately from missing ranges."""
    if step <= 0 or 86400 % step or limit < 0:
        raise ValueError("invalid interval or limit")
    if (start is None) != (end is None):
        raise ValueError("provide --start and --end together")
    if start is not None and (start >= end or start % step or end % step):
        raise ValueError("window must increase and align to the UTC interval grid")

    seen, slots = set(), set()
    counts = Counter()
    examples, gaps = [], []
    previous = None
    rows = 0
    first = True
    reader = csv.reader(stream, strict=True)

    def issue(kind):
        counts[kind] += 1
        if len(examples) < limit:
            examples.append({"line": reader.line_num, "issue": kind})

    for fields in reader:
        if not fields:
            continue
        cells = [x.strip() for x in fields[:6]]
        if first:
            first = False
            label = cells[0].lower().replace(" ", "_")
            if label in {"open_time", "opentime", "timestamp", "time"}:
                if [x.lower() for x in cells[1:]] != HEADER:
                    raise ValueError("expected open,high,low,close,volume after timestamp")
                continue
        rows += 1
        if len(cells) < 6:
            issue("short_row")
            continue
        stamp = cells[0]
        if len(stamp) not in SCALES or not stamp.isascii() or not stamp.isdigit() or stamp.startswith("0"):
            issue("bad_time")
            continue
        micros = int(stamp) * SCALES[len(stamp)]
        if micros in seen:
            issue("duplicate")
        seen.add(micros)
        if previous is not None and micros < previous:
            issue("out_of_order")
        previous = micros
        if micros % (step * 1_000_000):
            issue("off_grid")
        else:
            t = micros // 1_000_000
            if start is not None and not start <= t < end:
                issue("outside_window")
            else:
                slots.add(t)

        try:
            if not all(NUMBER.fullmatch(v) for v in cells[1:]):
                raise InvalidOperation
            o, h, low, c, volume = map(Decimal, cells[1:])
        except InvalidOperation:
            issue("bad_number")
            continue
        if not (0 < low <= min(o, c) <= max(o, c) <= h):
            issue("invalid_ohlc")
        if volume < 0:
            issue("negative_volume")

    if not rows:
        counts["empty"] = 1
    if start is None and slots:
        start, end = min(slots), max(slots) + step

    def gap(left, right):
        if left < right:
            n = (right - left) // step
            counts["missing"] += n
            if len(gaps) < limit:
                gaps.append({"start": utc(left), "end_exclusive": utc(right), "bars": n})

    if start is not None:
        cursor = start
        for t in sorted(slots):
            gap(cursor, t)
            cursor = t + step
        gap(cursor, end)

    return dict(rows=rows, interval_seconds=step, occupied=len(slots),
                expected=(end - start) // step if start is not None else None,
                counts=dict(counts), examples=examples, gaps=gaps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="UTF-8 CSV or single-CSV ZIP")
    parser.add_argument("-i", "--interval", type=interval, required=True, help="e.g. 1m, 15m, 4h")
    parser.add_argument("--start", type=instant, help="inclusive ISO time with UTC offset")
    parser.add_argument("--end", type=instant, help="exclusive ISO time with UTC offset")
    parser.add_argument("--limit", type=int, default=10, help="max examples and gap ranges to print")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    if (args.start is None) != (args.end is None):
        parser.error("provide --start and --end together")
    try:
        with input_stream(args.file) as stream:
            report = audit(stream, args.interval, start=args.start, end=args.end, limit=args.limit)
    except (OSError, ValueError, csv.Error, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "CHECK" if report["counts"] else "OK"
        total = report["expected"] if report["expected"] is not None else "?"
        print(f"{status}  {report['rows']} rows | {report['occupied']}/{total} time slots")
        for kind, n in report["counts"].items():
            print(f"  {kind}: {n}")
        for item in report["examples"]:
            print(f"  line {item['line']}: {item['issue']}")
        for g in report["gaps"]:
            print(f"  missing {g['bars']} in [{g['start']}, {g['end_exclusive']})")
    return int(bool(report["counts"]))


if __name__ == "__main__":
    sys.exit(main())
