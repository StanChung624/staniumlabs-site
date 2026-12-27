#!/usr/bin/env python3
"""Compares new place files with the published ones and decides whether they may be proposed. Never uses the network.
Usage: check.py OLD NEW [REPORT.md]   Exit 0: fine, 1: refused, 3: nothing changed."""
import hashlib, json, math, sqlite3, sys
from datetime import date
from pathlib import Path
from collections import Counter, defaultdict

LIMIT = 0.05            # maximum additions or removals per established kind and brand
SAME, MOVED = 40, 500   # meters
BOX = {"tw": (21.5, 26.5, 118, 122.5)}
NAMES = {(0, 0): "服務區", (1, 1): "中油", (2, 2): "7-ELEVEN", (2, 3): "全家",
         (1, 4): "台塑", (1, 5): "全國加油站", (1, 6): "福懋", (1, 7): "台亞",
         (1, 8): "速邁樂", (1, 15): "其他連鎖加油站", (2, 9): "萊爾富",
         (3, 10): "星巴克", (4, 11): "麥當勞", (4, 12): "摩斯漢堡",
         (4, 13): "肯德基", (4, 14): "漢堡王"}

def meters(a, b): return math.hypot((a[0] - b[0]) * 110_900, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))

def last_id(db):
    # A deletion-only release may have removed the largest assigned ID.
    maximum = db.execute("SELECT coalesce(max(id),0) FROM place").fetchone()[0]
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='id_history'").fetchone():
        maximum = max(maximum, db.execute("SELECT last_id FROM id_history").fetchone()[0])
    return maximum

def load(folder, name, faults, *, candidate=False):
    path = Path(folder) / f"{name}.wmplaces"
    info = json.loads(path.with_suffix(".json").read_text())
    if date.fromisoformat(info["version"]).isoformat() != info["version"]:
        faults.append(f"{name} 版本日期格式錯誤")
    body = path.read_bytes()
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
    columns = {c[1]: c[2] for c in db.execute("PRAGMA table_info(place)")}
    fuel = "fuel" if "fuel" in columns else "0"
    label = "name" if "name" in columns else "NULL"
    rows = db.execute(f"SELECT kind,brand,way,lat,lon,opens,closes,{fuel},{label},id FROM place ORDER BY id").fetchall()
    maximum = last_id(db)
    db.close()
    if candidate:
        if columns.get("name") != "TEXT": faults.append(f"{name} 缺少名稱欄位")
        if any(not isinstance(r[8], str) or r[8] != r[8].strip() or (r[8] and not r[8].isprintable())
               or (r[1] not in (0, 1) and len(r[8]) > 24) for r in rows):
            faults.append(f"{name} 名稱格式錯誤")
    if len(body) != info["bytes"] or hashlib.sha256(body).hexdigest() != info["sha256"] or len(rows) != info["count"]: faults.append(f"{name} 與版本檔不符")
    if info.get("region") != name.split("-")[0]: faults.append(f"{name} 的國家代碼不符")
    return info, rows, maximum

def matches(old, new, radius=SAME):
    """Rows start with kind, brand, way, lat, lon. Exact pairs win before nearby pairs."""
    cells = defaultdict(list)
    for j, r in enumerate(new):
        cells[r[:2], int(r[3]*100), int(r[4]*100)].append(j)
    pairs = sorted((d, i, j) for i, r in enumerate(old) for a in (-1, 0, 1) for b in (-1, 0, 1)
                   for j in cells.get((r[:2], int(r[3]*100)+a, int(r[4]*100)+b), ())
                   if (d := meters(r[3:5], new[j][3:5])) <= radius)
    used_old, used_new = set(), set()
    for d, i, j in pairs:
        if i not in used_old and j not in used_new:
            used_old.add(i)
            used_new.add(j)
            yield d, i, j

def compare(old, new, faults):
    left, right, moved, edited = set(range(len(old))), set(range(len(new))), [], []
    for d, i, j in matches(old, new, MOVED):
        a, b = old[i], new[j]
        if d > SAME:
            # A possible move is useful for review, but it is a new identity.
            moved.append((d, a, b))
        else:
            left.remove(i)
            right.remove(j)
            if a[9] != b[9]: faults.append(f"地點編號改變 {a[9]} → {b[9]}")
            if d >= 2 or a[2] != b[2] or a[5:9] != b[5:9]: edited.append(b)
    return [new[j] for j in sorted(right)], [old[i] for i in sorted(left)], moved, edited

def valid_row(row):
    kind, brand, way, lat, lon, start, end, _, _, ident = row
    return (all(type(v) is int for v in (kind, brand, way, ident))
            and kind in range(5) and way in range(4) and ident > 0
            and (start is None and end is None or
                 type(start) is int and type(end) is int and
                 0 <= start < 1440 and 0 <= end <= 1440 and start != end))

