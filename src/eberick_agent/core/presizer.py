# -*- coding: utf-8 -*-
"""
eberick_agent.core.presizer - Motor modular de pré-dimensionamento estrutural (pré-CRQ)
para o AltoQi Eberick, compatível com NBR 6118:2023 e NBR 6120:2019.

Entradas suportadas (100% offline):
  1. Arquivo .ifc (via IFCAnalyzer -> pavimentos, paredes, aberturas, lajes)
  2. Arquivo(s) .dxf (via ezdxf -> camadas ARQ_EIXOS_PAREDES / ARQ_PAREDES / LINE / LWPOLYLINE / ARQ_LAJES)
  3. Modelo estrutural .json já traçado (nós, pilares, vigas, lajes e cargas explícitas)

Modos de pré-dimensionamento:
  - 'ratio' (rápido): relações geométricas configuráveis (ex.: L/10, L/12 para vigas,
    L/40 ou L/30 para lajes, área de influência acumulada para pilares).
  - 'frame' (analítico): monta o pórtico por pavimento e prumada, distribui cargas de laje
    (charneiras plásticas) + alvenarias com desconto de aberturas + peso próprio iterativo,
    resolve o sistema matricial (Método da Rigidez Direta) com combinação ELU (1.4G + 1.4Q)
    e ELS quase-permanente (G + 0.3Q), e pré-dimensiona vigas (domínio 2/3, Vrd2, flecha L/250),
    pilares (nu, flexo-compressão, esbeltez) e lajes (Marcus/flecha).

Opções de engenharia:
  - target_span_cm : vão usual desejado entre pilares (ex.: 300, 400, 500 ou 600 cm)
  - beam_ratio     : divisor L/h no modo 'ratio' (ex.: 10 para 1/10, 12 para 1/12)
  - round_h_cm     : passo de arredondamento de altura de vigas (5 cm padrão; 10 cm opcional)
  - fck_mpa        : resistência característica do concreto (padrão 25 MPa)
  - Exportação direta para arquivos .crq válidos (cabeçalho mínimo 0 layers, b <= h, engastes em balanços!)
"""
import collections
import math
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# ==============================================================================
# Constantes normativas (NBR 6118:2023 / NBR 6120:2019)
# ==============================================================================
GAMMA_CONCRETO_KGF_M3 = 2500.0   # concreto armado: 25 kN/m³ ≈ 2500 kgf/m³
GAMMA_F = 1.4                    # coeficiente de ponderação ELU direto (1.4G + 1.4Q)
PSI_2_RES = 0.3                  # fator quase-permanente residencial (ELS)
KGF_CM2_PER_MPA = 10.19716       # 1 MPa = 10.197 kgf/cm²
DEFAULT_WALL_GAMMA_KGF_M3 = 1292.0  # bloco cerâmico 14 cm + reboco 2 cm/face (NBR 6120)


def _round_up_step(val: float, step: float, vmin: float) -> float:
    if step <= 0:
        return max(vmin, round(val, 1))
    return max(vmin, math.ceil(val / step) * step)


