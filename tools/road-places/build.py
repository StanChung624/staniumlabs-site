#!/usr/bin/env python3
"""Builds the two place databases inside the App from public files. Never uses the network.
Usage: build.py RAW OUT [YYYY-MM-DD [BASELINE]]   (RAW holds service-areas.csv, cpc.json and osm.json from extract.py)
The files start with the country code. fixes-tw.json corrects single places by hand: {"kind","at":[lat,lon]} with "hide":true or "to":[lat,lon].
The brand is a number (1 CPC, 2 7-ELEVEN, 3 FamilyMart), kept for later artwork."""
from pathlib import Path
import csv, hashlib, json, math, os, re, sqlite3, sys
from collections import defaultdict
from datetime import date

raw, out = sys.argv[1:3]
REGION = "tw"
BOX = (21.5, 26.5, 118, 122.5)   # the same as RoadPlaceRegion in the App
FIXES = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"fixes-{REGION}.json")))
KINDS = {"rest": 0, "fuel": 1, "store": 2}
WAYS = {"": 0, "N": 1, "S": 2, "NS": 3}

def meters(a, b):
    return math.hypot((a[0] - b[0]) * 110_900, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))

def log_name(name):
    return "".join(c if c.isprintable() else " " for c in name)

def hours(text):
    """Minutes after midnight, only for one plain daily range. Anything else counts as unknown."""
    if text.strip() == "24/7": return 0, 1440
    m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", text.replace(" ", ""))
    if not m or int(m[2]) >= 60 or int(m[4]) >= 60: return None, None
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    return (a, b) if a < 1440 and b <= 1440 and a != b else (None, None)

def adjacent(a, b):
    # Compare the road and section without the village prefix.
    pattern = r"([^里村鄰區鄉鎮市縣0-9]+路(?:[一二三四五六七八九十]+段)?)([0-9]+)號$"
    x, y = re.search(pattern, a), re.search(pattern, b)
    return x and y and x[1] == y[1] and abs(int(x[2]) - int(y[2])) in (1, 2)

def direction(name):
    for way, keys in (("N", ("北上", "北站")), ("S", ("南下", "南站"))):
        if any(k in name for k in keys): return way
    return ""

CLOSED = re.compile("停業|暫停營業|籌備|歇業|整修")

def road():
    confirmed = {(f["area"], f["way"]): f["fuel"] for f in FIXES if "fuel" in f}
    rows = []   # name, kind, lat, lon, way, hours, brand, address
    for s in json.load(open(f"{raw}/cpc.json", encoding="utf-8-sig")):
        if s["類別"] == "漁船站" or str(s["營業中"]) != "1": continue
        # Some stations stay listed as open while the name says they are not.
        if CLOSED.search(s["站名"]): print("暫不列入", log_name(s["站名"])); continue
        if not s["站名"].strip(): raise ValueError("加油站沒有站名")
        at = float(s["緯度"]), float(s["經度"])
        if not (BOX[0] < at[0] < BOX[1] and BOX[2] < at[1] < BOX[3]): print("座標超出範圍", log_name(s["站名"]), at); continue
        way = direction(s["站名"]) if str(s["國道高速公路"]) == "1" else ""
        rows.append((s["站名"], "fuel", *at, way, s["營業時間"].strip(), 1, s["地址"]))
    for a in csv.DictReader(open(f"{raw}/service-areas.csv", encoding="utf-8-sig")):
        if not a["國道"].startswith("國"): continue
        if not a["服務區名稱"].strip(): raise ValueError("服務區沒有名稱")
        rows.append((a["服務區名稱"] + "服務區", "rest", float(a["緯度"]), float(a["經度"]), {"北上": "N", "南下": "S"}.get(a["方位"].strip(), "NS"), "", 0, a["地址"]))
    for name in sorted({r[0] for r in rows if r[1] == "rest"}):
        pair = [r for r in rows if r[0] == name and r[1] == "rest" and r[4] in ("N", "S")]
        if len(pair) == 2 and meters(pair[0][2:4], pair[1][2:4]) < 40:
            # Both sides were published at one point. The fuel station of each side is published separately.
            for r in pair:
                fuel = [f for f in rows if f[1] == "fuel" and f[0].startswith(name) and f[4] == r[4]]
                assert len(fuel) == 1, log_name(name)
                rows[rows.index(r)] = r[:2] + fuel[0][2:4] + r[4:]
            print("服務區", log_name(name), "兩側座標相同，改用同側加油站的座標")
    result = []
    for r in rows:
        name, kind, _, _, way = r[:5]
        source = None
        if kind == "rest":
            for f in rows:
                if f[1] != "fuel" or direction(f[0]) not in ("", way): continue
                if f[0].startswith(name) or (meters(r[2:4], f[2:4]) <= 150 and adjacent(r[7], f[7])):
                    source = f[0]
                    break
            source = source or confirmed.get((name, way))
            print("服務區", log_name(name), way, log_name(source or "未確認"))
        result.append((*r[1:7], int(bool(source)), name))
    print("有加油站", sum(r[6] for r in result), "/", sum(r[0] == "rest" for r in result))
    return result

