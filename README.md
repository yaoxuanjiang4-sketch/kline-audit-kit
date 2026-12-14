# Kline Audit Kit

[中文说明](README.zh-CN.md) · Python 3.10+ · MIT · Standard library only

Check one continuous OHLCV time series before a backtest. Read a CSV or a single-CSV ZIP directly. Find missing bars, duplicate opens, out-of-order rows, grid offsets, impossible candles and negative volume. No account, network access or file changes.

## Try it

Run from the project directory. Both fixtures are synthetic.

```sh
python kline_audit.py examples/clean.csv -i 1m
python kline_audit.py examples/broken.csv -i 1m
```

The second command exits with code 1. Its six rows include a duplicate, a late arrival, a bad high, negative volume and a timestamp one second off the grid. After sorting unique aligned times, only 00:02 UTC is missing inside the observed range.

```text
CHECK  6 rows | 4/5 time slots
  duplicate: 1
  out_of_order: 1
  invalid_ohlc: 1
  negative_volume: 1
  off_grid: 1
  missing: 1
```

## Catch a truncated export

The default window runs from the earliest to the latest aligned open. To catch missing bars at the edges, specify both boundaries. This example expects six minutes starting at 08:00 in UTC+8. It also catches the absent 08:05 slot. The timestamp at 08:05:01 cannot fill that slot.

```sh
python kline_audit.py examples/broken.csv -i 1m --start 2025-01-01T08:00+08:00 --end 2025-01-01T08:06+08:00 --json
```

Windows include the start and exclude the end. Use whole seconds, explicit offsets and UTC grid boundaries. Reported ranges use UTC. An aligned open outside a requested window is flagged. Use `--limit 3` to show at most three row examples and three missing ranges while keeping complete counts.

## Input and interpretation

- One symbol, market and fixed interval per file. Use UTF-8 comma-separated records, with an optional header. The first six columns in order are `open_time,open,high,low,close,volume`. Also accepts `timestamp`, `time`, `open time` or `openTime` as the first header. Extra columns are ignored.
- Unix open times must have 10, 13 or 16 digits (seconds, milliseconds or microseconds). Each row is normalized independently. See the [Binance public archive layout](https://github.com/binance/binance-public-data#klines) for sample formats.
- Intervals such as `1s`, `3m`, `4h` and `1d` must divide a UTC day exactly. Closed sessions, exchange outages and intentional gaps need human review.
- A full-length row with a valid aligned timestamp occupies a slot even if its prices fail validation. Prices must be positive, with low and high enclosing open and close. Zero volume is valid. Decimal comparisons preserve input precision. Multiple findings may refer to one line.
- Duplicates count additional occurrences. Order checks compare adjacent parseable timestamps. Gap detection sorts unique aligned opens. Memory scales with unique timestamps. ZIP input is read in place. Use trusted archives.
- Exit codes are `0` for clean, `1` for findings and `2` for input or usage errors. In JSON, absent count keys mean zero. An empty series is flagged. A clean report cannot establish that prices are authentic or that the final bar has closed.

## Development

Run `python -B -m unittest -v`. To report a problem, include the command, Python version, expected result and a few synthetic rows. Keep private datasets and credentials out of issues.
