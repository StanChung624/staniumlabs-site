#!/usr/bin/env python3
"""Builds the two place databases inside the App from public files. Never uses the network.
Usage: build.py RAW OUT [YYYY-MM-DD [BASELINE]]   (RAW holds service-areas.csv, cpc.json and osm.json from extract.py)
The files start with the country code. fixes-tw.json corrects single places by hand: {"kind","at":[lat,lon]} with "hide":true or "to":[lat,lon].
Brand numbers are permanent. See README.md."""
from pathlib import Path
import csv, hashlib, json, math, os, re, sqlite3, sys
from collections import Counter, defaultdict
from datetime import date

raw, out = sys.argv[1:3]
REGION = "tw"
BOX = (21.5, 26.5, 118, 122.5)   # the same as RoadPlaceRegion in the App
FIXES = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f"fixes-{REGION}.json")))
KINDS = {"rest": 0, "fuel": 1, "store": 2, "cafe": 3, "fast_food": 4}
WAYS = {"": 0, "N": 1, "S": 2, "NS": 3}

def meters(a, b):
    return math.hypot((a[0] - b[0]) * 110_900, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))

def log_name(name):
    return "".join(c if c.isprintable() else " " for c in name)

def hours(text):
    """Minutes after midnight, only for one plain daily range. Anything else counts as unknown."""
    text = re.sub(r"^\s*Mo-Su(?:,PH)? +", "", text)   # every day, written out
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

def road(cpc):
    confirmed = {(f["area"], f["way"]): f["fuel"] for f in FIXES if "fuel" in f}
    rows = []   # name, kind, lat, lon, way, hours, brand, address
    for s in cpc:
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

# Permanent app brand numbers. Fuel rules are in priority order, including
# specific chains sold under the broader Formosa label.
FUEL = [
    (5, "", "Q20410455", r"全國"),
    (6, "", "", r"福懋"),
    (7, "", "Q28413746", r"[台臺]亞"),
    (8, "", "Q259340", r"統一速邁樂|速邁樂|Smile|統一精工|7\s*[-－]?\s*Eleven"),
    (15, "山隆", "Q130214215", r"山隆|Shan[- ]?Long"),
    (15, "台糖", "", r"[台臺]糖|[台臺]灣糖業"),
    (15, "北基", "", r"北基"),
    (15, "千越", "", r"千越"),
    (15, "好市多", "Q715583", r"好市多|Costco"),
    (4, "", "Q1437742", r"[台臺]塑|Formosa"),
]
SHOPS = {
    9: ("store", "Q11326216", r"萊爾富|Hi[- ]?Life"),
    10: ("cafe", "Q37158", r"(?:統一)?星巴克(?:咖啡)?|Starbucks(?:\s*Coffee)?"),
    11: ("fast_food", "Q38076", r"麥當勞|McDonald(?:['’]?s)?"),
    12: ("fast_food", "Q1204169", r"摩斯(?:漢堡)?|MOS\s*Burger"),
    13: ("fast_food", "Q524757", r"肯德基|(?<![a-z])KFC(?![a-z])"),
    14: ("fast_food", "Q177054", r"漢堡王|Burger\s*King"),
}
FUEL_TEXT = re.compile("|".join(rule[-1] for rule in FUEL), re.I)
SHOP_TEXT = re.compile("|".join(rule[-1] for rule in SHOPS.values()), re.I)
CPC_TEXT = re.compile(r"中油|中國石油|(?<![a-z])CPC(?![a-z])", re.I)

def labels(t):
    return [t.get(k, "").strip() for k in ("brand", "name", "operator")]

FACILITY = re.compile(r"停車|車位|入口|出口|出入[口處]|得來速|洗手間|廁所|充電|充換電|換電站|加水站|提款機|垃圾桶|電梯|樓梯|車道|取餐口|免下車|parking|entrance|exit|drive[ -]?thr|toilet|restroom|charging", re.I)

def chain_label(value, pattern):
    branch = r"[㐀-鿿0-9]{1,16}(?:店|餐廳|門市)"
    return not FACILITY.search(value) and re.fullmatch(
        rf"(?:{pattern})(?:\s*(?:{branch}|\({branch}\)|（{branch}）))?", value, re.I)

