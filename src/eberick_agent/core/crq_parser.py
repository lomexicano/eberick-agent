"""
Exact geometric parser for AltoQi Eberick .crq files.
Computes TRUE beam/bar axes including trecho eccentricities (codes 644, 645, 646, 647)
so coordinates sent to Eberick's CAD command line always hit dead-center on the beam axis!
"""


def parse_crq_beams(crq_path):
    lines = open(crq_path, encoding="latin-1").read().splitlines()
    try:
        i = next(k for k, l in enumerate(lines) if l.strip() == "ENTITIES") + 1
    except StopIteration:
        return {"nodes": {}, "beams": []}

    nodes, trechos, vigas = {}, {}, []
    cur_type, cur = None, {}

    def flush():
        if not cur_type:
            return
        if cur_type in ("ElPilarFundacao", "ElementoPilar", "ElementoNo") and "3" in cur and "100" in cur:
            nodes[cur["3"][0]] = {
                "id": cur["3"][0],
                "type": cur_type,
                "name": cur.get("610", ["(no)"])[0],
                "x": float(cur["100"][0]),
                "y": float(cur["101"][0]),
            }
        elif cur_type == "ElementoTrecho" and "3" in cur:
            trechos[cur["3"][0]] = {
                "id": cur["3"][0],
                "n1": cur.get("521", [""])[0],
                "n2": cur.get("522", [""])[0],
                "dx1": float(cur.get("644", ["0"])[0]),
                "dy1": float(cur.get("645", ["0"])[0]),
                "dx2": float(cur.get("646", ["0"])[0]),
                "dy2": float(cur.get("647", ["0"])[0]),
                "bw": float(cur.get("624", ["0"])[0]),
                "h": float(cur.get("625", ["0"])[0]),
            }
        elif cur_type == "ElementoViga":
            vigas.append({"name": cur.get("660", [""])[0], "trecho_ids": cur.get("523", [])})

    known = ("ElPilarFundacao", "ElementoPilar", "ElementoNo", "ElementoTrecho", "ElementoViga", "ElementoBarra", "Linha", "SECTION", "ENDSEC")
    while i < len(lines):
        s = lines[i].strip()
        if s == "0" and i + 1 < len(lines) and lines[i + 1].strip() in known:
            flush()
            nxt = lines[i + 1].strip()
            cur_type, cur = (None if nxt in ("SECTION", "ENDSEC") else nxt), {}
            i += 2
            continue
        if cur_type and s.isdigit() and i + 1 < len(lines):
            cur.setdefault(s, []).append(lines[i + 1].strip())
            i += 2
            continue
        i += 1
    flush()

    beams = []
    for v in vigas:
        for tid in v["trecho_ids"]:
            t = trechos.get(tid)
            if not t or t["n1"] not in nodes or t["n2"] not in nodes:
                continue
            p1, p2 = nodes[t["n1"]], nodes[t["n2"]]
            x1, y1 = round(p1["x"] + t["dx1"], 3), round(p1["y"] + t["dy1"], 3)
            x2, y2 = round(p2["x"] + t["dx2"], 3), round(p2["y"] + t["dy2"], 3)
            beams.append({
                "beam": v["name"],
                "trecho_id": tid,
                "from_node": p1["name"],
                "to_node": p2["name"],
                "start": [x1, y1],
                "end": [x2, y2],
                "midpoint": [round((x1 + x2) / 2.0, 3), round((y1 + y2) / 2.0, 3)],
                "bw": t["bw"],
                "h": t["h"],
            })
    return {"nodes": list(nodes.values()), "beams": beams}

