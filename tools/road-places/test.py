#!/usr/bin/env python3
"""Offline tests using synthetic places and an in-memory HTTP opener."""
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import AbstractHTTPHandler

import fetch
import update

CSV = ("國道,服務區名稱,方位,地址,緯度,經度\n" +
       "".join(f"國道,測試{i},雙向,測試,23.{i:02},121\n" for i in range(15))).encode()
CPC = json.dumps([dict(類別="", 營業中=1, 緯度=24+i/1000, 經度=121, 站名="測試",
                       國道高速公路=0, 營業時間="", 地址="") for i in range(1000)]).encode()
PBF = b"\0\0\0\x0e\x0a\x09OSMHeader\x18\x01\x00"
MD5 = hashlib.md5(PBF, usedforsecurity=False).hexdigest().encode()


class Opener:
    def __init__(self):
        self.data = {fetch.CSV: CSV, fetch.CPC: CPC, fetch.MAP: PBF, fetch.MAP+".md5": MD5}
        self.calls = []

    def open(self, request, timeout):
        url = request.full_url
        self.calls.append(url)
        if url not in self.data:
            raise TimeoutError
        data = self.data[url]
        response = io.BytesIO(data.pop(0) if isinstance(data, list) else data)
        response.headers = {}
        return response


class Offline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw, self.pub = self.root / "raw", self.root / "pub"
        self.raw.mkdir()
        self.pub.mkdir()
        self.http = Opener()

    def fetch_files(self, code, *files):
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(fetch.fetch(self.raw, self.http, lambda _: None), code)
        self.assertEqual(len(log.getvalue().splitlines()), 3)
        self.assertEqual({p.name for p in self.raw.iterdir()}, set(files))

    def test_both_groups(self):
        self.fetch_files(0, *fetch.ROAD, fetch.PBF)

    def test_government_down(self):
        del self.http.data[fetch.CPC]
        self.fetch_files(0, fetch.ROAD[0], fetch.PBF)
        self.assertEqual(self.http.calls.count(fetch.CPC), 3)

    def test_map_down(self):
        del self.http.data[fetch.MAP]
        self.fetch_files(0, *fetch.ROAD)

    def test_both_down(self):
        self.http.data.clear()
        self.fetch_files(1)

    def test_error_pages(self):
        for url in (fetch.CSV, fetch.CPC, fetch.MAP):
            self.http.data[url] = b"<html>error</html>"
        self.http.data[fetch.MAP+".md5"] = hashlib.md5(b"<html>error</html>", usedforsecurity=False).hexdigest().encode()
        self.fetch_files(1)

    def test_short_or_missing_columns(self):
        self.http.data[fetch.CSV] = b"\n".join(CSV.splitlines()[:-1])
        self.http.data[fetch.CPC] = json.dumps([{}] * 1000).encode()
        self.fetch_files(0, fetch.PBF)

    def test_mismatch(self):
        self.http.data[fetch.MAP+".md5"] = b"0"*32
        self.fetch_files(0, *fetch.ROAD)
        self.assertEqual(self.http.calls.count(fetch.MAP), 2)

    def test_checksum_rollover(self):
        self.http.data[fetch.MAP+".md5"] = [b"0"*32, MD5]
        self.fetch_files(0, *fetch.ROAD, fetch.PBF)
        self.assertEqual(self.http.calls.count(fetch.MAP), 2)

    def test_redirect(self):
        for target in ("https://example.org/", fetch.CPC.replace("https:", "http:"), fetch.CPC.lower()):
            body_read = Mock()

            def respond(connection, request, **kwargs):
                if request.full_url == fetch.CPC:
                    response = io.BytesIO()
                    response.code, response.msg = 301, "Moved"
                    response.headers = {"location": target}
                    # Like HTTPResponse, a closed response returns EOF.
                    response.read = lambda: b"" if response.closed else body_read()
                    response.info = lambda: response.headers
                    return response
                self.http.data[target] = CPC
                response = self.http.open(request, request.timeout)
                response.info = lambda: response.headers
                response.code, response.msg = 200, "OK"
                return response

            with patch.object(AbstractHTTPHandler, "do_open", side_effect=respond), \
                    patch("urllib.request.getproxies", return_value={}), redirect_stdout(io.StringIO()):
                self.assertEqual(fetch.fetch(self.raw, sleep=lambda _: None), 0)
            body_read.assert_not_called()
            self.assertEqual(target in self.http.calls, target == fetch.CPC.lower())
            self.assertEqual((self.raw / "cpc.json").exists(), target == fetch.CPC.lower())

    def test_deadline(self):
        response = io.BytesIO(CSV)
        response.headers = {}
        response.read1 = lambda size: response.read(1)
        with patch.object(self.http, "open", return_value=response), \
                patch.object(fetch.time, "monotonic", side_effect=lambda: response.tell() * 61):
            with self.assertRaises(TimeoutError):
                fetch.download(self.http, fetch.CSV, self.raw / "slow", fetch.MB)
        self.assertEqual((self.raw / "slow").stat().st_size, 1)

    def test_oversize(self):
        row = CSV.splitlines(keepends=True)[1]
        self.http.data[fetch.CSV] = CSV + row * (2 * fetch.MB // len(row) + 1)
        self.fetch_files(0, fetch.ROAD[1], fetch.PBF)

    def stores(self, version="2025-01-01", count=20, lon=121):
        data = dict(osm3s=dict(timestamp_osm_base=version),
                    elements=[dict(type="node", id=i, lat=23+i/100, lon=lon,
                                   tags={"brand:wikidata": "Q259340"}) for i in range(count)])
        (self.raw / "osm.json").write_text(json.dumps(data))

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.pub.iterdir()}

    def baseline(self):
        self.stores()
        return self.baseline_files()

    def baseline_files(self):
        for file, data in zip(fetch.ROAD, (CSV, CPC)):
            (self.raw / file).write_bytes(data)
        subprocess.run([sys.executable, update.HERE / "build.py", self.raw, self.pub],
                       stdout=subprocess.DEVNULL, check=True)
        return self.snapshot()

    def run_update(self, code):
        quiet = partial(subprocess.run, stdout=subprocess.DEVNULL)
        with redirect_stdout(io.StringIO()), patch.object(subprocess, "run", quiet):
            self.assertEqual(update.update(self.root, self.raw, self.pub), code)
        return (self.root / "report.md").read_text()

    def test_count_refused(self):
        before = self.baseline()
        self.stores("2025-02-01", count=22)
        self.assertIn("超過 5%", self.run_update(1))
        self.assertEqual(before, self.snapshot())

    def test_no_change(self):
        before = self.baseline()
        self.stores("2025-02-01")
        self.run_update(3)
        self.assertEqual(before, self.snapshot())

    def test_only_stores_changed(self):
        before = self.baseline()
        self.stores("2025-02-01", lon=121.001)
        self.run_update(0)
        after = self.snapshot()
        self.assertEqual(set(after), {name + ext for name in ("tw-road", "tw-stores")
                                     for ext in (".json", ".wmplaces")})
        for name in ("tw-road", "tw-stores"):
            data = after[name + ".wmplaces"]
            info = json.loads(after[name + ".json"])
            self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(info["bytes"], len(data))
        db = sqlite3.connect(self.pub / "tw-stores.wmplaces")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT lat,lon FROM place ORDER BY lat").fetchall(),
                         [(round(23+i/100, 6), 121.001) for i in range(20)])
        self.assertEqual({f for f, data in after.items() if before[f] != data},
                         {"tw-stores.json", "tw-stores.wmplaces"})

    def test_bad_map(self):
        before = self.baseline()
        (self.raw / fetch.PBF).write_bytes(PBF)
        run = subprocess.run

        def extract(args, **kwargs):
            if args[1].name == "extract.py":
                args[-1].write_text("{")
                raise subprocess.CalledProcessError(1, args)
            return run(args, **kwargs)

        for checksum in (b"0"*32, MD5):
            (self.raw / (fetch.PBF + ".md5")).write_bytes(checksum)
            with patch.object(subprocess, "run", extract):
                self.assertIn("tw-stores 這次沒有更新", self.run_update(3))
            self.assertEqual(before, self.snapshot())

    def test_future_version(self):
        before = self.baseline()
        self.stores("9999-12-31", lon=121.001)
        self.assertIn("版本日期晚於今天", self.run_update(1))
        self.assertEqual(before, self.snapshot())

    def test_names_and_hours(self):
        stations = json.loads(CPC)
        for station, hours in zip(stations, ("08:99-18:00", "08:00-18:60", "08:00-24:01", "08:00-24:00")):
            station["營業時間"] = hours
        stations[-1].update(緯度=0, 站名="站\r\n::warning::測試")
        stations[0]["站名"] = "::區服務區\n::warning::站"
        (self.raw / "cpc.json").write_text(json.dumps(stations))
        (self.raw / "service-areas.csv").write_text(CSV.decode().replace("測試0", "::區"))
        log = subprocess.check_output([sys.executable, update.HERE / "build.py", self.raw, self.pub], text=True)
        self.assertFalse(any(line.startswith("::") for line in log.splitlines()))
        db = sqlite3.connect(self.pub / "tw-road.wmplaces")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT opens,closes FROM place WHERE kind=1 ORDER BY lat LIMIT 4").fetchall(),
                         [(None, None)] * 3 + [(480, 1440)])

    def named(self, names, version):
        self.stores(version)
        data = json.loads((self.raw / "osm.json").read_text())
        for element, name in zip(data["elements"], names):
            element["tags"]["name"] = name
        (self.raw / "osm.json").write_text(json.dumps(data))

    def saved_names(self):
        db = sqlite3.connect(self.pub / "tw-stores.wmplaces")
        self.addCleanup(db.close)
        return [r[0] for r in db.execute("SELECT name FROM place ORDER BY lat")]

    def test_shop_names(self):
        self.baseline()
        self.named(["7-ELEVEN 鵝鑾鼻門市", "7-ELEVEN", "統一超商(龍門)"], "2025-02-01")
        report = self.run_update(0)
        self.assertEqual(self.saved_names(), ["鵝鑾鼻門市", "", "龍門門市"] + [""] * 17)
        self.assertIn("7-ELEVEN 0 → 2", report)

    def test_untrusted_names(self):
        self.baseline()
        self.named(["店長 王小明 0912 345 678", "東京駅 Tokyo Station", "とうきょう", "未知", "Fresh愿橋門市", "7-ELEVEN 中正二店"], "2025-02-01")
        self.run_update(0)
        self.assertEqual(self.saved_names()[:6], ["", "", "", "", "Fresh愿橋門市", "中正二店"])

    def test_closed_stations(self):
        stations = json.loads(CPC)
        for station, name in zip(stations, ("甲(115/12/01暫停營業)", "乙(籌備中)", "丙(加油站整修暫停營業)")):
            station["站名"] = name
        self.stores()
        (self.raw / "service-areas.csv").write_bytes(CSV)
        (self.raw / "cpc.json").write_text(json.dumps(stations))
        subprocess.run([sys.executable, update.HERE / "build.py", self.raw, self.pub], stdout=subprocess.DEVNULL, check=True)
        db = sqlite3.connect(self.pub / "tw-road.wmplaces")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM place WHERE kind=1").fetchone()[0], 997)

    def test_nameless_area_refused(self):
        before = self.baseline()
        (self.raw / "service-areas.csv").write_bytes(CSV.replace("測試3,".encode(), b","))
        self.assertIn("建立資料庫失敗", self.run_update(1))
        self.assertEqual(before, self.snapshot())

    def test_renamed_shop(self):
        self.named(["甲門市"] * 20, "2025-01-01")
        self.baseline_files()
        self.named(["乙門市"] + ["甲門市"] * 19, "2025-02-01")
        self.assertIn("| 7-ELEVEN | 20 | 20 | 0 | 0 | 0 | 1 |", self.run_update(0))
        self.assertEqual(self.saved_names()[0], "乙門市")

    def test_lost_names_refused(self):
        self.named(["甲門市"] * 20, "2025-01-01")
        before = self.baseline_files()
        self.stores("2025-02-01")
        self.assertIn("店名從 20 個減為 0 個", self.run_update(1))
        self.assertEqual(before, self.snapshot())

    def test_file_without_names_refused(self):
        self.baseline()
        new = self.root / "new"
        new.mkdir()
        for name in ("tw-road", "tw-stores"):
            file = new / (name + ".wmplaces")
            file.write_bytes((self.pub / file.name).read_bytes())
            db = sqlite3.connect(file)
            db.execute("ALTER TABLE place DROP COLUMN name")
            db.commit()
            db.close()
            info = json.loads((self.pub / (name + ".json")).read_text())
            data = file.read_bytes()
            info.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            (new / (name + ".json")).write_text(json.dumps(info))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(update.check.check(self.pub, new, self.root / "r.md")[0], 1)
        self.assertIn("缺少名稱欄位", (self.root / "r.md").read_text())

    def test_partial(self):
        self.baseline()
        (self.raw / "osm.json").unlink()
        self.assertIn("tw-stores 這次沒有更新", self.run_update(3))
        (self.raw / "cpc.json").unlink()
        self.stores("2025-02-01", count=21)
        self.assertIn("tw-road 這次沒有更新", self.run_update(0))

    def test_no_sources(self):
        before = self.baseline()
        for file in self.raw.iterdir():
            file.unlink()
        self.assertEqual(self.run_update(1).count("這次沒有更新"), 2)
        self.assertEqual(before, self.snapshot())

    def test_version_refused(self):
        before = self.baseline()
        for date in ("2025-01-01", "2024-12-31"):
            self.stores(date, lon=121.0001)
            self.assertIn("版本沒有提高", self.run_update(1))
            self.assertEqual(before, self.snapshot())

    def test_rollback(self):
        before = self.baseline()
        self.stores("2025-02-01", count=21)
        replace = Path.replace

        def fail_manifest(path, target):
            if path.name == "tw-stores.json":
                raise OSError
            return replace(path, target)

        with patch.object(Path, "replace", fail_manifest):
            self.run_update(1)
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main(verbosity=2)