def shop_brand(t):
    q = t.get("brand:wikidata", "").strip()
    amenity = t.get("amenity")
    if t.get("shop") == "convenience":
        if q in ("Q10891564", "Q1191685"): return 3
        if q == "Q259340": return 2
        if not q and chain_label(t.get("brand", "").strip(), r"全家(?:便利商店|超商)?|family\s*mart"): return 3
        kind = "store"
    elif amenity in ("fast_food", "restaurant"): kind = "fast_food"
    elif amenity == "cafe": kind = "cafe"
    else: return None
    if q:
        return next((b for b, (category, ident, _) in SHOPS.items()
                     if category == kind and q == ident), None)
    for value in labels(t):
        for brand, (category, _, pattern) in SHOPS.items():
            if kind != category: continue
            if amenity == "restaurant" and value == "摩斯": continue
            if chain_label(value, pattern): return brand
    return None

def fuel_brand(t):
    q = t.get("brand:wikidata", "").strip()
    text = " ".join(labels(t))
    if q in ("Q698024", "Q21527177") or CPC_TEXT.search(text + " " + t.get("name:zh", "")): return 1, ""
    for brand, chain, ident, pattern in FUEL:
        if q and q == ident: return brand, chain
        if (not q or q == "Q1437742") and re.search(pattern, text, re.I):
            return brand, chain
    return None, ""

def closed(t):
    if any(t.get(k, "").lower() not in ("", "no", "false", "0")
           for k in ("closed", "demolished", "disused", "abandoned", "razed")): return True
    if t.get("construction") == "yes" or t.get("status") in ("disused", "abandoned", "construction"): return True
    if t.get("opening_hours", "").lower() in ("closed", "off"): return True
    return any(CLOSED.search(v) or re.search(r"關閉|已拆除|(?<![a-z])(?:closed|demolished)(?![a-z])", v, re.I)
               for v in labels(t) + [t.get("branch", ""), t.get("name:zh", ""), t.get("status", "")])

def excluded_fuel(t):
    text = " ".join(labels(t) + [t.get("branch", "")])
    if t.get("access") in ("private", "no"): return "access"
    if (any(t.get(k) not in (None, "no") for k in ("military", "aeroway", "aircraft", "boat", "ship", "seamark:type"))
        or t.get("landuse") == "military" or t.get("depot") == "bus" or t.get("bus_depot") == "yes"
        or t.get("fuel") in ("boat", "ship", "marine", "aircraft", "aviation", "military")
        or t.get("bus") in ("yes", "designated") and t.get("motorcar") == "no"
        or re.search("漁船|船舶|航空|軍用|軍方|公車|客運|bus depot|military|aircraft|marine|ship fuel", text, re.I)
        or any(re.match("fuel:(aviation|avgas|jet|marine|boat|ship|aircraft|fishing_boat)", k, re.I) and v == "yes" for k,v in t.items())):
        return "special"
    if (t.get("fuel:lpg") == "yes" or t.get("fuel") == "lpg" or re.search("加氣站|LPG", text, re.I)) and not any(
            re.match("fuel:(octane|gasoline|petrol|.*diesel)", k, re.I) and v == "yes" for k,v in t.items()):
        return "LPG"
    return ""

BRANDS = re.compile(r"7\s*[-－]?\s*(?:eleven|11)|統一超商|全家(?:便利商店|超商)?|family\s*mart|便利商店", re.I)