BRANDS = re.compile(r"7\s*[-－]?\s*(?:eleven|11)|統一超商|全家(?:便利商店|超商)?|family\s*mart|便利商店", re.I)

def store_name(tags, brand):
    for key in ("branch", "name", "name:zh"):
        text = log_name(tags.get(key, "")).strip()
        # Strip catalogue numbers, but keep digits that belong to a branch.
        text = re.sub(r"^\d{6}\s+|[-－]\d{6}$", "", text)
        text = re.sub(r"[（(][^()（）]*主題商店[）)]", "", text)
        text = re.sub(r"[][()（）【】－–—-]", "", BRANDS.sub("", text)).strip()
        text = re.sub(r"(門市|店)(?:\1)+$", r"\1", text)
        # Han characters with a few letters or digits. Anything else is no branch name.
        if not re.fullmatch(r"[㐀-鿿0-9A-Za-z]+", text) or len(re.findall(r"[A-Za-z]", text)) > 6 or len(re.findall(r"\d", text)) > 4: continue
        if re.search(r"未知|不明|不詳|測試|電話|^店長|先生|小姐|[停歇]業|關閉", text): continue
        if not re.search(r"[㐀-鿿]", text) or text in ("門市", "店", "超商", "商店"): continue
        if re.search(r"公司|企業社|股份|\d{5}|\d號|[路街巷弄段]\d|[縣市].+[區鄉鎮].+[路街]", text): continue
        # Ambiguous source labels: an unrelated business, co-brand or street.
        if text in ("全球傳動", "滇味廚房", "X天和鮮物", "三峽大學路"): continue
        if not text.endswith(("門市", "店", "站", "服務區", "休息區", "交流道")):
            text += "門市" if brand == 2 else "店"
        if len(text) <= 24: return text
    return ""

def stores():
    rows, cells = [], defaultdict(list)
    data = json.load(open(f"{raw}/osm.json"))
    for e in sorted(data["elements"], key=lambda e: (e["type"] != "node", e["id"])):
        t, at = e["tags"], e.get("center", e)
        brand = {"Q259340": 2, "Q10891564": 3}.get(t.get("brand:wikidata")) or (3 if "全家" in t.get("brand", "") or "familymart" in t.get("brand", "").lower() else None)
        if not brand or "lat" not in at: continue
        key = round(at["lat"] * 1000), round(at["lon"] * 1000)
        near = [r for i in (-1, 0, 1) for j in (-1, 0, 1) for r in cells[key[0] + i, key[1] + j]]
        # One shop drawn twice: a point and a building outline.
        name = store_name(t, brand)
        duplicate = next((i for i in near if rows[i][5] == brand and meters(rows[i][1:3], (at["lat"], at["lon"])) < 25), None)
        if duplicate is not None:
            if not rows[duplicate][-1] and name:
                rows[duplicate] = (*rows[duplicate][:-1], name)
            continue
        cells[key].append(len(rows))
        rows.append(("store", at["lat"], at["lon"], "", t.get("opening_hours", ""), brand, name))
    return rows, data["osm3s"]["timestamp_osm_base"][:10]

