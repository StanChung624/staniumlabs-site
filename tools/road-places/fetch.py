#!/usr/bin/env python3
"""Download independent road and map sources. Usage: fetch.py OUT"""
import csv
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CSV = "https://www.freeway.gov.tw/Download_File_Direct.ashx?id=85&FileConditionsID=1"
CPC = "https://vipmbr.cpc.com.tw/openData/getStationInfo"
MAP = "https://download.geofabrik.de/asia/taiwan-latest.osm.pbf"
ROAD = ("service-areas.csv", "cpc.json")
PBF = "taiwan.osm.pbf"
MB = 1024 * 1024


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Close first so urllib's subsequent HTTPResponse.read() cannot drain the body.
        fp.close()
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc.lower() != req.host.lower():
            raise ValueError("不允許轉址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.name == ROAD[0]:
            keys = set("國道 服務區名稱 方位 地址 緯度 經度".split())
            rows = list(csv.DictReader(stream))
            if len(rows) >= 15 and all(keys <= r.keys() and None not in r.values() for r in rows):
                return
        else:
            keys = set("類別 營業中 緯度 經度 站名 國道高速公路 營業時間 地址".split())
            rows = json.load(stream)
            if isinstance(rows, list) and len(rows) >= 1000 and all(
                    isinstance(r, dict) and keys <= r.keys() for r in rows):
                return
    raise ValueError("筆數或欄位不符")


class Mismatch(ValueError):
    pass


def verify(path, checksum):
    expected = checksum.read_bytes().split()
    if not expected or not re.fullmatch(rb"[0-9a-fA-F]{32}", expected[0]):
        raise ValueError("MD5 格式錯誤")
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(MB), b""):
            digest.update(chunk)
    if digest.hexdigest().encode() != expected[0].lower():
        raise Mismatch("MD5 不符")
    with path.open("rb") as stream:
        if stream.read(15)[4:] != b"\x0a\x09OSMHeader":
            raise ValueError("地圖格式錯誤")


def download(opener, url, path, limit):
    req = Request(url, headers={"User-Agent": "staniumlabs-road-places/1.0 (monthly)"})
    deadline = time.monotonic() + (900 if url == MAP else 120)
    with opener.open(req, timeout=45) as response, path.open("wb") as out:
        size = int(response.headers.get("Content-Length", -1))
        if size > limit:
            raise ValueError("檔案過大")
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError
            chunk = response.read1(min(MB, limit - out.tell() + 1))
            if time.monotonic() > deadline:
                raise TimeoutError
            if not chunk:
                break
            if out.tell() + len(chunk) > limit:
                raise ValueError("檔案過大")
            out.write(chunk)
        if size >= 0 and out.tell() != size:
            raise ValueError("檔案不完整")


def fetch(out, opener=None, sleep=time.sleep):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    opener = opener or build_opener(SafeRedirect())
    done = set()
    with TemporaryDirectory(dir=out) as tmp:
        for name, url, limit in [(ROAD[0], CSV, 2*MB), (ROAD[1], CPC, 16*MB), (PBF, MAP, 600*MB)]:
            path = Path(tmp) / name
            target = out / name
            mismatch = False
            for attempt in range(3):
                if attempt:
                    sleep(2 ** attempt)
                try:
                    if name == PBF:
                        checksum = Path(tmp) / (name + ".md5")
                        download(opener, MAP + ".md5", checksum, 1024)
                        download(opener, url, path, limit)
                        verify(path, checksum)
                    else:
                        download(opener, url, path, limit)
                        validate(path)
                    path.replace(target)
                    done.add(name)
                    break
                except Mismatch:
                    if mismatch:
                        break
                    mismatch = True
                except Exception:
                    continue
            print(name, "完成" if name in done else "無法讀取來源")
    return 0 if set(ROAD) <= done or PBF in done else 1


if __name__ == "__main__":
    sys.exit(fetch(sys.argv[1]))