def store_name(tags, brand, chain):
    fuel = brand in (4, 5, 6, 7, 8, 15)
    for key in ("branch", "name", "name:zh"):
        text = log_name(tags.get(key, "")).strip()
        if FACILITY.search(text): return ""
        # Strip catalogue numbers, but keep digits that belong to a branch.
        text = re.sub(r"^\d{6}\s+|[-－]\d{6}$", "", text)
        text = re.sub(r"[（(][^()（）]*主題商店[）)]", "", text)
        if fuel:
            if "門市" in text or "含自助" in text: continue
            text = FUEL_TEXT.sub("", text)
            text = re.sub(r"加油(?:加氣)?站$", "站", text)
            text = re.sub(r"加油(?:加氣)?站|石油|加油|自助|直營", "", text).strip()
        elif brand in SHOPS:
            if text == "板橋板好店板橋藝文店": continue  # two conflicting branch names
            text = re.sub(r"門市[（(]([南北東西]向)[）)]$", r"\1門市", text)
            text = SHOP_TEXT.sub("", text)
            text = re.sub(r"咖啡(?:館|店)?|Coffee", "", text, flags=re.I)
        text = re.sub(r"[][()（）【】－–—-]", "", BRANDS.sub("", text)).strip()
        text = re.sub(r"(門市|店)(?:\1)+$", r"\1", text)
        if brand > 3:
            text = re.sub(r"站+$", "站", text)
            if text in ("站", "餐廳", "分店", "分公司", "便利店", "便利商店", "統一", "漢堡"): continue
            if re.search(r"公告|通知|徵才|招聘|招募|敬請|暫停|即將|裝修|營業|施工|搬遷|搬家|遷址|開幕|聯絡|負責人|經理|主任|女士|地址|號之|[路街巷弄段][一二三四五六七八九十百]+號|街$|路$|巷$|弄$", text): continue
        # Han characters with a few letters or digits. Anything else is no branch name.
        if not re.fullmatch(r"[㐀-鿿0-9A-Za-z]+", text) or len(re.findall(r"[A-Za-z]", text)) > 6 or len(re.findall(r"\d", text)) > 4: continue
        if re.search(r"未知|不明|不詳|測試|電話|^店長|先生|小姐|[停歇]業|關閉", text): continue
        if not re.search(r"[㐀-鿿]", text) or text in ("門市", "店", "超商", "商店"): continue
        if re.search(r"公司|企業社|股份|\d{5}|\d號|[路街巷弄段]\d|[縣市].+[區鄉鎮].+[路街]", text): continue
        # Ambiguous source labels: an unrelated business, co-brand or street.
        if text in ("全球傳動", "滇味廚房", "X天和鮮物", "三峽大學路"): continue
        if fuel:
            if "站" in text[:-1]: continue
            text = chain + text.removesuffix("站").removesuffix("店") + "站"
        elif not text.endswith(("門市", "店", "站", "服務區", "休息區", "交流道")) and not (
                brand in SHOPS and text.endswith(("餐廳", "專櫃"))):
            text += "門市" if brand in (2, 10) else "店"
        if len(text) <= 24: return text
    return chain

def cell(at):
    return round(at[0] * 1000), round(at[1] * 1000)

def nearby(cells, at):
    x, y = cell(at)
    for i in range(x-1, x+2):
        for j in range(y-1, y+2):
            yield from cells.get((i, j), ())

def candidates(elements):
    for e in sorted(elements, key=lambda e: (e["type"] != "node", e["id"])):
        t = e["tags"]
        point = e.get("center", e)
        if t.get("amenity") == "fuel":
            yield t, point, True
            # A separately tagged shop on the same object already has a store ID.
            if t.get("shop") != "convenience": continue
        yield t, point, False

def places(cpc):
    stations, cells = defaultdict(list), defaultdict(list)
    for s in cpc:
        if s["類別"] != "漁船站":
            at = float(s["緯度"]), float(s["經度"])
            stations[cell(at)].append(at)
    rows, dropped = [], Counter()
    data = json.load(open(f"{raw}/osm.json"))
    for t, point, fuel in candidates(data["elements"]):
        if fuel:
            brand, chain = fuel_brand(t)
            if brand == 1:
                dropped["CPC"] += 1
                continue
            reason = excluded_fuel(t)
            if reason:
                dropped[reason] += 1
                continue
            kind = "fuel"
        else:
            brand, chain = shop_brand(t), ""
            kind = SHOPS[brand][0] if brand in SHOPS else "store"
        if not brand:
            dropped["unknown fuel" if fuel else "other shop"] += 1
            continue
        if closed(t):
            dropped["closed"] += 1
            continue
        if "lat" not in point or "lon" not in point:
            dropped["no coordinates"] += 1
            continue
        at = point["lat"], point["lon"]
        if fuel and any(meters(at, p) < 75 for p in nearby(stations, at)):
            dropped["near CPC"] += 1
            continue
        name = store_name(t, brand, chain)
        duplicate = next((i for i in nearby(cells, at)
                          if rows[i][0] == kind and (fuel or rows[i][5] == brand)
                          and meters(rows[i][1:3], at) < 25), None)
        if duplicate is not None:
            dropped[f"duplicate {kind}"] += 1
            prior = rows[duplicate]
            if prior[5] == brand and name and prior[-1] == chain:
                rows[duplicate] = (*prior[:-1], name)
            continue
        cells[cell(at)].append(len(rows))
        rows.append((kind, *at, "", t.get("opening_hours", ""), brand, name))
    print("OSM excluded", dict(dropped))
    shops = [r for r in rows if r[0] != "fuel"]
    fuel = [(*r[:-1], 0, r[-1]) for r in rows if r[0] == "fuel"]
    return shops, fuel, data["osm3s"]["timestamp_osm_base"][:10]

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