def fixed(rows):
    for fix in FIXES:
        if "fuel" in fix: continue
        near = [i for i, r in enumerate(rows) if r[0] == fix["kind"] and meters(r[1:3], fix["at"]) < 40]
        if fix["kind"] not in {r[0] for r in rows}: continue
        if not near: print("修正檔裡的地點已經不在來源資料", fix); continue
        for i in reversed(near):
            if fix.get("hide"): del rows[i]
            else: rows[i] = (rows[i][0], *fix["to"], *rows[i][3:])
    return rows

def preserve_locations(body, baseline):
    """Metadata-only rebuild: retain the published order and coordinates or fail."""
    cells = defaultdict(list)
    for i, row in enumerate(body):
        cells[round(row[0]*1000), round(row[1]*1000)].append(i)
    db = sqlite3.connect(baseline.resolve().as_uri() + "?mode=ro", uri=True)
    old = db.execute("SELECT id,lat,lon,kind,way,brand FROM place ORDER BY id").fetchall()
    db.close()
    result, used = [], set()
    for ident, lat, lon, kind, way, brand in old:
        matches = [i for x in (-1, 0, 1) for y in (-1, 0, 1)
                   for i in cells[round(lat*1000)+x, round(lon*1000)+y]
                   if body[i][2:4] == (kind, way) and body[i][6] == brand
                   and meters((lat, lon), body[i][:2]) < 10]
        if ident != len(result)+1 or len(matches) != 1 or matches[0] in used:
            raise ValueError(f"Cannot uniquely match {baseline.name} row {ident}")
        used.add(matches[0])
        result.append((lat, lon, *body[matches[0]][2:]))
    if len(result) != len(body): raise ValueError(f"Changed count for {baseline.name}")
    return result

def write(name, rows, source, licence, version):
    name, rows = f"{REGION}-{name}", fixed(list(rows))
    path = f"{out}/{name}.wmplaces"
    body = sorted((round(r[1], 6), round(r[2], 6), KINDS[r[0]], WAYS[r[3]], *hours(r[4]), *r[5:]) for r in rows)
    if len(sys.argv) > 4 and name == f"{REGION}-stores":
        body = preserve_locations(body, Path(sys.argv[4]) / f"{name}.wmplaces")
    if os.path.exists(path): os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE about(source TEXT, licence TEXT, version TEXT)")
    db.execute("INSERT INTO about VALUES(?,?,?)", (source, licence, version))
    road_file = name == f"{REGION}-road"
    extra = ", fuel INTEGER NOT NULL DEFAULT 0" if road_file else ""
    db.execute(f"CREATE TABLE place(id INTEGER PRIMARY KEY, kind INTEGER, lat REAL, lon REAL, way INTEGER, opens INTEGER, closes INTEGER, brand INTEGER{extra}, name TEXT NOT NULL DEFAULT '')")
    columns = "lat,lon,kind,way,opens,closes,brand" + (",fuel" if road_file else "") + ",name"
    params = ",".join("?" for _ in columns.split(","))
    db.executemany(f"INSERT INTO place({columns}) VALUES({params})", body)
    db.execute("CREATE INDEX place_lat ON place(lat, lon)")
    db.commit(); db.execute("VACUUM"); db.close()
    data = open(path, "rb").read()
    json.dump({"schema": 1, "region": REGION, "version": version, "count": len(body), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}, open(f"{out}/{name}.json", "w"), indent=1)
    print(name, len(body), "筆", len(data) // 1024, "KB", "有營業時間", sum(r[4] is not None for r in body))

version = date.fromisoformat(sys.argv[3]).isoformat() if len(sys.argv) > 3 else date.today().isoformat()
if all(os.path.isfile(os.path.join(raw, f)) for f in ("service-areas.csv", "cpc.json")):
    write("road", road(), "交通部高速公路局、台灣中油 (data.gov.tw 8161, 6065)、© OpenStreetMap contributors", "政府資料開放授權條款 第1版、ODbL 1.0", version)
if os.path.isfile(os.path.join(raw, "osm.json")):
    shops, seen = stores()
    write("stores", shops, "© OpenStreetMap contributors", "ODbL 1.0 https://opendatacommons.org/licenses/odbl/1-0/", version if len(sys.argv) > 3 else seen)
