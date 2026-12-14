import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from kline_audit import audit, main

BASE = 1735689600
ROOT = Path(__file__).parent
WINDOW = ["--start", "2025-01-01T08:00+08:00", "--end", "2025-01-01T08:06+08:00"]


def row(t=BASE, values="1,2,1,2,0"):
    return f"{t},{values}\n"


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(map(str, args)))
    return code, out.getvalue(), err.getvalue()


class AuditTests(unittest.TestCase):
    def check(self, data, **kwargs):
        return audit(io.StringIO(data), 60, **kwargs)

    def test_examples(self):
        for name, status in [("clean", 0), ("broken", 1)]:
            code, out, _ = run_cli(ROOT / f"examples/{name}.csv", "-i", "1m", "--json")
            self.assertEqual(code, status)
            report = json.loads(out)
            if status:
                self.assertEqual(report["counts"], dict(duplicate=1, out_of_order=1,
                                 missing=1, invalid_ohlc=1, negative_volume=1, off_grid=1))
                self.assertEqual(report["gaps"][0]["start"], "2025-01-01T00:02:00Z")

    def test_units(self):
        data = row() + row((BASE + 60) * 1000) + row((BASE + 120) * 1000000)
        self.assertEqual(self.check(data)["counts"], {})
        self.assertEqual(self.check(row() + row(BASE * 1000))["counts"], {"duplicate": 1})

    def test_precision(self):
        self.assertEqual(self.check(row(BASE * 1000000 + 1))["counts"], {"off_grid": 1})
        r = self.check(row(values="1,2,1,2.00000000000000000000001,0"))
        self.assertEqual(r["counts"], {"invalid_ohlc": 1})

    def test_invalid(self):
        for v in ["NaN", "inf", "1_0", "", "2x"]:
            self.assertEqual(self.check(row(values=f"1,2,1,2,{v}"))["counts"], {"bad_number": 1})
        self.assertEqual(self.check("bad,1,2,1,1,0\n")["counts"], {"bad_time": 1})
        self.assertEqual(self.check("1,2\n")["counts"], {"short_row": 1})

    def test_empty(self):
        self.assertEqual(self.check("open_time,open,high,low,close,volume\n")["counts"], {"empty": 1})

    def test_unordered_and_gaps(self):
        r = self.check(row() + row(BASE + 180) + row(BASE + 60))
        self.assertEqual(r["counts"], {"out_of_order": 1, "missing": 1})
        self.assertEqual(r["gaps"][0]["end_exclusive"], "2025-01-01T00:03:00Z")

    def test_bounded_output(self):
        r = self.check(row() * 20 + row(BASE + 3600), limit=1)
        self.assertEqual(len(r["examples"]), 1)
        self.assertEqual(r["counts"], {"duplicate": 19, "missing": 59})

    def test_explicit_bounds(self):
        r = self.check(row(BASE + 120), start=BASE, end=BASE + 360)
        self.assertEqual([g["bars"] for g in r["gaps"]], [2, 3])
        self.assertEqual(r["counts"], {"missing": 5})
        r = self.check(row(BASE + 360), start=BASE, end=BASE + 360)
        self.assertEqual(r["counts"], {"outside_window": 1, "missing": 6})

    def test_zip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bars.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("a.csv", b"\xef\xbb\xbf" + (ROOT / "examples/clean.csv").read_bytes())
            self.assertEqual(run_cli(path, "-i", "1m", *WINDOW)[0], 0)
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("b.csv", row())
            self.assertEqual(run_cli(path, "-i", "1m")[0], 2)

    def test_cli_errors(self):
        self.assertEqual(run_cli(ROOT / "missing.zip", "-i", "1m")[0], 2)
        for args in [["-i", "1M"], ["-i", "0m"], ["-i", "1m", *WINDOW[:2]],
                     ["-i", "1m", "--start", "2025-01-01", *WINDOW[2:]]]:
            with self.assertRaises(SystemExit) as exc:
                run_cli(ROOT / "examples/clean.csv", *args)
            self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