def _dist(p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
    return math.hypot(p2[0] - p1[0], p2[1] - p1[1])


def _pt_seg_dist(pt: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> Tuple[float, float]:
    """Return (perpendicular_distance, parameter_t in [0, 1]) from pt to segment a->b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return _dist(pt, a), 0.0
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / l2))
    proj = (a[0] + t * dx, a[1] + t * dy)
    return _dist(pt, proj), t


def _poly_area(pts: List[Tuple[float, float]]) -> float:
    if len(pts) < 3:
        return 0.0
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return abs(a) * 0.5


def _point_in_poly(pt: Tuple[float, float], poly: List[Tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test."""
    x, y = pt
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _line_intersection(
    a1: Tuple[float, float], a2: Tuple[float, float],
    b1: Tuple[float, float], b2: Tuple[float, float],
    tol: float = 1e-4,
) -> Optional[Tuple[float, float]]:
    """Segment-segment intersection (including slight extension tol_cm handled by caller)."""
    x1, y1 = a1
    x2, y2 = a2
    x3, y3 = b1
    x4, y4 = b2
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-6:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom
    if -tol <= t <= 1.0 + tol and -tol <= u <= 1.0 + tol:
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    return None


# ==============================================================================
# 1. EXTRATORES DE GEOMETRIA (IFC, DXF e JSON) -> Modelo Neutro por Pavimento
# ==============================================================================

def _merge_and_split_axes(
    raw_axes: List[Dict[str, Any]],
    snap_tol_cm: float = 20.0,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Normaliza um conjunto de eixos de parede/viga:
      1. Quebra segmentos em interseções internas (T e X).
      2. Faz snap de nós próximos (<= snap_tol_cm) preservando alinhamento ortogonal.
      3. Remove segmentos degenerados (< 25 cm) e duplicados.
    Retorna (nodes, segments).
    """
    # Step 1: collect split parameters on every segment (from intersections + near endpoints)
    splits: List[List[float]] = [[0.0, 1.0] for _ in raw_axes]
    n_raw = len(raw_axes)
    for i in range(n_raw):
        a1, a2 = raw_axes[i]["p1"], raw_axes[i]["p2"]
        la = _dist(a1, a2)
        if la < 15.0:
            continue
        for j in range(i + 1, n_raw):
            b1, b2 = raw_axes[j]["p1"], raw_axes[j]["p2"]
            lb = _dist(b1, b2)
            if lb < 15.0:
                continue
            # Segment intersection (allow tiny extension up to snap_tol_cm)
            inter = _line_intersection(a1, a2, b1, b2, tol=snap_tol_cm / max(la, lb, 1.0))
            if inter is not None:
                da, ta = _pt_seg_dist(inter, a1, a2)
                db, tb = _pt_seg_dist(inter, b1, b2)
                if da <= snap_tol_cm and db <= snap_tol_cm:
                    if 0.02 < ta < 0.98:
                        splits[i].append(ta)
                    if 0.02 < tb < 0.98:
                        splits[j].append(tb)
            # Endpoint of j near interior of i (T-junction)
            for ep in (b1, b2):
                d, t = _pt_seg_dist(ep, a1, a2)
                if d <= snap_tol_cm and 0.02 < t < 0.98:
                    splits[i].append(t)
            for ep in (a1, a2):
                d, t = _pt_seg_dist(ep, b1, b2)
                if d <= snap_tol_cm and 0.02 < t < 0.98:
                    splits[j].append(t)

    # Step 2: emit sub-segments and snap endpoints into unique nodes
    nodes: List[Dict[str, Any]] = []

    def get_or_add_node(pt: Tuple[float, float]) -> int:
        best_idx = None
        best_d = snap_tol_cm
        for idx, nd in enumerate(nodes):
            d = _dist(pt, (nd["x"], nd["y"]))
            if d <= best_d:
                best_d = d
                best_idx = idx
        if best_idx is not None:
            return best_idx
        nid = len(nodes)
        nodes.append({"id": nid, "x": round(pt[0], 1), "y": round(pt[1], 1)})
        return nid

    segments: List[Dict[str, Any]] = []
    seen_pairs = set()
    for i, ax in enumerate(raw_axes):
        a1, a2 = ax["p1"], ax["p2"]
        if _dist(a1, a2) < 20.0:
            continue
        ts = sorted(set(round(t, 4) for t in splits[i]))
        # Filter very close split params
        clean_ts = [ts[0]]
        for t in ts[1:]:
            if (t - clean_ts[-1]) * _dist(a1, a2) >= 20.0:
                clean_ts.append(t)
        if clean_ts[-1] < 0.99:
            clean_ts[-1] = 1.0
        for k in range(len(clean_ts) - 1):
            t0, t1 = clean_ts[k], clean_ts[k + 1]
            p0 = (a1[0] + t0 * (a2[0] - a1[0]), a1[1] + t0 * (a2[1] - a1[1]))
            p1 = (a1[0] + t1 * (a2[0] - a1[0]), a1[1] + t1 * (a2[1] - a1[1]))
            n0 = get_or_add_node(p0)
            n1 = get_or_add_node(p1)
            if n0 == n1:
                continue
            key = (min(n0, n1), max(n0, n1))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            seg_len = _dist((nodes[n0]["x"], nodes[n0]["y"]), (nodes[n1]["x"], nodes[n1]["y"]))
            if seg_len < 25.0:
                continue
            # Proportionally assign openings intersecting this sub-segment
            seg_ops = []
            for op in ax.get("openings") or []:
                oc = op.get("center_cm")
                if oc:
                    d_op, _ = _pt_seg_dist(oc, p0, p1)
                    if d_op <= max(35.0, ax.get("thickness_cm", 15.0) * 1.5):
                        seg_ops.append(op)
            segments.append({
                "id": len(segments),
                "n1": n0,
                "n2": n1,
                "length_cm": round(seg_len, 1),
                "wall_thickness_cm": ax.get("thickness_cm", 15.0),
                "wall_height_cm": ax.get("height_cm", 270.0),
                "wall_gamma_kgf_m3": ax.get("gamma_kgf_m3", DEFAULT_WALL_GAMMA_KGF_M3),
                "wall_linear_load_kgf_m": ax.get("linear_load_kgf_m"),
                "openings": seg_ops,
                "has_wall": ax.get("has_wall", True),
            })

    return nodes, segments


def load_model_from_ifc(
    ifc_path: str,
    storey_filter: Optional[str] = None,
    min_wall_thickness_cm: float = 7.0,
    default_live_load_kgf_m2: float = 150.0,
    default_rev_load_kgf_m2: float = 100.0,
) -> Dict[str, Any]:
    """Extrai um modelo estrutural neutro multi-pavimento a partir de um arquivo .ifc."""
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer

    an = IFCAnalyzer(ifc_path)
    all_storeys = an.get_storeys()
    if storey_filter:
        sf = storey_filter.strip().lower()
        target_storeys = [s for s in all_storeys if sf in s["name"].lower()]
    else:
        # Ignore empty storeys with 0 walls and 0 slabs and 0 beams
        target_storeys = [
            s for s in all_storeys
            if (s["counts"]["walls"] + s["counts"]["slabs"] + s["counts"]["beams"]) > 0
        ]

    floors_out = []
    for st in target_storeys:
        st_name = st["name"]
        pd_cm = st["height_to_next_cm"] or 300.0
        data = an.extract_storey_plan_data(storey=st_name, min_wall_thickness_cm=min_wall_thickness_cm)

        raw_axes = []
        forbidden_zones = []  # openings (doors/windows) where pillars should NOT be placed!

        for w in data["walls"]:
            ax = w.get("axis_cm")
            if not ax or len(ax) < 2:
                continue
            ops_clean = []
            for op in w.get("openings") or []:
                ofp = op.get("footprint_cm") or []
                if ofp:
                    xs = [p[0] for p in ofp]
                    ys = [p[1] for p in ofp]
                    cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
                    oc_info = {
                        "kind": op.get("kind", "opening"),
                        "name": op.get("name"),
                        "width_cm": op.get("width_cm") or max(max(xs) - min(xs), max(ys) - min(ys)),
                        "height_cm": op.get("height_cm") or 120.0,
                        "center_cm": (round(cx, 1), round(cy, 1)),
                        "radius_cm": max(20.0, (op.get("width_cm") or 80.0) * 0.5 + 10.0),
                    }
                    ops_clean.append(oc_info)
                    forbidden_zones.append(oc_info)
            for k in range(len(ax) - 1):
                raw_axes.append({
                    "p1": (float(ax[k][0]), float(ax[k][1])),
                    "p2": (float(ax[k + 1][0]), float(ax[k + 1][1])),
                    "thickness_cm": w.get("thickness_cm") or 15.0,
                    "height_cm": min(w.get("height_cm") or (pd_cm - 30.0), pd_cm),
                    "gamma_kgf_m3": DEFAULT_WALL_GAMMA_KGF_M3,
                    "linear_load_kgf_m": w.get("ifc_linear_load_kgf_m"),
                    "openings": ops_clean,
                    "has_wall": True,
                })

        # If storey has beams but no walls (e.g. Baldrame), use beams as axes!
        if not raw_axes and data["beams"]:
            for b in data["beams"]:
                fp = b.get("footprint_cm") or []
                if len(fp) >= 4:
                    xs, ys = [p[0] for p in fp], [p[1] for p in fp]
                    dx, dy = max(xs) - min(xs), max(ys) - min(ys)
                    if dx >= dy:
                        ym = (min(ys) + max(ys)) / 2.0
                        p1, p2 = (min(xs), ym), (max(xs), ym)
                        thick = max(14.0, dy)
                    else:
                        xm = (min(xs) + max(xs)) / 2.0
                        p1, p2 = (xm, min(ys)), (xm, max(ys))
                        thick = max(14.0, dx)
                    raw_axes.append({
                        "p1": p1, "p2": p2, "thickness_cm": thick,
                        "height_cm": 0.0, "has_wall": False, "openings": [],
                    })

        nodes, segments = _merge_and_split_axes(raw_axes, snap_tol_cm=22.0)

        slabs_clean = []
        for idx_s, sl in enumerate(data["slabs"], 1):
            fp = sl.get("footprint_cm") or []
            if len(fp) < 3:
                continue
            # Skip obvious outdoor street/site slabs (e.g., named 'Rua')
            if (sl.get("name") or "").strip().lower() in ("rua", "calçada", "calcada", "terreno"):
                continue
            xs, ys = [p[0] for p in fp], [p[1] for p in fp]
            lx, ly = max(xs) - min(xs), max(ys) - min(ys)
            area_m2 = sl.get("gross_area_m2") or (_poly_area(fp) / 10000.0)
            if area_m2 < 0.5:
                continue
            is_roof = "cobertura" in st_name.lower() or (sl.get("predefined_type") or "").upper() == "ROOF"
            slabs_clean.append({
                "name": f"L{idx_s}",
                "source_name": sl.get("name"),
                "footprint_cm": [(round(p[0], 1), round(p[1], 1)) for p in fp],
                "lx_cm": round(min(lx, ly), 1),
                "ly_cm": round(max(lx, ly), 1),
                "area_m2": round(area_m2, 2),
                "init_thickness_cm": sl.get("thickness_cm") or 10.0,
                "rev_kgf_m2": 50.0 if is_roof else default_rev_load_kgf_m2,
                "acid_kgf_m2": 100.0 if is_roof else default_live_load_kgf_m2,
                "cantilever": False,
            })

        floors_out.append({
            "name": st_name,
            "elevation_cm": st["elevation_cm"],
            "height_cm": pd_cm,
            "nodes": nodes,
            "segments": segments,
            "slabs": slabs_clean,
            "forbidden_zones": forbidden_zones,
            "is_foundation": (st["index"] == 0 or "baldrame" in st_name.lower()),
        })

    return {
        "source_type": "ifc",
        "source_file": os.path.abspath(ifc_path),
        "floors": floors_out,
    }


def load_model_from_dxf(
    dxf_paths: List[str],
    floor_names: Optional[List[str]] = None,
    floor_height_cm: float = 300.0,
    unit: str = "auto",
    wall_layers: Optional[List[str]] = None,
    slab_layers: Optional[List[str]] = None,
    opening_layers: Optional[List[str]] = None,
    default_wall_thickness_cm: float = 15.0,
    default_live_load_kgf_m2: float = 150.0,
    default_rev_load_kgf_m2: float = 100.0,
) -> Dict[str, Any]:
    """
    Carrega 1 ou mais plantas baixas .dxf (tanto geradas por `ifc plan` quanto DXFs
    arquitetônicos limpos em m ou cm) para o modelo estrutural neutro.
    """
    import ezdxf

    floors_out = []
    for idx, dxf_path in enumerate(dxf_paths):
        abs_p = os.path.abspath(dxf_path)
        if not os.path.exists(abs_p):
            raise FileNotFoundError(f"Arquivo DXF não encontrado: {abs_p}")
        doc = ezdxf.readfile(abs_p)
        msp = doc.modelspace()

        # Collect raw LINE and LWPOLYLINE segments grouped by layer
        layer_segs = collections.defaultdict(list)
        layer_polys = collections.defaultdict(list)
        all_coords = []

        for ent in msp:
            etype = ent.dxftype()
            lname = (ent.dxf.layer or "0").strip()
            if etype == "LINE":
                p1 = (float(ent.dxf.start.x), float(ent.dxf.start.y))
                p2 = (float(ent.dxf.end.x), float(ent.dxf.end.y))
                layer_segs[lname].append((p1, p2))
                all_coords.extend([p1, p2])
            elif etype == "LWPOLYLINE":
                pts = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")]
                if len(pts) < 2:
                    continue
                all_coords.extend(pts)
                is_closed = bool(ent.closed) or (_dist(pts[0], pts[-1]) < 1e-3 and len(pts) >= 4)
                if is_closed:
                    layer_polys[lname].append(pts)
                else:
                    for k in range(len(pts) - 1):
                        layer_segs[lname].append((pts[k], pts[k + 1]))

        if not all_coords:
            raise ValueError(f"Nenhuma linha/polilinha encontrada no DXF: {abs_p}")

        # Unit auto-detection (if span < 120 units -> likely meters -> multiply by 100!)
        xs = [p[0] for p in all_coords]
        ys = [p[1] for p in all_coords]
        span = max(max(xs) - min(xs), max(ys) - min(ys))
        if unit.lower() == "m":
            scale = 100.0
        elif unit.lower() == "cm":
            scale = 1.0
        else:
            scale = 100.0 if span < 120.0 else 1.0

        def sc(pt):
            return (pt[0] * scale, pt[1] * scale)

        # Smart layer classification (works automatically with `ifc plan` DXFs AND generic arch DXFs!)
        all_layers = set(layer_segs.keys()) | set(layer_polys.keys())
        has_eixos = any("eixo" in l.lower() for l in all_layers)

        raw_axes = []
        forbidden_zones = []
        slabs_clean = []

        # 1. Opening layers (doors/windows)
        for l in all_layers:
            ll = l.lower()
            is_op = (
                (opening_layers and any(ol.lower() in ll for ol in opening_layers))
                or any(k in ll for k in ("abertura", "porta", "janela", "door", "window"))
            )
            if is_op:
                for poly in layer_polys[l]:
                    spts = [sc(p) for p in poly]
                    pxs, pys = [p[0] for p in spts], [p[1] for p in spts]
                    cx, cy = (min(pxs) + max(pxs)) / 2.0, (min(pys) + max(pys)) / 2.0
                    w_op = max(max(pxs) - min(pxs), max(pys) - min(pys))
                    forbidden_zones.append({
                        "kind": "door" if "porta" in ll or "door" in ll else "window",
                        "name": l,
                        "width_cm": round(w_op, 1),
                        "height_cm": 210.0 if ("porta" in ll or "door" in ll) else 120.0,
                        "center_cm": (round(cx, 1), round(cy, 1)),
                        "radius_cm": max(20.0, w_op * 0.5 + 10.0),
                    })

        # 2. Slab layers
        for l in all_layers:
            ll = l.lower()
            is_sl = (
                (slab_layers and any(sl.lower() in ll for sl in slab_layers))
                or any(k in ll for k in ("laje", "slab", "piso"))
            )
            if is_sl:
                for poly in layer_polys[l]:
                    spts = [sc(p) for p in poly]
                    area_m2 = _poly_area(spts) / 10000.0
                    if area_m2 < 1.0:
                        continue
                    pxs, pys = [p[0] for p in spts], [p[1] for p in spts]
                    lx, ly = max(pxs) - min(pxs), max(pys) - min(pys)
                    slabs_clean.append({
                        "name": f"L{len(slabs_clean) + 1}",
                        "source_name": l,
                        "footprint_cm": [(round(p[0], 1), round(p[1], 1)) for p in spts],
                        "lx_cm": round(min(lx, ly), 1),
                        "ly_cm": round(max(lx, ly), 1),
                        "area_m2": round(area_m2, 2),
                        "init_thickness_cm": 10.0,
                        "rev_kgf_m2": default_rev_load_kgf_m2,
                        "acid_kgf_m2": default_live_load_kgf_m2,
                        "cantilever": False,
                    })

        # 3. Wall / beam axes
        def is_wall_layer(l):
            ll = l.lower()
            if wall_layers:
                return any(wl.lower() in ll for wl in wall_layers)
            if has_eixos:
                return "eixo" in ll
            if any(k in ll for k in ("abertura", "porta", "janela", "laje", "texto", "cota", "mobil", "escada", "ambiente")):
                return False
            return True

        for l in all_layers:
            if not is_wall_layer(l):
                continue
            for p1, p2 in layer_segs[l]:
                sp1, sp2 = sc(p1), sc(p2)
                if _dist(sp1, sp2) >= 25.0:
                    raw_axes.append({
                        "p1": sp1, "p2": sp2,
                        "thickness_cm": default_wall_thickness_cm,
                        "height_cm": max(0.0, floor_height_cm - 30.0),
                        "gamma_kgf_m3": DEFAULT_WALL_GAMMA_KGF_M3,
                        "openings": [],
                        "has_wall": True,
                    })
            # If no explicit axes layer and closed wall rectangles exist, extract their centerlines!
            if not has_eixos:
                for poly in layer_polys[l]:
                    spts = [sc(p) for p in poly]
                    pxs, pys = [p[0] for p in spts], [p[1] for p in spts]
                    dx, dy = max(pxs) - min(pxs), max(pys) - min(pys)
                    thick = min(dx, dy)
                    span_w = max(dx, dy)
                    if 6.0 <= thick <= 45.0 and span_w >= 40.0:
                        if dx >= dy:
                            ym = (min(pys) + max(pys)) / 2.0
                            p1, p2 = (min(pxs), ym), (max(pxs), ym)
                        else:
                            xm = (min(pxs) + max(pxs)) / 2.0
                            p1, p2 = (xm, min(pys)), (xm, max(pys))
                        raw_axes.append({
                            "p1": p1, "p2": p2,
                            "thickness_cm": round(thick, 1),
                            "height_cm": max(0.0, floor_height_cm - 30.0),
                            "gamma_kgf_m3": DEFAULT_WALL_GAMMA_KGF_M3,
                            "openings": [],
                            "has_wall": True,
                        })

        # Associate openings with nearest raw_axis
        for op in forbidden_zones:
            best_ax, best_d = None, 40.0
            for ax in raw_axes:
                d, _ = _pt_seg_dist(op["center_cm"], ax["p1"], ax["p2"])
                if d < best_d:
                    best_d = d
                    best_ax = ax
            if best_ax is not None:
                best_ax["openings"].append(op)

        nodes, segments = _merge_and_split_axes(raw_axes, snap_tol_cm=22.0)
        fname = (
            floor_names[idx]
            if (floor_names and idx < len(floor_names))
            else os.path.splitext(os.path.basename(abs_p))[0]
        )
        floors_out.append({
            "name": fname,
            "elevation_cm": round(idx * floor_height_cm, 1),
            "height_cm": floor_height_cm,
            "detected_dxf_scale_to_cm": scale,
            "nodes": nodes,
            "segments": segments,
            "slabs": slabs_clean,
            "forbidden_zones": forbidden_zones,
            "is_foundation": (idx == 0),
        })

    return {
        "source_type": "dxf",
        "source_files": [os.path.abspath(p) for p in dxf_paths],
        "floors": floors_out,
    }


# ==============================================================================
# 2. LANÇAMENTO INTELIGENTE DE PILARES (COM VÃO USUAL CONFIGURÁVEL: 3..6 m)
# ==============================================================================

def _is_in_opening(pt: Tuple[float, float], forbidden_zones: List[Dict[str, Any]]) -> bool:
    for fz in forbidden_zones:
        if _dist(pt, fz["center_cm"]) < fz.get("radius_cm", 45.0):
            return True
    return False


def place_pillars_on_model(
    model: Dict[str, Any],
    target_span_cm: float = 400.0,
    min_pillar_dist_cm: float = 180.0,
) -> Dict[str, Any]:
    """
    Lança pilares coerentes nos nós dos eixos de vigas/paredes, respeitando:
      - Vão usual desejado `target_span_cm` (ex.: 300, 400, 500 ou 600 cm)
      - Distância mínima entre pilares (`min_pillar_dist_cm`)
      - Não colocar pilar sobre portas/janelas (`forbidden_zones`)
      - Continuidade vertical de prumadas entre pavimentos!
    """
    max_span_cm = max(target_span_cm * 1.25, target_span_cm + 60.0)

    # 1. Global pillar columns registry (for vertical continuity across floors!)
    # Each entry: {"name": "P1", "x": x, "y": y}
    global_columns: List[Dict[str, Any]] = []

    def match_global_col(x: float, y: float, tol: float = 45.0) -> Optional[Dict[str, Any]]:
        best, bd = None, tol
        for gc in global_columns:
            d = _dist((x, y), (gc["x"], gc["y"]))
            if d <= bd:
                bd = d
                best = gc
        return best

    # Process from top floor down (or highest wall density floor first) so upper pillars propagate down!
    floors = model["floors"]
    order = list(range(len(floors) - 1, -1, -1))

    for fi in order:
        fl = floors[fi]
        nodes = fl["nodes"]
        segs = fl["segments"]
        fzones = fl.get("forbidden_zones") or []

        if not nodes:
            fl["pillars"] = []
            continue

        # Compute node degree & incident segment lengths
        adj = collections.defaultdict(list)
        for s in segs:
            adj[s["n1"]].append(s)
            adj[s["n2"]].append(s)

        # Priority order:
        #  1) Nodes matching an existing upper-floor pillar (vertical continuity!)
        #  2) Corners / intersections (degree >= 2) not inside openings
        #  3) Free ends of long walls (degree == 1, length >= 120 cm)
        chosen_node_ids = set()
        node_to_col_name: Dict[int, str] = {}
        used_col_names = set()

        # Pass A: propagate upper pillars down (at most 1 node per global column per floor!)
        for gc in global_columns:
            best_nd, best_d = None, 45.0
            for nd in nodes:
                if nd["id"] in chosen_node_ids:
                    continue
                d = _dist((nd["x"], nd["y"]), (gc["x"], gc["y"]))
                if d <= best_d and not _is_in_opening((nd["x"], nd["y"]), fzones):
                    best_d = d
                    best_nd = nd
            if best_nd is not None:
                chosen_node_ids.add(best_nd["id"])
                node_to_col_name[best_nd["id"]] = gc["name"]
                used_col_names.add(gc["name"])

        # Pass B: corners & intersections (sorted by degree desc, then total incident length desc)
        candidates = sorted(
            nodes,
            key=lambda nd: (
                len(adj[nd["id"]]),
                sum(s["length_cm"] for s in adj[nd["id"]]),
            ),
            reverse=True,
        )
        for nd in candidates:
            nid = nd["id"]
            if nid in chosen_node_ids:
                continue
            deg = len(adj[nid])
            if deg < 2:
                continue
            pt = (nd["x"], nd["y"])
            if _is_in_opening(pt, fzones):
                continue
            # Respect min distance to already placed pillars on this floor
            if any(_dist(pt, (nodes[pid]["x"], nodes[pid]["y"])) < min_pillar_dist_cm for pid in chosen_node_ids):
                continue
            chosen_node_ids.add(nid)
            gc = match_global_col(nd["x"], nd["y"], tol=45.0)
            if gc is None or gc["name"] in used_col_names:
                cname = f"P{len(global_columns) + 1}"
                gc = {"name": cname, "x": nd["x"], "y": nd["y"]}
                global_columns.append(gc)
            node_to_col_name[nid] = gc["name"]
            used_col_names.add(gc["name"])

        # Pass C: subdivide any beam span between pillars exceeding max_span_cm!
        new_segs = []
        for s in segs:
            n1, n2 = nodes[s["n1"]], nodes[s["n2"]]
            L = s["length_cm"]
            if L > max_span_cm:
                n_div = max(2, int(math.ceil(L / target_span_cm)))
                prev_nid = s["n1"]
                for step_k in range(1, n_div):
                    frac = step_k / float(n_div)
                    mx = round(n1["x"] + frac * (n2["x"] - n1["x"]), 1)
                    my = round(n1["y"] + frac * (n2["y"] - n1["y"]), 1)
                    # Shift slightly if hitting an opening
                    if _is_in_opening((mx, my), fzones):
                        for delta in (0.08, -0.08, 0.14, -0.14):
                            f2 = max(0.15, min(0.85, frac + delta))
                            tx = round(n1["x"] + f2 * (n2["x"] - n1["x"]), 1)
                            ty = round(n1["y"] + f2 * (n2["y"] - n1["y"]), 1)
                            if not _is_in_opening((tx, ty), fzones):
                                mx, my = tx, ty
                                break
                    new_nid = len(nodes)
                    nodes.append({"id": new_nid, "x": mx, "y": my})
                    if not _is_in_opening((mx, my), fzones):
                        chosen_node_ids.add(new_nid)
                        gc = match_global_col(mx, my, tol=45.0)
                        if gc is None or gc["name"] in used_col_names:
                            cname = f"P{len(global_columns) + 1}"
                            gc = {"name": cname, "x": mx, "y": my}
                            global_columns.append(gc)
                        node_to_col_name[new_nid] = gc["name"]
                        used_col_names.add(gc["name"])
                    seg_copy = dict(s)
                    seg_copy["id"] = len(new_segs)
                    seg_copy["n1"] = prev_nid
                    seg_copy["n2"] = new_nid
                    seg_copy["length_cm"] = round(_dist((nodes[prev_nid]["x"], nodes[prev_nid]["y"]), (mx, my)), 1)
                    new_segs.append(seg_copy)
                    prev_nid = new_nid
                seg_last = dict(s)
                seg_last["id"] = len(new_segs)
                seg_last["n1"] = prev_nid
                seg_last["n2"] = s["n2"]
                seg_last["length_cm"] = round(_dist((nodes[prev_nid]["x"], nodes[prev_nid]["y"]), (n2["x"], n2["y"])), 1)
                new_segs.append(seg_last)
            else:
                s_copy = dict(s)
                s_copy["id"] = len(new_segs)
                new_segs.append(s_copy)

        fl["segments"] = new_segs

        # Recompute incident spans for pillar orientation (greater inertia along greater span!)
        adj2 = collections.defaultdict(list)
        for s in new_segs:
            adj2[s["n1"]].append(s)
            adj2[s["n2"]].append(s)

        pillars = []
        for nid in sorted(chosen_node_ids):
            nd = nodes[nid]
            span_x, span_y = 0.0, 0.0
            for s in adj2[nid]:
                other = nodes[s["n2"] if s["n1"] == nid else s["n1"]]
                dx = abs(other["x"] - nd["x"])
                dy = abs(other["y"] - nd["y"])
                if dx >= dy:
                    span_x = max(span_x, s["length_cm"])
                else:
                    span_y = max(span_y, s["length_cm"])
            # Count neighbor pillars to classify canto / borda / interno
            deg = len(adj2[nid])
            pos_type = "canto" if deg <= 2 else ("borda" if deg == 3 else "interno")
            pillars.append({
                "node_id": nid,
                "name": node_to_col_name[nid],
                "x": nd["x"],
                "y": nd["y"],
                "position_type": pos_type,
                "max_span_x_cm": round(span_x, 1),
                "max_span_y_cm": round(span_y, 1),
                "major_axis": "X" if span_x > span_y else "Y",
            })
        fl["pillars"] = pillars

    # Re-sort global pillar numbering top->bottom, left->right (standard Eberick convention!)
    global_columns.sort(key=lambda c: (-round(c["y"] / 50.0), round(c["x"] / 50.0)))
    rename_map = {c["name"]: f"P{i + 1}" for i, c in enumerate(global_columns)}
    for fl in floors:
        for p in fl.get("pillars") or []:
            p["name"] = rename_map.get(p["name"], p["name"])
        fl["pillars"].sort(key=lambda p: int(p["name"][1:]) if p["name"][1:].isdigit() else 999)

    return model


# ==============================================================================
# 3. MOTOR DE CÁLCULO — SOLVER DE PÓRTICO (MÉTODO DA RIGIDEZ DIRETA) + NBR 6118
# ==============================================================================

def _beam_wall_linear_load(seg: Dict[str, Any]) -> float:
    """Calcula carga linear de alvenaria (kgf/m) já descontando aberturas de portas/janelas."""
    if not seg.get("has_wall", True):
        return 0.0
    if seg.get("wall_linear_load_kgf_m") is not None:
        return max(0.0, float(seg["wall_linear_load_kgf_m"]))
    h_m = float(seg.get("wall_height_cm", 270.0)) / 100.0
    t_m = float(seg.get("wall_thickness_cm", 15.0)) / 100.0
    gamma = float(seg.get("wall_gamma_kgf_m3", DEFAULT_WALL_GAMMA_KGF_M3))
    L_m = max(0.25, float(seg["length_cm"]) / 100.0)
    gross_area = L_m * h_m
    op_area = sum(
        (float(op.get("width_cm", 0.0)) / 100.0) * (float(op.get("height_cm", 0.0)) / 100.0)
        for op in (seg.get("openings") or [])
    )
    net_ratio = max(0.15, (gross_area - min(op_area, gross_area * 0.85)) / max(gross_area, 1e-6))
    return round(gamma * t_m * h_m * net_ratio, 1)


def _distribute_slabs_to_beams(fl: Dict[str, Any]) -> Dict[int, Tuple[float, float]]:
    """
    Distribui as cargas permanentes (G_slab) e acidentais (Q_slab) de cada laje para os
    trechos de viga que a contornam ou intersectam (charneiras plásticas simplificadas).
    Retorna dict {seg_id: (g_kgf_m, q_kgf_m)}.
    """
    nodes = fl["nodes"]
    segs = fl["segments"]
    contrib = {s["id"]: [0.0, 0.0] for s in segs}

    for sl in fl.get("slabs") or []:
        fp = sl["footprint_cm"]
        h_m = float(sl.get("h_cm") or sl.get("init_thickness_cm") or 10.0) / 100.0
        g_m2 = h_m * GAMMA_CONCRETO_KGF_M3 + float(sl.get("rev_kgf_m2", 100.0))
        q_m2 = float(sl.get("acid_kgf_m2", 150.0))
        area_m2 = float(sl.get("area_m2", 1.0))

        # Find beam segments supporting this slab (midpoint inside or near slab boundary)
        supporting = []
        for s in segs:
            p1 = (nodes[s["n1"]]["x"], nodes[s["n1"]]["y"])
            p2 = (nodes[s["n2"]]["x"], nodes[s["n2"]]["y"])
            mid = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)
            on_edge = any(_pt_seg_dist(mid, fp[i], fp[(i + 1) % len(fp)])[0] <= 45.0 for i in range(len(fp)))
            if on_edge or _point_in_poly(mid, fp):
                supporting.append(s)
        if not supporting:
            continue
        total_L_m = sum(s["length_cm"] / 100.0 for s in supporting)
        if total_L_m < 0.5:
            continue
        # Equivalent tributary strip width b_trib = A_laje / sum(L_vigas_apoio)
        b_trib_m = area_m2 / total_L_m
        for s in supporting:
            contrib[s["id"]][0] += g_m2 * b_trib_m
            contrib[s["id"]][1] += q_m2 * b_trib_m

    return {sid: (round(v[0], 1), round(v[1], 1)) for sid, v in contrib.items()}


def _solve_2d_frame_chain(
    spans_m: List[float],
    q_elu_kgf_m: List[float],
    q_els_kgf_m: List[float],
    EI_kgf_m2: List[float],
    col_stiff_rot: List[float],
) -> List[Dict[str, float]]:
    """
    Solver matricial (Método da Rigidez Direta) para viga contínua / pórtico plano com
    N vãos e N+1 apoios elásticos à rotação (rigidez dos pilares k_rot = 4*EI_col/H_col).
    Retorna para cada vão: M_left_d, M_right_d, M_pos_d (kgf·m), V_max_d (kgf),
    R_left_d, R_right_d (kgf), deflection_els_cm.
    """
    n_spans = len(spans_m)
    n_nodes = n_spans + 1
    K = np.zeros((n_nodes, n_nodes), dtype=float)
    F_elu = np.zeros(n_nodes, dtype=float)
    F_els = np.zeros(n_nodes, dtype=float)

    for i in range(n_spans):
        L = max(0.25, spans_m[i])
        EI = max(1e3, EI_kgf_m2[i])
        k_loc = (2.0 * EI / L) * np.array([[2.0, 1.0], [1.0, 2.0]])
        K[i:i + 2, i:i + 2] += k_loc
        # Fixed-end moments for uniform load q: +qL^2/12 at left, -qL^2/12 at right
        m_fix_elu = q_elu_kgf_m[i] * L * L / 12.0
        m_fix_els = q_els_kgf_m[i] * L * L / 12.0
        F_elu[i] -= m_fix_elu
        F_elu[i + 1] += m_fix_elu
        F_els[i] -= m_fix_els
        F_els[i + 1] += m_fix_els

    # Add column rotational stiffness at supports
    for j in range(n_nodes):
        K[j, j] += max(1.0, col_stiff_rot[j])

    theta_elu = np.linalg.solve(K, F_elu)
    theta_els = np.linalg.solve(K, F_els)

    results = []
    for i in range(n_spans):
        L = max(0.25, spans_m[i])
        EI = max(1e3, EI_kgf_m2[i])
        q_d = q_elu_kgf_m[i]
        q_s = q_els_kgf_m[i]

        # End moments (positive = counter-clockwise on beam end)
        m_l = (2.0 * EI / L) * (2.0 * theta_elu[i] + theta_elu[i + 1]) + q_d * L * L / 12.0
        m_r = (2.0 * EI / L) * (theta_elu[i] + 2.0 * theta_elu[i + 1]) - q_d * L * L / 12.0

        # End shears / reactions
        v_l = q_d * L / 2.0 + (m_l + m_r) / L
        v_r = q_d * L - v_l

        # Sagging moment at x where V(x)=0
        x0 = max(0.0, min(L, v_l / max(q_d, 1e-6)))
        m_pos = max(0.0, v_l * x0 - 0.5 * q_d * x0 * x0 - m_l)
        m_neg_l = max(0.0, m_l)
        m_neg_r = max(0.0, -m_r)

        # Midspan elastic deflection under ELS quasi-permanent load (with cracked inertia ~ 0.5*EI)
        m_l_s = (2.0 * EI / L) * (2.0 * theta_els[i] + theta_els[i + 1]) + q_s * L * L / 12.0
        m_r_s = (2.0 * EI / L) * (theta_els[i] + 2.0 * theta_els[i + 1]) - q_s * L * L / 12.0
        EI_eff = 0.5 * EI  # Branson effective inertia estimate for cracked RC beam
        # Deflection at midspan: 5*q*L^4/(384*EI) - (M_l - M_r)*L^2/(16*EI)
        defl_m = max(0.0, (5.0 * q_s * (L ** 4)) / (384.0 * EI_eff) - (m_l_s - m_r_s) * (L ** 2) / (16.0 * EI_eff))

        results.append({
            "M_neg_left_kgfm": round(m_neg_l, 1),
            "M_neg_right_kgfm": round(m_neg_r, 1),
            "M_pos_kgfm": round(m_pos, 1),
            "M_max_d_kgfm": round(max(m_pos, m_neg_l, m_neg_r), 1),
            "V_max_d_kgf": round(max(abs(v_l), abs(v_r)), 1),
            "R_left_d_kgf": round(max(0.0, v_l), 1),
            "R_right_d_kgf": round(max(0.0, v_r), 1),
            "deflection_els_cm": round(defl_m * 100.0, 3),
            "deflection_limit_cm": round((L * 100.0) / 250.0, 3),
        })
    return results


def presize_model(
    model: Dict[str, Any],
    mode: str = "frame",
    target_span_cm: float = 400.0,
    beam_ratio: float = 10.0,
    round_h_cm: float = 5.0,
    fck_mpa: float = 25.0,
    min_beam_bw_cm: float = 15.0,
    min_beam_h_cm: float = 30.0,
    min_pillar_b_cm: float = 15.0,
) -> Dict[str, Any]:
    """
    Executa o pré-dimensionamento completo em todos os pavimentos do modelo neutro.
    mode:
      - 'ratio' : pré-dimensionamento rápido por relações geométricas (ex.: L/10 ou L/12) + área de influência
      - 'frame' : análise estrutural direta (pórtico/vigas contínuas ELU+ELS) + dimensionamento NBR 6118
    """
    mode = mode.strip().lower()
    if mode not in ("ratio", "frame"):
        raise ValueError(f"Modo inválido '{mode}'. Use 'ratio' ou 'frame'.")

    # Ensure pillars are placed if not already present in the model
    if not any(fl.get("pillars") for fl in model["floors"]):
        place_pillars_on_model(model, target_span_cm=target_span_cm)

    fcd_kgf_cm2 = (fck_mpa / 1.4) * KGF_CM2_PER_MPA  # design concrete compressive strength
    Ecs_kgf_m2 = (0.85 * 5600.0 * math.sqrt(fck_mpa)) * KGF_CM2_PER_MPA * 1e4  # NBR 6118 secant modulus

    floors = model["floors"]
    # Pillar vertical load accumulator (top -> bottom!)
    pillar_N_d_cum: Dict[str, float] = collections.defaultdict(float)
    pillar_M_x_max: Dict[str, float] = collections.defaultdict(float)
    pillar_M_y_max: Dict[str, float] = collections.defaultdict(float)

    floor_reports = []
    # Process top floor -> bottom floor so pillar axial loads accumulate correctly!
    for fi in range(len(floors) - 1, -1, -1):
        fl = floors[fi]
        nodes = fl["nodes"]
        segs = fl["segments"]
        pillars = fl.get("pillars") or []
        slabs = fl.get("slabs") or []
        pd_cm = float(fl.get("height_cm", 300.0))

        pillar_by_node = {p["node_id"]: p for p in pillars}

        # --------------------------------------------------------------
        # A) Pré-dimensionamento de LAJES
        # --------------------------------------------------------------
        slab_reports = []
        for sl in slabs:
            lx = float(sl["lx_cm"])
            ly = float(sl["ly_cm"])
            is_cant = bool(sl.get("cantilever", False))
            h_min = 10.0 if is_cant else 8.0
            if mode == "ratio":
                div = 12.0 if is_cant else (40.0 if ly / max(lx, 1.0) <= 2.0 else 30.0)
                h_calc = lx / div
            else:
                # Analytical estimate: Marcus bending + L/250 deflection check
                lam = ly / max(lx, 1.0)
                h_try = max(h_min, float(sl.get("init_thickness_cm", 10.0)))
                for _ in range(2):
                    g_m2 = (h_try / 100.0) * GAMMA_CONCRETO_KGF_M3 + float(sl.get("rev_kgf_m2", 100.0))
                    q_m2 = float(sl.get("acid_kgf_m2", 150.0))
                    p_d = GAMMA_F * (g_m2 + q_m2) / 10000.0  # kgf/cm²
                    if is_cant:
                        m_d_cm = p_d * (lx ** 2) / 2.0  # kgf·cm/cm
                    else:
                        # Simplified Marcus moment factor for 2-way slab
                        alpha = 1.0 / (8.0 * (1.0 + (lx / max(ly, 1.0)) ** 4))
                        m_d_cm = alpha * p_d * (lx ** 2)
                    # Required d for domain 2/3 (rho ~ 0.5%): d >= sqrt(M_d / (0.12 * fcd))
                    d_req = math.sqrt(max(0.0, m_d_cm) / (0.12 * fcd_kgf_cm2))
                    h_flex = d_req + 2.5
                    # Deflection check (ELS)
                    h_defl = (lx / 12.0) if is_cant else (lx / (38.0 if lam <= 2.0 else 28.0))
                    h_try = max(h_min, h_flex, h_defl)
                h_calc = h_try
            h_final = _round_up_step(h_calc, 1.0, h_min)
            sl["h_cm"] = h_final
            slab_reports.append({
                "name": sl["name"],
                "source_name": sl.get("source_name"),
                "lx_cm": lx,
                "ly_cm": ly,
                "area_m2": sl["area_m2"],
                "cantilever": is_cant,
                "fixity_note": "ENGASTAR na viga (671=3) ou laje interna compatível (671=2)" if is_cant else "apoiada",
                "h_cm": h_final,
                "rev_kgf_m2": sl["rev_kgf_m2"],
                "acid_kgf_m2": sl["acid_kgf_m2"],
            })

        # --------------------------------------------------------------
        # B) Pré-dimensionamento de VIGAS (ratio vs frame)
        # --------------------------------------------------------------
        slab_loads = _distribute_slabs_to_beams(fl)

        # Group collinear connected segments into continuous beams!
        # Simple robust grouping: each segment gets a clean beam name V1..Vn (or VB1.. on foundation)
        prefix = "VB" if fl.get("is_foundation") else f"V{(fi + 1) * 100 + 1}"[0]
        beam_reports = []

        # Group collinear chains sharing intermediate pillars
        used_seg = set()
        chains: List[List[Dict[str, Any]]] = []
        adj_seg = collections.defaultdict(list)
        for s in segs:
            adj_seg[s["n1"]].append(s)
            adj_seg[s["n2"]].append(s)

        def seg_dir(s):
            p1, p2 = nodes[s["n1"]], nodes[s["n2"]]
            L = max(1e-6, _dist((p1["x"], p1["y"]), (p2["x"], p2["y"])))
            return ((p2["x"] - p1["x"]) / L, (p2["y"] - p1["y"]) / L)

        for s in segs:
            if s["id"] in used_seg:
                continue
            chain = [s]
            used_seg.add(s["id"])
            u_dir = seg_dir(s)
            # Extend forward from chain[-1].n2
            while True:
                cur_end = chain[-1]["n2"]
                nxt = None
                for cand in adj_seg[cur_end]:
                    if cand["id"] in used_seg:
                        continue
                    c_dir = seg_dir(cand)
                    if abs(u_dir[0] * c_dir[0] + u_dir[1] * c_dir[1]) > 0.96:
                        # Orient cand so cand.n1 == cur_end
                        if cand["n2"] == cur_end:
                            cand["n1"], cand["n2"] = cand["n2"], cand["n1"]
                        nxt = cand
                        break
                if nxt is None:
                    break
                chain.append(nxt)
                used_seg.add(nxt["id"])
            chains.append(chain)

        for ci, chain in enumerate(chains, 1):
            bname = f"VB{ci}" if fl.get("is_foundation") else f"V{(fi + 1) * 100 + ci}"
            spans_m = [s["length_cm"] / 100.0 for s in chain]
            bws = [_round_up_step(max(min_beam_bw_cm, s.get("wall_thickness_cm", 15.0)), 1.0, min_beam_bw_cm) for s in chain]
            bw_beam = max(bws)

            # Initial height estimate from ratio
            h_init = max(
                min_beam_h_cm,
                max((L * 100.0) / max(beam_ratio, 4.0) for L in spans_m),
            )
            h_beam = _round_up_step(h_init, round_h_cm, min_beam_h_cm)

            efforts = None
            if mode == "frame":
                # 2-iteration analytical loop (updates self-weight + EI stiffness!)
                for _it in range(2):
                    q_elu_list, q_els_list, ei_list = [], [], []
                    for s in chain:
                        g_pp = (bw_beam / 100.0) * (h_beam / 100.0) * GAMMA_CONCRETO_KGF_M3
                        g_wall = _beam_wall_linear_load(s)
                        g_sl, q_sl = slab_loads.get(s["id"], (0.0, 0.0))
                        g_tot = g_pp + g_wall + g_sl
                        q_tot = q_sl
                        q_elu_list.append(GAMMA_F * (g_tot + q_tot))
                        q_els_list.append(g_tot + PSI_2_RES * q_tot)
                        I_m4 = ((bw_beam / 100.0) * ((h_beam / 100.0) ** 3)) / 12.0
                        ei_list.append(Ecs_kgf_m2 * I_m4)

                    # Support rotational stiffnesses (pillars give 4*EI_col/H; beam-beam nodes ~ small)
                    chain_nodes = [chain[0]["n1"]] + [s["n2"] for s in chain]
                    I_col_est = (0.15 * (0.30 ** 3)) / 12.0
                    k_col = 4.0 * Ecs_kgf_m2 * I_col_est / max(1.5, pd_cm / 100.0)
                    col_stiff = [k_col if nid in pillar_by_node else 10.0 for nid in chain_nodes]

                    efforts = _solve_2d_frame_chain(spans_m, q_elu_list, q_els_list, ei_list, col_stiff)

                    # NBR 6118 required h for bending (x/d <= 0.45 -> mu_lim = 0.251), shear (Vrd2), deflection (L/250)
                    h_req = min_beam_h_cm
                    for s, ef in zip(chain, efforts):
                        M_d_cm = ef["M_max_d_kgfm"] * 100.0  # kgf·cm
                        d_flex = math.sqrt(max(0.0, M_d_cm) / (0.251 * bw_beam * fcd_kgf_cm2))
                        h_flex = d_flex + 4.5  # cobrimento + estribo + 0.5*phi
                        # Shear crushed strut check: Vrd2 ≈ 0.27 * (1 - fck/250) * fcd * bw * d
                        alpha_v2 = 1.0 - fck_mpa / 250.0
                        d_shear = ef["V_max_d_kgf"] / (0.27 * alpha_v2 * fcd_kgf_cm2 * bw_beam)
                        h_shear = d_shear + 4.5
                        # Deflection check: scale h by (defl/limit)^(1/3)
                        defl_ratio = ef["deflection_els_cm"] / max(ef["deflection_limit_cm"], 0.01)
                        h_defl = h_beam * (defl_ratio ** (1.0 / 3.0)) if defl_ratio > 1.0 else min_beam_h_cm
                        h_req = max(h_req, h_flex, h_shear, h_defl)

                    h_new = _round_up_step(h_req, round_h_cm, min_beam_h_cm)
                    if h_new == h_beam:
                        break
                    h_beam = h_new

                # Accumulate beam support reactions & moments onto pillars!
                for s, ef in zip(chain, efforts):
                    for nid, R_d, M_end in (
                        (s["n1"], ef["R_left_d_kgf"], ef["M_neg_left_kgfm"]),
                        (s["n2"], ef["R_right_d_kgf"], ef["M_neg_right_kgfm"]),
                    ):
                        if nid in pillar_by_node:
                            pn = pillar_by_node[nid]["name"]
                            pillar_N_d_cum[pn] += R_d
                            p1, p2 = nodes[s["n1"]], nodes[s["n2"]]
                            if abs(p2["x"] - p1["x"]) >= abs(p2["y"] - p1["y"]):
                                pillar_M_x_max[pn] = max(pillar_M_x_max[pn], M_end)
                            else:
                                pillar_M_y_max[pn] = max(pillar_M_y_max[pn], M_end)
            else:
                # Ratio mode: still estimate axial reactions on pillars for column sizing
                for s in chain:
                    L_m = s["length_cm"] / 100.0
                    g_pp = (bw_beam / 100.0) * (h_beam / 100.0) * GAMMA_CONCRETO_KGF_M3
                    g_wall = _beam_wall_linear_load(s)
                    g_sl, q_sl = slab_loads.get(s["id"], (0.0, 0.0))
                    R_d = GAMMA_F * (g_pp + g_wall + g_sl + q_sl) * L_m / 2.0
                    for nid in (s["n1"], s["n2"]):
                        if nid in pillar_by_node:
                            pillar_N_d_cum[pillar_by_node[nid]["name"]] += R_d

            for s in chain:
                s["beam_name"] = bname
                s["bw_cm"] = bw_beam
                s["h_cm"] = h_beam

            beam_reports.append({
                "name": bname,
                "bw_cm": bw_beam,
                "h_cm": h_beam,
                "spans_cm": [s["length_cm"] for s in chain],
                "max_span_cm": max(s["length_cm"] for s in chain),
                "wall_loads_kgf_m": [_beam_wall_linear_load(s) for s in chain],
                "efforts": efforts,
            })

        # --------------------------------------------------------------
        # C) Pré-dimensionamento de PILARES (NBR 6118: b >= 14/15, Ac >= 360, b <= h!)
        # --------------------------------------------------------------
        pillar_reports = []
        for p in pillars:
            pn = p["name"]
            # Add pillar self-weight per floor (initial ~ 15x30 * H * 2500 * 1.4)
            pillar_N_d_cum[pn] += GAMMA_F * 0.15 * 0.30 * (pd_cm / 100.0) * GAMMA_CONCRETO_KGF_M3
            N_d = pillar_N_d_cum[pn]
            pos = p["position_type"]
            # Target normalized axial stress nu_lim (lower for corner/edge due to biaxial bending)
            nu_lim = {"interno": 0.55, "borda": 0.45, "canto": 0.38}.get(pos, 0.45)

            if mode == "frame":
                # Account for bending moments M_x, M_y via equivalent axial amplification (1 + 2.5 * e/h)
                M_dom = max(pillar_M_x_max[pn], pillar_M_y_max[pn]) * 100.0  # kgf·cm
                Ac_req = N_d / (nu_lim * fcd_kgf_cm2)
                if N_d > 1.0 and M_dom > 0.0:
                    e1 = M_dom / N_d
                    Ac_req *= min(1.8, 1.0 + 0.02 * e1)
            else:
                Ac_req = N_d / (nu_lim * fcd_kgf_cm2)

            Ac_req = max(360.0, Ac_req)  # NBR 6118:2023 minimum column area = 360 cm²
            b_cm = max(min_pillar_b_cm, 14.0)
            h_cm = _round_up_step(Ac_req / b_cm, 5.0, 30.0)
            # Keep reasonable aspect ratio (h/b <= 3.0 -> increase b if needed)
            while h_cm / b_cm > 3.0:
                b_cm += 5.0
                h_cm = _round_up_step(Ac_req / b_cm, 5.0, b_cm)
            # Enforce NBR 6118 slenderness (lambda <= 90 -> b >= pd / 26 approx)
            b_slend = _round_up_step(pd_cm / 26.0, 1.0, min_pillar_b_cm)
            b_cm = max(b_cm, b_slend)
            if h_cm < b_cm:
                h_cm = b_cm
            assert b_cm <= h_cm, "ERRO L24: b > h!"

            # Rotation: major axis along greatest span (or greatest frame moment!)
            if mode == "frame" and (pillar_M_x_max[pn] > 0 or pillar_M_y_max[pn] > 0):
                major = "X" if pillar_M_x_max[pn] >= pillar_M_y_max[pn] else "Y"
            else:
                major = p["major_axis"]
            rot_deg = 90.0 if major == "X" else 0.0
            nu_actual = float(N_d) / (b_cm * h_cm * fcd_kgf_cm2)
            util_pct = float(round(100.0 * nu_actual / nu_lim, 1))

            p["b_cm"] = float(b_cm)
            p["h_cm"] = float(h_cm)
            p["rot_deg"] = float(rot_deg)
            p["N_d_kgf"] = float(round(float(N_d), 1))
            p["nu"] = float(round(nu_actual, 3))
            p["util_pct"] = util_pct

            pillar_reports.append({
                "name": pn,
                "x": float(p["x"]),
                "y": float(p["y"]),
                "b_cm": float(b_cm),
                "h_cm": float(h_cm),
                "rot_deg": float(rot_deg),
                "position_type": pos,
                "N_d_kgf": float(round(float(N_d), 1)),
                "M_x_d_kgfm": float(round(float(pillar_M_x_max[pn]), 1)),
                "M_y_d_kgfm": float(round(float(pillar_M_y_max[pn]), 1)),
                "nu": float(round(nu_actual, 3)),
                "util_pct": util_pct,
                "low_effort_candidate": bool(util_pct < 15.0),
            })

        floor_reports.append({
            "floor": fl["name"],
            "elevation_cm": fl["elevation_cm"],
            "height_cm": pd_cm,
            "is_foundation": bool(fl.get("is_foundation")),
            "summary": {
                "pillars": len(pillar_reports),
                "beams": len(beam_reports),
                "slabs": len(slab_reports),
                "max_beam_h_cm": max((b["h_cm"] for b in beam_reports), default=0.0),
                "max_pillar_Nd_tf": round(max((p["N_d_kgf"] for p in pillar_reports), default=0.0) / 1000.0, 2),
                "low_effort_pillars": [p["name"] for p in pillar_reports if p["low_effort_candidate"]],
            },
            "pillars": pillar_reports,
            "beams": beam_reports,
            "slabs": slab_reports,
        })

    floor_reports.reverse()  # bottom -> top order for readability
    return {
        "source_type": model.get("source_type"),
        "mode": mode,
        "parameters": {
            "target_span_cm": target_span_cm,
            "beam_ratio": beam_ratio,
            "round_h_cm": round_h_cm,
            "fck_mpa": fck_mpa,
        },
        "floors": floor_reports,
    }


# ==============================================================================
# 4. EXPORTADOR DIRETO PARA .CRQ (0 layers, cabeçalho mínimo validado!)
# ==============================================================================

def export_presized_model_to_crq(model: Dict[str, Any], out_dir: str) -> List[Dict[str, Any]]:
    """
    Exporta cada pavimento do modelo pré-dimensionado como um arquivo .crq válido
    (cabeçalho mínimo 0 layers, encoding latin-1 + CRLF, b <= h garantido em todos pilares).
    """
    os.makedirs(os.path.abspath(out_dir), exist_ok=True)
    generated = []

    def f6(v):
        return f"{float(v):.6f}"

    def emit(pairs, tag, val):
        pairs.append((str(tag), str(val)))

    def emit_consolo(pairs, face_num, width, enabled=0):
        emit(pairs, 5051, "class TElementoConsolo")
        emit(pairs, 5060, face_num); emit(pairs, 5061, enabled); emit(pairs, 5075, 1)
        emit(pairs, 5062, f6(width)); emit(pairs, 5063, f6(20.0)); emit(pairs, 5072, f6(40.0))
        emit(pairs, 5064, f6(20.0)); emit(pairs, 5065, f6(0.0))
        emit(pairs, 5069, 1); emit(pairs, 5070, 1); emit(pairs, 5071, 1)
        emit(pairs, 5067, 2); emit(pairs, 5068, f6(0.0))
        emit(pairs, 5066, 0); emit(pairs, 5073, 0); emit(pairs, 5074, 0)
        emit(pairs, 5051, "END")

    for fi, fl in enumerate(model["floors"]):
        ep, vp = [], []
        eid = 0
        node_to_eid: Dict[int, int] = {}
        node_dims: Dict[int, Tuple[float, float]] = {}  # (wx_plan, hy_plan)
        pillar_by_node = {p["node_id"]: p for p in fl.get("pillars") or []}
        is_fund_floor = bool(fl.get("is_foundation"))

        # Emit all nodes (either ElPilarFundacao / ElementoPilar or ElementoNo)
        used_node_ids = set(pillar_by_node.keys())
        for s in fl["segments"]:
            used_node_ids.add(s["n1"])
            used_node_ids.add(s["n2"])

        for nd in fl["nodes"]:
            if nd["id"] not in used_node_ids:
                continue
            eid += 1
            node_to_eid[nd["id"]] = eid
            if nd["id"] in pillar_by_node:
                p = pillar_by_node[nd["id"]]
                b, h = float(p["b_cm"]), float(p["h_cm"])
                assert b <= h, f"ERRO L24 no pilar {p['name']}: b={b} > h={h}"
                rot_rad = math.radians(float(p.get("rot_deg", 0.0)))
                wx = h if abs(p.get("rot_deg", 0.0) - 90.0) < 1.0 else b
                hy = b if abs(p.get("rot_deg", 0.0) - 90.0) < 1.0 else h
                node_dims[nd["id"]] = (wx, hy)

                emit(ep, 0, "ElPilarFundacao" if is_fund_floor else "ElementoPilar")
                emit(ep, 3, eid); emit(ep, 240, "CR-Pilares"); emit(ep, 246, "CR-Textos dos elementos")
                emit(ep, 100, f6(nd["x"])); emit(ep, 101, f6(nd["y"]))
                emit(ep, 5050, "class TConjuntoElemConsolo")
                emit_consolo(ep, 1, h, 0); emit_consolo(ep, 2, b, 0)
                emit_consolo(ep, 3, h, 0); emit_consolo(ep, 4, b, 0)
                emit(ep, 5050, "END")
                emit(ep, 610, p["name"]); emit(ep, 626, 0)
                emit(ep, 620, f6(b)); emit(ep, 621, f6(0.0))
                emit(ep, 622, f6(b)); emit(ep, 623, f6(0.0))
                emit(ep, 624, f6(0.0)); emit(ep, 625, f6(h))
                emit(ep, 607, "1.570796"); emit(ep, 612, f6(rot_rad))
                emit(ep, 619, 1); emit(ep, 527, 0); emit(ep, 613, 0); emit(ep, 6800, 5)
                emit(ep, 104, "0.052950"); emit(ep, 105, "0.052950")
                emit(ep, 614, 0); emit(ep, 615, 0); emit(ep, 617, f6(0.0)); emit(ep, 618, 0)
                emit(ep, 627, 2 if is_fund_floor else 0)
                emit(ep, 777, 0); emit(ep, 781, 0); emit(ep, 770, 0); emit(ep, 782, 1)
                emit(ep, 261, "0.211800"); emit(ep, 250, "Arial"); emit(ep, 251, 0); emit(ep, 775, 1)
                if is_fund_floor:
                    emit(ep, 630, 0); emit(ep, 5180, 0); emit(ep, 631, f6(112.0)); emit(ep, 5183, 0)
                    emit(ep, 5182, f6(0.0)); emit(ep, 5097, f6(130.0)); emit(ep, 5181, f6(100.0))
                    emit(ep, 634, 0); emit(ep, 636, 0); emit(ep, 638, 1); emit(ep, 637, 0)
                    emit(ep, 639, f6(60.0)); emit(ep, 629, f6(360.0)); emit(ep, 648, f6(360.0))
                    emit(ep, 628, f6(500.0)); emit(ep, 6100, f6(100.0)); emit(ep, 6101, 1)
                    for t in (5284, 5285, 5286, 5287):
                        emit(ep, t, f6(0.0))
                    emit(ep, 800, 0); emit(ep, 801, f6(500.0)); emit(ep, 802, f6(2.0))
                    emit(ep, 803, f6(0.3)); emit(ep, 804, f6(0.6))
                    for td, tk, val in [(750, 756, 1), (751, 757, 1), (752, 758, 1), (753, 759, 0), (754, 760, 0), (755, 761, 0)]:
                        emit(ep, td, val); emit(ep, tk, f6(0.0))
                    emit(ep, 633, 0)
                    emit(ep, 4800, "C25"); emit(ep, 4801, 1); emit(ep, 4802, 1)
                    emit(ep, 4803, f6(25.0)); emit(ep, 4804, f6(25.0))
                    emit(ep, 4805, f6(0.0)); emit(ep, 4806, f6(0.0))
                    emit(ep, 4807, f6(10000.0)); emit(ep, 4808, f6(0.0)); emit(ep, 4809, 0)
                    emit(ep, 4810, f6(3000.0)); emit(ep, 4811, f6(50000.0))
                    emit(ep, 4812, "Concreto"); emit(ep, 4813, "C-20")
                    emit(ep, 5096, 0); emit(ep, 5280, 0); emit(ep, 5290, 0)
            else:
                node_dims[nd["id"]] = (0.0, 0.0)
                emit(ep, 0, "ElementoNo"); emit(ep, 3, eid); emit(ep, 240, "CR-Vigas")
                emit(ep, 100, f6(nd["x"])); emit(ep, 101, f6(nd["y"]))
                emit(ep, 5050, "class TConjuntoElemConsolo")
                emit_consolo(ep, 2, 15.0, 1); emit_consolo(ep, 4, 15.0, 1)
                emit(ep, 5050, "END")

        # Emit beams (ElementoTrecho + ElementoViga grouped by beam_name)
        viga_trechos = collections.defaultdict(list)
        nodes = fl["nodes"]
        for s in fl["segments"]:
            n1, n2 = nodes[s["n1"]], nodes[s["n2"]]
            ux, uy = n2["x"] - n1["x"], n2["y"] - n1["y"]
            L = max(1e-6, math.hypot(ux, uy))
            ux, uy = ux / L, uy / L
            wx1, hy1 = node_dims[s["n1"]]
            wx2, hy2 = node_dims[s["n2"]]
            off1 = min(L * 0.25, (abs(ux) * wx1 + abs(uy) * hy1) / 2.0)
            off2 = min(L * 0.25, (abs(ux) * wx2 + abs(uy) * hy2) / 2.0)
            dx1, dy1 = ux * off1, uy * off1
            dx2, dy2 = -ux * off2, -uy * off2
            sx, sy = n1["x"] + dx1, n1["y"] + dy1
            ex, ey = n2["x"] + dx2, n2["y"] + dy2

            eid += 1
            tid = eid
            bw = float(s.get("bw_cm", 15.0))
            h = float(s.get("h_cm", 30.0))
            emit(ep, 0, "ElementoTrecho"); emit(ep, 3, tid)
            emit(ep, 240, "CR-Vigas"); emit(ep, 246, "CR-Textos dos elementos")
            emit(ep, 100, f6(0.0)); emit(ep, 101, f6(0.0))
            emit(ep, 521, node_to_eid[s["n1"]]); emit(ep, 522, node_to_eid[s["n2"]])
            emit(ep, 640, 0); emit(ep, 641, 2); emit(ep, 642, 2)
            if s.get("has_wall") and float(s.get("wall_height_cm", 0.0)) > 10.0:
                eid += 1
                wid = eid
                wh = float(s.get("wall_height_cm", 270.0))
                wt = float(s.get("wall_thickness_cm", 15.0))
                gamma_m3 = float(s.get("wall_gamma_kgf_m3", DEFAULT_WALL_GAMMA_KGF_M3))
                span_net = math.hypot(ex - sx, ey - sy)
                valid_ops = []
                used_area = 0.0
                for op in s.get("openings") or []:
                    ow = float(op.get("width_cm", 0.0))
                    oh = float(op.get("height_cm", 0.0))
                    if ow > 5.0 and oh > 5.0 and used_area + ow * oh < span_net * wh * 0.85:
                        valid_ops.append((ow, oh))
                        used_area += ow * oh
                emit(ep, 520, "Parede")
                emit(ep, 0, "ElementoParede"); emit(ep, 3, wid); emit(ep, 240, "CR-Vigas")
                emit(ep, 100, f6(sx)); emit(ep, 101, f6(sy))
                emit(ep, 102, f6(ex)); emit(ep, 103, f6(ey))
                emit(ep, 700, f6(wh)); emit(ep, 701, f6(wt)); emit(ep, 702, f6(gamma_m3 / 1_000_000.0))
                emit(ep, 260, 4); emit(ep, 261, "0.211800"); emit(ep, 250, "Arial"); emit(ep, 251, 0)
                emit(ep, 4914, 0)
                for ow, oh in valid_ops:
                    emit(ep, 520, "Abertura"); emit(ep, 690, f6(ow)); emit(ep, 691, f6(oh)); emit(ep, 520, "End Abertura")
                emit(ep, 7, "END Parede")
            emit(ep, 643, f6(0.0))
            emit(ep, 644, f6(dx1)); emit(ep, 645, f6(dy1))
            emit(ep, 646, f6(dx2)); emit(ep, 647, f6(dy2))
            emit(ep, 5470, 0); emit(ep, 626, 0)
            for t in (620, 621, 622, 623):
                emit(ep, t, f6(0.0))
            emit(ep, 624, f6(bw)); emit(ep, 625, f6(h)); emit(ep, 607, "1.570796")
            emit(ep, 655, 0); emit(ep, 652, f6(0.0)); emit(ep, 653, f6(0.0))
            emit(ep, 654, 0); emit(ep, 656, 0)
            emit(ep, 805, f6(0.25 if s["n1"] in pillar_by_node else 0.0))
            emit(ep, 806, f6(0.25 if s["n2"] in pillar_by_node else 0.0))
            emit(ep, 807, 0); emit(ep, 808, 0)
            for ext_t in (5133, 5134):
                emit(ep, ext_t, "class TExtremidadeTrecho")
                emit(ep, 5130, 0); emit(ep, 5131, f6(0.0)); emit(ep, 5132, 1)
                emit(ep, ext_t, "END")
            emit(ep, 261, "0.211800"); emit(ep, 250, "Arial"); emit(ep, 251, 0)
            emit(ep, 816, 0); emit(ep, 817, 1); emit(ep, 818, "0.003000"); emit(ep, 819, "0.150000")
            emit(ep, 824, f6(0.0)); emit(ep, 825, f6(0.0)); emit(ep, 6060, f6(0.0)); emit(ep, 6062, 1)
            viga_trechos[s.get("beam_name", f"V{tid}")].append(tid)

        for vname, tids in viga_trechos.items():
            emit(vp, 0, "ElementoViga"); emit(vp, 660, vname); emit(vp, 661, 0)
            emit(vp, 662, 2 if is_fund_floor else 0); emit(vp, 663, 1)
            emit(vp, 5401, 0); emit(vp, 842, 1); emit(vp, 6301, -1)
            emit(vp, 658, 0); emit(vp, 649, 0); emit(vp, 657, f6(30.0))
            emit(vp, 5400, "337000003727550702683655951914398384128.000000")
            for tid in tids:
                emit(vp, 523, tid)
            emit(vp, 6570, 0)

        out = [
            "CRQ",
            "0", "SECTION", "2", "HEADER",
            "10", "AltoQi Eberick",
            "16", "3", "11", "19.000000", "12", "313",
            "19", "0", "17", "0", "18", "pt-BR",
            "13", "", "14", "1",
            "7", "ENDSEC",
            "0", "SECTION", "2", "TABLES",
            "0", "TABLE", "2", "LAYER", "411", "0", "8", "0", "7", "ENDTAB",
            "0", "TABLE", "2", "TRELIÇAS", "207", "0", "8", "0", "7", "ENDTAB",
            "7", "ENDSEC",
            "0", "TABLE", "2", "DIMENSION CONFIG", "8", "9",
            "1350", "0.200000", "1351", "0.100000", "1352", "0.100000",
            "1353", "0", "1354", "0.100000", "1357", "1", "1358", "0",
            "1355", "1", "1356", "0.100000",
            "7", "ENDTAB",
            "0", "SECTION", "2", "ENTITIES", "8", str(eid),
        ]
        for k, v in ep:
            out += [k, v]
        out += [
            "7", "ENDSEC",
            "0", "SECTION", "2", "DADOS_BASE",
            "20", "", "4505", str(uuid.uuid4()).upper(),
            "26", "0", "22", "0.020000", "23", "5", "27", "1020", "24", "0", "25", "1",
            "7", "ENDSEC",
            "0", "SECTION", "2", "VIGAS", "8", str(len(viga_trechos)),
        ]
        for k, v in vp:
            out += [k, v]
        out += [
            "7", "ENDSEC",
            "0", "SECTION", "2", "PAREDES", "8", "0", "7", "ENDSEC",
            "0", "SECTION", "2", "FUNDACOESASSOCIADAS", "7", "ENDSEC",
            "0", "SECTION", "2", "PAREDESALVENARIA", "8", "0", "7", "ENDSEC",
            "7", "EOF",
        ]
        slug = "".join(c if c.isalnum() else "_" for c in fl["name"]).strip("_") or f"pav_{fi + 1}"
        out_path = os.path.join(os.path.abspath(out_dir), f"{fi + 1:02d}_{slug}.crq")
        with open(out_path, "w", encoding="latin-1", newline="") as f:
            f.write("\r\n".join(out) + "\r\n")
        generated.append({
            "floor": fl["name"],
            "crq_path": out_path,
            "entities": eid,
            "vigas": len(viga_trechos),
            "pillars": len(pillar_by_node),
        })

    return generated
