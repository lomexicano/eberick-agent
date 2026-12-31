# -*- coding: utf-8 -*-
"""
eberick_agent.core.crq_parser - Parser geométrico completo para arquivos `.crq` do AltoQi Eberick.

Funciona 100% OFFLINE (e para pavimentos/subníveis ainda NÃO processados no Eberick):
  - `parse_crq_beams(crq_path)`: extrai eixos geométricos reais das vigas (já somando
    excentricidades de trecho 644..647) para lançamento de escadas por coordenadas.
  - `parse_crq_elements(crq_path, floor_name, sublevel)`: extrai TODOS os elementos lançados
    no croqui (`pilar`, `pilar_fundacao`, `viga`, `laje`, `barra`) com seções, coordenadas,
    comprimentos de vãos, cargas de parede/laje e metadados estruturais.
"""
import math
import os
from typing import Any, Dict, List, Optional


_PILAR_SHAPE_MAP = {
    0: "retangular",
    1: "circular",
    2: "L",
    3: "T",
    4: "U",
    5: "poligonal",
}

_LAJE_TYPE_MAP = {
    0: "macica",
    1: "nervurada/trelicada",
    2: "pre-moldada",
    3: "macica",
    4: "trelicada_2D",
    5: "alveolar",
    6: "lisa",
}

_FUND_TYPE_MAP = {
    0: "bloco",
    1: "sapata",
    2: "sapata_associada",
    3: "tubulao",
}

_PILAR_VERTICALITY_MAP = {
    0: "Automático",
    1: "Inclinado",
    2: "Vertical",
}


def _f(vals: Optional[List[str]], default: float = 0.0) -> float:
    if not vals:
        return default
    try:
        return float(vals[0].replace(",", "."))
    except Exception:
        return default


def _i(vals: Optional[List[str]], default: int = 0) -> int:
    return int(round(_f(vals, float(default))))


