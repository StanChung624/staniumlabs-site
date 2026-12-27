#!/usr/bin/env python3
"""Reads roadside places out of an OpenStreetMap extract (.osm.pbf). Standard library only, no network.
Usage: extract.py TAIWAN.osm.pbf OUT.json   (OUT has the layout that build.py reads as osm.json)"""
import json, os, re, struct, sys, zlib
from datetime import datetime, timezone
from multiprocessing import Pool

AMENITIES = ("fuel", "cafe", "fast_food", "restaurant")
# Each category value is a separate entry in the block string table.
HINT = re.compile("|".join(("convenience", *AMENITIES)).encode())

def varint(b, i):
    n = shift = 0
    while True:
        if i >= len(b) or shift >= 70: raise ValueError("invalid PBF varint")
        c = b[i]; i += 1
        n |= (c & 127) << shift
        if c < 128: return n, i
        shift += 7

def fields(b):
    i = 0
    while i < len(b):
        key, i = varint(b, i)
        if key & 7 == 0: value, i = varint(b, i)
        elif key & 7 == 2:
            size, i = varint(b, i)
            if size > len(b) - i: raise ValueError("truncated PBF field")
            value = b[i:i + size]; i += size
        else: raise ValueError("unexpected wire type")
        yield key >> 3, value

def packed(b):
    out, n, shift = [], 0, 0
    for c in b:
        n |= (c & 127) << shift
        if c < 128: out.append(n); n = shift = 0
        else: shift += 7
    return out

def deltas(b):
    out, at = [], 0
    for n in packed(b): at += (n >> 1) ^ -(n & 1); out.append(at)
    return out

def blobs(path):
    """Kind, offset and size of every blob."""
    with open(path, "rb") as f:
        while head := f.read(4):
            if len(head) != 4: raise ValueError("truncated PBF header")
            length = struct.unpack(">I", head)[0]
            if not 0 < length <= 65536: raise ValueError("invalid PBF header length")
            h = dict(fields(f.read(length)))
            if 1 not in h or not 0 < h.get(3, 0) <= 32 * 1024 * 1024:
                raise ValueError("invalid PBF blob header")
            if f.tell() + h[3] > os.fstat(f.fileno()).st_size:
                raise ValueError("truncated PBF blob")
            yield h[1].decode(), f.tell(), h[3]
            f.seek(h[3], 1)

def load(path, at, size):
    with open(path, "rb") as f:
        f.seek(at); b = dict(fields(f.read(size)))
    if 1 in b: return b[1]
    if 3 not in b: raise ValueError("unsupported PBF compression (expected raw or zlib)")
    return zlib.decompress(b[3])

def wanted(t):
    return t.get("shop") == "convenience" or t.get("amenity") in AMENITIES