def check(old_dir, new_dir, report=None):
    faults, lines, changed, missing, details = [], [], [], [], []
    for name in ("tw-road", "tw-stores"):
        if not any((Path(new_dir) / (name + ext)).exists() for ext in (".json", ".wmplaces")):
            missing.append(f"**{name} 這次沒有更新，因為無法讀取來源資料。**")
            continue
        (old_info, old, maximum), (info, new, new_maximum) = load(old_dir, name, faults), load(new_dir, name, faults, candidate=True)
        if info["version"] > date.today().isoformat():
            faults.append(f"{name} 版本日期晚於今天")
        if any(not valid_row(r) for r in new) or len({r[9] for r in new}) != len(new):
            faults.append(f"{name} 種類、方向、營業時間或編號錯誤")
            continue
        added, removed, moved, edited = compare(old, new, faults)
        if new_maximum < maximum: faults.append(f"{name} 遺失已分配的最大編號")
        if any(r[9] <= maximum for r in added):
            faults.append(f"{name} 新地點重用舊編號")
        if added or removed or moved or edited:
            changed.append(name)
            if info["version"] <= old_info["version"]:
                faults.append(f"{name} 地點有變動，但版本沒有提高")
        version = info["version"] if name in changed else "地點未變，保留原版"
        lines += [f"## {name} {old_info['version']} → {version}", "", "| 種類 | 原本 | 現在 | 新增 | 移除 | 疑似搬動（已計入增減） | 其他修改 |", "| --- | --- | --- | --- | --- | --- | --- |"]
        names = []
        was, now = Counter(r[:2] for r in old), Counter(r[:2] for r in new)
        for key in sorted(set(was) | set(now)):
            count = lambda rows: sum(r[:2] == key for r in rows)
            lines.append(f"| {NAMES.get(key, key)} | {was[key]} | {now[key]} | {count(added)} | {count(removed)} | {sum(m[1][:2] == key for m in moved)} | {count(edited)} |")
            if key not in NAMES or (key[0] in (0, 1)) != (name == "tw-road"): faults.append(f"不認得的種類 {key}")
            # A source that suddenly loses its names must not wipe them from the App.
            named = [sum(r[:2] == key and bool(r[8]) for r in rows) for rows in (old, new)]
            names.append(f"{NAMES.get(key, key)} {named[0]} → {named[1]}")
            if named[1] < named[0] * (1 - LIMIT): faults.append(f"{NAMES.get(key, key)} 的店名從 {named[0]} 個減為 {named[1]} 個，超過 {LIMIT:.0%}")
            if not was[key] and key in NAMES:
                sample = [r for r in new if r[:2] == key]
                details += [f"### 新增種類 {NAMES[key]}（{key[0]}, {key[1]}）共 {now[key]} 筆，有名稱 {named[1]} 筆", ""]
                for r in sample[:10]:
                    label = r[8] if isinstance(r[8], str) and r[8].isprintable() and "`" not in r[8] else ""
                    details.append(f"- {r[3]:.6f}, {r[4]:.6f} `{label or '無名稱'}`")
                details.append("")
            for action, rows in (("新增", added), ("移除", removed)):
                if was[key] and count(rows) > LIMIT * was[key]:
                    faults.append(f"{NAMES.get(key, key)} 從 {was[key]} 變成 {now[key]}，{action} {count(rows)} 筆，超過 {LIMIT:.0%}")
        lines += ["", "有店名：" + "、".join(names), ""]
        for title, rows in (("新增", added), ("移除", removed)):
            if rows: details += [f"<details><summary>{name} {title} {len(rows)}</summary>", ""] + [f"- {NAMES.get(r[:2])} [{r[3]:.5f}, {r[4]:.5f}](https://www.openstreetmap.org/?mlat={r[3]}&mlon={r[4]}#map=18/{r[3]}/{r[4]})" for r in rows[:40]] + ["", "</details>", ""]
        if moved: details += [f"<details><summary>{name} 搬動 {len(moved)}</summary>", ""] + [f"- {NAMES.get(a[:2])} {d:.0f} 公尺，現在在 [{b[3]:.5f}, {b[4]:.5f}](https://www.openstreetmap.org/?mlat={b[3]}&mlon={b[4]}#map=18/{b[3]}/{b[4]})" for d, a, b in moved[:40]] + ["", "</details>", ""]
        s, n, w, e = BOX["tw"]
        out = [r for r in new if not (s < r[3] < n and w < r[4] < e)]
        if out: faults.append(f"{len(out)} 個座標不在台灣")
        areas, before = [r for r in new if r[0] == 0], [r for r in old if r[0] == 0]
        if name == "tw-road":
            previous, current = (sum(r[7] == 1 for r in group) for group in (before, areas))
            lines.append(f"有加油站的服務區 {previous} → {current}")
            if current < previous: faults.append("有加油站的服務區減少，請逐一確認")
            if any(r[7] not in (0, 1) or (r[7] and r[0] != 0) for r in new): faults.append("服務區加油欄位錯誤")
        lines.append("")
        # Losing one side of a rest area would send people to the wrong side of the freeway.
        if Counter(r[2] for r in areas) != Counter(r[2] for r in before): faults.append("服務區的方向數量改變，請逐一確認")
        if any(a[2] == 1 and b[2] == 2 and meters(a[3:5], b[3:5]) < SAME for a in areas for b in areas): faults.append("有服務區兩側的座標相同")
    if len(missing) == 2:
        faults.append("沒有可檢查的資料")
    head = ["# 店家資料更新", ""] + missing + ([f"**沒有通過：** {f}" for f in faults] or ["自動檢查全部通過。" if changed else "資料沒有變動。"]) + [""]
    if details: details[:0] = ["", "各項最多列出前 40 筆。", ""]
    text = "\n".join(head + lines + details)
    if report: Path(report).write_text(text)
    print("\n".join(l for l in head + lines if l and not l.startswith(("- ", "<"))))
    return (1 if faults else 0 if changed else 3), changed

def main(*args):
    try:
        return check(*args)[0]
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        print("無法讀取地點或版本檔。")
        return 1

if __name__ == "__main__": sys.exit(main(*sys.argv[1:4]))