def place_ids(body, baseline):
    from check import last_id, matches
    db = sqlite3.connect(baseline.resolve().as_uri() + "?mode=ro", uri=True)
    old = db.execute("SELECT kind,brand,way,lat,lon,id FROM place ORDER BY id").fetchall()
    last = last_id(db)
    db.close()
    new = [(r[2], r[6], r[3], *r[:2]) for r in body]
    ids = {j: old[i][5] for _, i, j in matches(old, new)}
    for j in range(len(body)):
        if j not in ids:
            last += 1
            ids[j] = last
    return ids, last

def write(name, rows, source, licence, version):
    name, rows = f"{REGION}-{name}", fixed(list(rows))
    path = f"{out}/{name}.wmplaces"
    body = [(round(r[1], 6), round(r[2], 6), KINDS[r[0]], WAYS[r[3]], *hours(r[4]), *r[5:]) for r in rows]
    # Deterministic insertion order for new places.
    body.sort(key=lambda r: (r[6] > 3, r[:4], r[4] if r[4] is not None else -1, r[5:]))
    ids, last = place_ids(body, Path(sys.argv[4]) / f"{name}.wmplaces") if len(sys.argv) > 4 else (None, 0)
    if os.path.exists(path): os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE about(source TEXT, licence TEXT, version TEXT)")
    db.execute("INSERT INTO about VALUES(?,?,?)", (source, licence, version))
    road_file = name == f"{REGION}-road"
    extra = ", fuel INTEGER NOT NULL DEFAULT 0" if road_file else ""
    db.execute(f"CREATE TABLE place(id INTEGER PRIMARY KEY, kind INTEGER, lat REAL, lon REAL, way INTEGER, opens INTEGER, closes INTEGER, brand INTEGER{extra}, name TEXT NOT NULL DEFAULT '')")
    columns = "lat,lon,kind,way,opens,closes,brand" + (",fuel" if road_file else "") + ",name"
    inserts = body
    if ids is not None:
        if last > max(ids.values(), default=0):
            db.execute("CREATE TABLE id_history(last_id INTEGER NOT NULL)")
            db.execute("INSERT INTO id_history VALUES(?)", (last,))
        columns = "id," + columns
        inserts = [(ids[i], *r) for i, r in enumerate(body)]
    params = ",".join("?" for _ in columns.split(","))
    db.executemany(f"INSERT INTO place({columns}) VALUES({params})", inserts)
    db.execute("CREATE INDEX place_lat ON place(lat, lon)")
    db.commit(); db.execute("VACUUM"); db.close()
    data = open(path, "rb").read()
    json.dump({"schema": 1, "region": REGION, "version": version, "count": len(body), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}, open(f"{out}/{name}.json", "w"), indent=1)
    print(name, len(body), "筆", len(data) // 1024, "KB", "有營業時間", sum(r[4] is not None for r in body))

explicit_version = sys.argv[3] if len(sys.argv) > 3 else ""
version = date.fromisoformat(explicit_version).isoformat() if explicit_version else date.today().isoformat()
if os.path.isfile(os.path.join(raw, "osm.json")):
    have_road = all(os.path.isfile(os.path.join(raw, f)) for f in ("service-areas.csv", "cpc.json"))
    cpc = json.load(open(f"{raw}/cpc.json", encoding="utf-8-sig")) if have_road else []
    shops, stations, seen = places(cpc)
    if have_road:
        write("road", road(cpc) + stations, "交通部高速公路局、台灣中油 (data.gov.tw 8161, 6065)、© OpenStreetMap contributors", "政府資料開放授權條款 第1版、ODbL 1.0", version)
    write("stores", shops, "© OpenStreetMap contributors", "ODbL 1.0 https://opendatacommons.org/licenses/odbl/1-0/", version if explicit_version else seen)