def scan(job):
    """mode 'shops': matching objects and the node id range of the block. 'ways': node lists. 'nodes': coordinates."""
    path, at, size, mode, ids = job
    data = load(path, at, size)
    hit = mode != "shops" or HINT.search(data)
    strings, groups, scale, lat0, lon0 = [], [], 100, 0, 0
    for k, v in fields(data):
        if k == 1 and hit: strings = [s for _, s in fields(v)]
        elif k == 2: groups.append(v)
        elif k == 17: scale = v
        elif k == 19: lat0 = v
        elif k == 20: lon0 = v
    degrees = lambda n, zero: (zero + scale * n) / 1e9
    tags = lambda keys, values: {strings[a].decode(): strings[b].decode() for a, b in zip(keys, values)}
    out, first, has = [], None, set()
    for g in groups:
        for k, v in fields(g):
            if k == 1: raise ValueError("plain nodes are not supported")
            has.add(k)
            if k == 2:
                d = dict(fields(v))
                if first is None: n, _ = varint(d[1], 0); first = (n >> 1) ^ -(n & 1)
                if mode == "nodes":
                    index = [(i, n) for i, n in enumerate(deltas(d[1])) if n in ids]
                    if index:
                        la, lo = deltas(d[8]), deltas(d[9])
                        out += [(n, degrees(la[i], lat0), degrees(lo[i], lon0)) for i, n in index]
                elif mode == "shops" and hit and 10 in d:
                    found, i, pair = [], 0, []
                    for n in packed(d[10]):
                        if pair or n: pair.append(n)
                        if len(pair) % 2 and pair[-1] == 0 or not pair:
                            if pair:
                                t = tags(pair[:-1:2], pair[1:-1:2])
                                if wanted(t): found.append((i, t))
                            i += 1; pair = []
                    if found:
                        n, la, lo = deltas(d[1]), deltas(d[8]), deltas(d[9])
                        out += [dict(type="node", id=n[i], lat=degrees(la[i], lat0), lon=degrees(lo[i], lon0), tags=t) for i, t in found]
            elif k in (3, 4) and (hit or mode == "ways"):
                d = dict(fields(v))
                if mode == "ways":
                    if k == 3 and d[1] in ids: out.append((d[1], deltas(d[8])))
                elif mode == "shops" and 2 in d:
                    t = tags(packed(d[2]), packed(d[3]))
                    if wanted(t):
                        out.append(dict(type="way", id=d[1], refs=deltas(d[8]), tags=t) if k == 3 else
                                   dict(type="relation", id=d[1], ways=[m for m, kind in zip(deltas(d[9]), packed(d[10])) if kind == 1], tags=t))
    return at, size, first, 3 in has, out

def main(path, target):
    parts = list(blobs(path))
    if len(parts) < 2 or parts[0][0] != "OSMHeader" or any(k != "OSMData" for k, _, _ in parts[1:]):
        raise ValueError("expected OSMHeader followed by OSMData")
    header = {}
    for key, value in fields(load(path, *parts[0][1:])):
        if key == 4 and value not in (b"OsmSchema-V0.6", b"DenseNodes"):
            raise ValueError(f"unsupported required PBF feature {value!r}")
        header[key] = value
    if 32 not in header: raise ValueError("no date in the extract")
    stamp = datetime.fromtimestamp(header[32], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with Pool() as pool:
        run = lambda blocks, mode, ids: list(pool.imap_unordered(scan, [(path, a, s, mode, ids) for a, s in blocks], chunksize=8))
        first = run([(a, s) for kind, a, s in parts if kind == "OSMData"], "shops", None)
        found = [e for r in first for e in r[4]]
        members = {w for e in found for w in e.get("ways", ())}
        refs = dict(x for r in run([r[:2] for r in first if r[3]], "ways", members) for x in r[4]) if members else {}
        for e in found:
            if "ways" in e: e["refs"] = [n for w in e.pop("ways") for n in refs.get(w, ())]
        need = frozenset(n for e in found for n in e.get("refs", ()))
        # Node blocks are sorted by id, so only blocks that can hold a needed node are opened again.
        nodes = sorted((r[2], r[0], r[1]) for r in first if r[2] is not None)
        ends = [n[0] for n in nodes[1:]] + [float("inf")]
        ordered = sorted(need); import bisect
        blocks = [(a, s) for (low, a, s), end in zip(nodes, ends) if (i := bisect.bisect_left(ordered, low)) < len(ordered) and ordered[i] < end]
        places = {n: (la, lo) for r in run(blocks, "nodes", need) for n, la, lo in r[4]}
    for e in found:
        if "refs" in e:
            at = [places[n] for n in e.pop("refs") if n in places]
            if at: e["center"] = {"lat": (min(p[0] for p in at) + max(p[0] for p in at)) / 2, "lon": (min(p[1] for p in at) + max(p[1] for p in at)) / 2}
    found.sort(key=lambda e: (e["type"], e["id"]))
    json.dump({"osm3s": {"timestamp_osm_base": stamp}, "elements": found}, open(target, "w"), ensure_ascii=False)
    print("OpenStreetMap", stamp, {k: sum(e["type"] == k for e in found) for k in ("node", "way", "relation")}, "沒有座標", sum("lat" not in e and "center" not in e for e in found))

if __name__ == "__main__": main(*sys.argv[1:3])