def _read_crq_raw_entities(crq_path: str) -> Dict[str, Any]:
    """Lê a seção ENTITIES de um .crq preservando sub-entidades (ex.: ElementoParede dentro de ElementoTrecho)."""
    lines = open(crq_path, encoding="latin-1").read().splitlines()
    try:
        i = next(k for k, l in enumerate(lines) if l.strip() == "ENTITIES") + 1
    except StopIteration:
        return {"nodes": {}, "pillars": [], "trechos": {}, "vigas": [], "lajes": [], "barras": []}

    top_entities = {
        "ElPilarFundacao",
        "ElementoPilar",
        "ElementoNo",
        "ElementoTrecho",
        "ElementoViga",
        "ElementoBarra",
        "ElementoLajeContornoComPilar",
        "ElementoLaje",
        "Linha",
        "Texto",
        "Arco",
        "Circulo",
        "Poligonal",
        "SECTION",
        "ENDSEC",
    }
    sub_entities = {"ElementoParede", "AberturaParede", "CargaLinear", "CargaConcentrada"}

    nodes: Dict[str, Dict[str, Any]] = {}
    pillars: List[Dict[str, Any]] = []
    trechos: Dict[str, Dict[str, Any]] = {}
    vigas: List[Dict[str, Any]] = []
    lajes: List[Dict[str, Any]] = []
    barras: List[Dict[str, Any]] = []

    cur_type: Optional[str] = None
    cur: Dict[str, List[str]] = {}
    cur_sub_type: Optional[str] = None
    cur_sub: Dict[str, List[str]] = {}
    cur_subs: List[Dict[str, Any]] = []

    def flush_sub():
        nonlocal cur_sub_type, cur_sub
        if cur_sub_type:
            cur_subs.append({"sub_type": cur_sub_type, "tags": cur_sub})
        cur_sub_type, cur_sub = None, {}

    def flush():
        nonlocal cur_type, cur, cur_subs
        flush_sub()
        if not cur_type:
            return
        if cur_type in ("ElPilarFundacao", "ElementoPilar", "ElementoNo") and "3" in cur and "100" in cur:
            eid = cur["3"][0]
            name = cur.get("610", ["(no)"])[0]
            x, y = round(_f(cur.get("100")), 3), round(_f(cur.get("101")), 3)
            nodes[eid] = {"id": eid, "type": cur_type, "name": name, "x": x, "y": y}
            if cur_type in ("ElPilarFundacao", "ElementoPilar"):
                shape_code = _i(cur.get("626"), 0)
                b_cm = round(_f(cur.get("620")), 2) or round(_f(cur.get("622")), 2)
                h_cm = round(_f(cur.get("625")), 2)
                if shape_code == 1 and h_cm == 0.0:
                    h_cm = b_cm
                # 612 = Ângulo de rotação da seção em radianos (607 = ângulo de abertura da seção L)
                ang_deg = round(math.degrees(_f(cur.get("612"))), 2)
                abertura_deg = round(math.degrees(_f(cur.get("607"))), 2) if "607" in cur else 90.0
                vert_code = _i(cur.get("527"), 0)
                is_fund = cur_type == "ElPilarFundacao"
                fund_code = _i(cur.get("630"), _i(cur.get("800"), 0)) if is_fund else None
                pillars.append({
                    "id": eid,
                    "name": name,
                    "tipo": "pilar_fundacao" if is_fund else "pilar",
                    "fundacao_subtipo": _FUND_TYPE_MAP.get(fund_code, f"tipo_{fund_code}") if is_fund else None,
                    "secao_tipo": _PILAR_SHAPE_MAP.get(shape_code, f"codigo_{shape_code}"),
                    "b_cm": b_cm,
                    "h_cm": h_cm,
                    "angulo_graus": ang_deg,
                    "angulo_abertura_graus": abertura_deg,
                    "verticalidade": _PILAR_VERTICALITY_MAP.get(vert_code, f"codigo_{vert_code}"),
                    "verticalidade_codigo": vert_code,
                    "x": x,
                    "y": y,
                })
        elif cur_type == "ElementoTrecho" and "3" in cur:
            # Note: in Eberick CRQ, bw/h (624/625) may appear inside the ElementoTrecho OR right after nested ElementoParede!
            bw = _f(cur.get("624"))
            h = _f(cur.get("625"))
            dx1, dy1 = _f(cur.get("644")), _f(cur.get("645"))
            dx2, dy2 = _f(cur.get("646")), _f(cur.get("647"))
            paredes = []
            for sb in cur_subs:
                st = sb["tags"]
                if sb["sub_type"] == "ElementoParede":
                    if bw == 0.0 and "624" in st:
                        bw = _f(st.get("624"))
                    if h == 0.0 and "625" in st:
                        h = _f(st.get("625"))
                    if dx1 == 0.0 and "644" in st:
                        dx1 = _f(st.get("644"))
                    if dy1 == 0.0 and "645" in st:
                        dy1 = _f(st.get("645"))
                    if dx2 == 0.0 and "646" in st:
                        dx2 = _f(st.get("646"))
                    if dy2 == 0.0 and "647" in st:
                        dy2 = _f(st.get("647"))
                    h_par = round(_f(st.get("700")), 1)
                    e_par = round(_f(st.get("701")), 1)
                    # 702 = peso específico em kgf/cm³ -> carga linear kgf/m = h(cm) * e(cm) * 100(cm/m) * gamma(kgf/cm³)
                    gamma = _f(st.get("702"))
                    q_kgf_m = round(h_par * e_par * 100.0 * gamma, 1) if (h_par and e_par and gamma) else 0.0
                    if h_par > 0 or q_kgf_m > 0:
                        p_rec = {
                            "altura_cm": h_par,
                            "espessura_cm": e_par,
                            "carga_estimada_kgf_m": q_kgf_m,
                        }
                        if _i(st.get("4914"), 0) == 1 and st.get("5150"):
                            p_rec["grupo_carga_tipica"] = st["5150"][0]
                        paredes.append(p_rec)
            trechos[cur["3"][0]] = {
                "id": cur["3"][0],
                "n1": cur.get("521", [""])[0],
                "n2": cur.get("522", [""])[0],
                "dx1": dx1,
                "dy1": dy1,
                "dx2": dx2,
                "dy2": dy2,
                "bw": round(bw, 2),
                "h": round(h, 2),
                "paredes": paredes,
            }
        elif cur_type == "ElementoViga":
            vigas.append({
                "name": cur.get("660", [""])[0],
                "trecho_ids": cur.get("523", []),
            })
        elif cur_type in ("ElementoLajeContornoComPilar", "ElementoLaje"):
            ltype_code = _i(cur.get("673"), 0)
            # 674 = carga acidental em kgf/cm² -> * 10000 = kgf/m²; 675 = revestimento em kgf/cm² -> * 10000 = kgf/m²
            acid = round(_f(cur.get("674")) * 10000.0, 1)
            rev = round(_f(cur.get("675")) * 10000.0, 1)
            lajes.append({
                "id": cur.get("3", [""])[0],
                "name": cur.get("670", [""])[0],
                "tipo": "laje",
                "subtipo": _LAJE_TYPE_MAP.get(ltype_code, f"codigo_{ltype_code}"),
                "espessura_cm": round(_f(cur.get("672")), 2),
                "acidental_kgf_m2": acid,
                "revestimento_kgf_m2": rev,
                "grupo_carga_tipica": cur["5150"][0] if (_i(cur.get("4914"), 0) == 1 and cur.get("5150")) else None,
                "bordo_ids": list(cur.get("523", [])),
                "num_bordos": len(cur.get("523", [])),
            })
        elif cur_type == "ElementoBarra" and "3" in cur:
            barras.append({
                "id": cur["3"][0],
                "n1": cur.get("521", [""])[0],
                "n2": cur.get("522", [""])[0],
            })
        cur_type, cur, cur_subs = None, {}, []

    while i < len(lines):
        s = lines[i].strip()
        if s == "0" and i + 1 < len(lines):
            nxt = lines[i + 1].strip()
            if nxt in top_entities:
                flush()
                cur_type = None if nxt in ("SECTION", "ENDSEC") else nxt
                cur, cur_subs = {}, []
                i += 2
                continue
            elif nxt in sub_entities and cur_type is not None:
                flush_sub()
                cur_sub_type, cur_sub = nxt, {}
                i += 2
                continue
        if cur_type and s.isdigit() and i + 1 < len(lines):
            target = cur_sub if cur_sub_type else cur
            target.setdefault(s, []).append(lines[i + 1].strip())
            i += 2
            continue
        i += 1
    flush()

    return {
        "nodes": nodes,
        "pillars": pillars,
        "trechos": trechos,
        "vigas": vigas,
        "lajes": lajes,
        "barras": barras,
    }


def parse_crq_beams(crq_path: str) -> Dict[str, Any]:
    """Extrai nós e eixos geométricos reais das vigas (incluindo excentricidades 644..647)."""
    raw = _read_crq_raw_entities(crq_path)
    nodes, trechos, vigas = raw["nodes"], raw["trechos"], raw["vigas"]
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


def parse_crq_elements(
    crq_path: str,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Extrai TODOS os elementos estruturais lançados em um `.crq` (rodados ou não!):
    pilares, pilares de fundação, vigas (com vãos, seções e cargas de parede),
    lajes (espessura, tipologia e cargas) e barras de bordo livre.
    """
    abs_p = os.path.abspath(crq_path)
    raw = _read_crq_raw_entities(abs_p)
    nodes, trechos = raw["nodes"], raw["trechos"]
    elements: List[Dict[str, Any]] = []

    # 1. Pilares e Pilares de Fundação
    for p in raw["pillars"]:
        geo = {
            "secao_tipo": p["secao_tipo"],
            "b_cm": p["b_cm"],
            "h_cm": p["h_cm"],
            "angulo_graus": p["angulo_graus"],
            "verticalidade": p.get("verticalidade", "Automático"),
            "x_cm": p["x"],
            "y_cm": p["y"],
        }
        if p.get("fundacao_subtipo"):
            geo["fundacao_subtipo"] = p["fundacao_subtipo"]
        elements.append({
            "pavimento": floor_name,
            "subnivel": sublevel,
            "nome": p["name"],
            "tipo": p["tipo"],
            "geometria": geo,
            "cargas": {},
            "origem": "crq",
        })

    # 2. Vigas (agregando todos os trechos + cargas de alvenaria)
    for v in raw["vigas"]:
        v_trechos = []
        comp_total = 0.0
        bws, hs, max_par = set(), set(), 0.0
        for tid in v["trecho_ids"]:
            t = trechos.get(tid)
            if not t or t["n1"] not in nodes or t["n2"] not in nodes:
                continue
            p1, p2 = nodes[t["n1"]], nodes[t["n2"]]
            x1, y1 = round(p1["x"] + t["dx1"], 2), round(p1["y"] + t["dy1"], 2)
            x2, y2 = round(p2["x"] + t["dx2"], 2), round(p2["y"] + t["dy2"], 2)
            L = round(math.hypot(x2 - x1, y2 - y1), 2)
            comp_total += L
            if t["bw"]:
                bws.add(t["bw"])
            if t["h"]:
                hs.add(t["h"])
            for par in t.get("paredes") or []:
                max_par = max(max_par, par.get("carga_estimada_kgf_m", 0.0))
            v_trechos.append({
                "trecho_id": tid,
                "de": p1["name"],
                "para": p2["name"],
                "inicio_cm": [x1, y1],
                "fim_cm": [x2, y2],
                "comprimento_cm": L,
                "bw_cm": t["bw"],
                "h_cm": t["h"],
                "paredes": t.get("paredes") or [],
            })
        elements.append({
            "pavimento": floor_name,
            "subnivel": sublevel,
            "nome": v["name"],
            "tipo": "viga",
            "geometria": {
                "bw_cm": sorted(bws)[0] if len(bws) == 1 else sorted(bws),
                "h_cm": sorted(hs)[0] if len(hs) == 1 else sorted(hs),
                "num_trechos": len(v_trechos),
                "comprimento_total_cm": round(comp_total, 2),
                "trechos": v_trechos,
            },
            "cargas": {
                "carga_parede_max_kgf_m": round(max_par, 1) if max_par > 0 else 0.0,
            },
            "origem": "crq",
        })

    # 3. Lajes (computando centroide interior a partir dos bordos 523 -> trechos/barras!)
    barras_by_id = {b["id"]: b for b in raw["barras"]}
    for lj in raw["lajes"]:
        if not lj["name"]:
            continue
        pts_xy = []
        for bid in lj.get("bordo_ids") or []:
            seg = trechos.get(bid) or barras_by_id.get(bid)
            if seg:
                p1, p2 = nodes.get(seg["n1"]), nodes.get(seg["n2"])
                if p1:
                    pts_xy.append((p1["x"] + seg.get("dx1", 0.0), p1["y"] + seg.get("dy1", 0.0)))
                if p2:
                    pts_xy.append((p2["x"] + seg.get("dx2", 0.0), p2["y"] + seg.get("dy2", 0.0)))
        centroide = None
        bbox = None
        if pts_xy:
            xs = [p[0] for p in pts_xy]
            ys = [p[1] for p in pts_xy]
            centroide = [round(sum(xs) / len(xs), 2), round(sum(ys) / len(ys), 2)]
            bbox = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
        elements.append({
            "pavimento": floor_name,
            "subnivel": sublevel,
            "nome": lj["name"],
            "tipo": "laje",
            "geometria": {
                "subtipo": lj["subtipo"],
                "espessura_cm": lj["espessura_cm"],
                "num_bordos": lj["num_bordos"],
                "centroide_cm": centroide,
                "bbox_cm": bbox,
            },
            "cargas": {
                "revestimento_kgf_m2": lj["revestimento_kgf_m2"],
                "acidental_kgf_m2": lj["acidental_kgf_m2"],
                **({"grupo_carga_tipica": lj["grupo_carga_tipica"]} if lj.get("grupo_carga_tipica") else {}),
            },
            "origem": "crq",
        })

    # 4. Barras de bordo livre / contorno
    for b in raw["barras"]:
        p1, p2 = nodes.get(b["n1"]), nodes.get(b["n2"])
        if not p1 or not p2:
            continue
        L = round(math.hypot(p2["x"] - p1["x"], p2["y"] - p1["y"]), 2)
        elements.append({
            "pavimento": floor_name,
            "subnivel": sublevel,
            "nome": f"Barra#{b['id']}",
            "tipo": "barra",
            "geometria": {
                "de": p1["name"],
                "para": p2["name"],
                "inicio_cm": [p1["x"], p1["y"]],
                "fim_cm": [p2["x"], p2["y"]],
                "comprimento_cm": L,
            },
            "cargas": {},
            "origem": "crq",
        })

    counts: Dict[str, int] = {}
    for el in elements:
        counts[el["tipo"]] = counts.get(el["tipo"], 0) + 1

    return {
        "file": abs_p,
        "pavimento": floor_name,
        "subnivel": sublevel,
        "count": len(elements),
        "counts_by_type": counts,
        "elements": elements,
    }
