# -*- coding: utf-8 -*-
"""
Auditoria geométrica de apoios de vigas em pilares e fundações ("nós grandes") no Eberick.

No AltoQi Eberick, pilares e fundações funcionam como "nós grandes" (definidos pela sua
seção transversal real em planta), enquanto vigas são modeladas como barras ao longo do
seu **eixo** central. Uma viga só se apoia diretamente em um pilar/fundação se o seu eixo
interceptar ou terminar sobre/dentro da seção transversal do pilar.

Quando o eixo de uma viga fica minimamente deslocado para fora da face do pilar (ex.: 2–15 cm),
a viga acaba se apoiando em outra viga ortogonal, criando um mini-trecho ("stub") muito curto
entre o encontro das vigas e a face do pilar — o que gera concentrações severas de cisalhamento
e erros de dimensionamento (ex.: esmagamento de biela ou cortante excessivo).

Este módulo funciona **100% offline sobre arquivos `.crq`** ou **ao vivo sobre qualquer
pavimento/subnível aberto no Eberick**.
"""

import math
import os
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from eberick_agent.core.crq_parser import parse_crq_elements


def _point_to_pillar_clearance(
    px: float,
    py: float,
    cx: float,
    cy: float,
    b_cm: float,
    h_cm: float,
    ang_deg: float,
    secao_tipo: str = "retangular",
) -> Tuple[bool, float, Tuple[float, float]]:
    """
    Calcula se o ponto `(px, py)` (extremidade do eixo de uma viga) está dentro/na borda
    da seção do pilar centrado em `(cx, cy)` com dimensões `b_cm` (ao longo de X para ang=0°)
    e `h_cm` (ao longo de Y para ang=0°), rotacionado `ang_deg` no sentido anti-horário.

    Retorna:
      - `inside_or_on`: True se o ponto está dentro ou na face (tolerância 0.25 cm)
      - `clearance_cm`: distância mínima até a face do pilar (0.0 se dentro/na borda)
      - `suggested_shift_xy`: deslocamento `(dx, dy)` em cm para levar `(px, py)` até a face do pilar
    """
    dx = px - cx
    dy = py - cy

    if (secao_tipo or "").lower() == "circular":
        r = max(b_cm, h_cm) / 2.0
        dist = math.hypot(dx, dy)
        if dist <= r + 0.25:
            return True, 0.0, (0.0, 0.0)
        clearance = dist - r
        ux, uy = dx / dist, dy / dist
        # Shift point inward toward pillar boundary
        return False, round(clearance, 2), (round(-ux * clearance, 2), round(-uy * clearance, 2))

    # Transform (dx, dy) into pillar local coordinates (u along b/X, v along h/Y at ang=0°)
    rad = math.radians(ang_deg or 0.0)
    ca, sa = math.cos(rad), math.sin(rad)
    u = dx * ca + dy * sa
    v = -dx * sa + dy * ca

    hb = max(b_cm, 1.0) / 2.0
    hh = max(h_cm, 1.0) / 2.0

    # Clamp (u, v) to rectangle [-hb, hb] x [-hh, hh]
    cu = max(-hb, min(hb, u))
    cv = max(-hh, min(hh, v))
    du = cu - u
    dv = cv - v
    dist = math.hypot(du, dv)
    if dist <= 0.25:
        return True, 0.0, (0.0, 0.0)

    # Rotate local shift (du, dv) back to global (X, Y)
    shift_x = du * ca - dv * sa
    shift_y = du * sa + dv * ca
    return False, round(dist, 2), (round(shift_x, 2), round(shift_y, 2))


def _point_to_segment_distance(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    if l2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / l2))
    return math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))


def audit_beam_supports(
    drv=None,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    crq_path: Optional[str] = None,
    short_span_cm: float = 35.0,
    near_miss_cm: float = 30.0,
) -> Dict[str, Any]:
    """
    Audita geometricamente todos os apoios de vigas em um croqui (`.crq` offline ou pavimento
    ao vivo no Eberick), verificando:
      1. `quase_apoio_em_pilar`: extremidade do eixo de uma viga que cai fora da seção de um
         pilar/fundação próximo (distância <= `near_miss_cm`), apoiando-se em outra viga em vez
         do pilar (gera mini-trecho de alto cisalhamento).
      2. `trecho_curto_apoio`: trecho curto (`<= short_span_cm`) em uma viga ligando um nó
         viga-viga `(no)` a um pilar/fundação (efeito clássico de viga desalinhada).
      3. `apoios_diretos_em_pilar`: confirmação dos apoios válidos onde o eixo intercepta a
         seção (inclusive na quina/face do pilar, o que é válido no Eberick).
    """
    tmp_crq = None
    try:
        if crq_path:
            use_crq = os.path.abspath(crq_path)
            fl_lbl = floor_name or os.path.splitext(os.path.basename(use_crq))[0]
        else:
            if drv is None or not floor_name:
                raise ValueError("Informe `crq_path` (offline) ou `drv` + `floor_name` (ao vivo).")
            fd, tmp_crq = tempfile.mkstemp(prefix="eberick_sup_", suffix=".crq")
            os.close(fd)
            drv.export_croqui(floor_name, tmp_crq, sublevel=sublevel, apply=True)
            use_crq = tmp_crq
            fl_lbl = floor_name

        parsed = parse_crq_elements(use_crq, floor_name=fl_lbl, sublevel=sublevel)
    finally:
        if tmp_crq and os.path.exists(tmp_crq):
            try:
                os.remove(tmp_crq)
            except Exception:
                pass

    elements = parsed.get("elements") or []
    pillars = [e for e in elements if e.get("tipo") in ("pilar", "pilar_fundacao")]
    beams = [e for e in elements if e.get("tipo") == "viga"]

    # Flatten all beam spans for cross-beam support detection
    all_spans: List[Dict[str, Any]] = []
    for b in beams:
        bname = b["nome"]
        bw = (b.get("geometria") or {}).get("bw_cm")
        bh = (b.get("geometria") or {}).get("h_cm")
        for tr in (b.get("geometria") or {}).get("trechos") or []:
            all_spans.append({
                "viga": bname,
                "bw_cm": bw,
                "h_cm": bh,
                "trecho_id": tr.get("trecho_id"),
                "de": tr.get("de"),
                "para": tr.get("para"),
                "inicio_cm": tr.get("inicio_cm"),
                "fim_cm": tr.get("fim_cm"),
                "comprimento_cm": tr.get("comprimento_cm"),
            })

    pillar_names = {p["nome"] for p in pillars}
    near_misses: List[Dict[str, Any]] = []
    short_stubs: List[Dict[str, Any]] = []
    direct_pillar_supports = 0
    edge_or_corner_supports: List[Dict[str, Any]] = []

    for sp in all_spans:
        bname = sp["viga"]
        comp = float(sp.get("comprimento_cm") or 0.0)
        de_lbl = sp.get("de") or "(no)"
        para_lbl = sp.get("para") or "(no)"

        # Check short stub span between a beam-on-beam node and a pillar!
        if 0.0 < comp <= short_span_cm:
            one_is_node = (de_lbl == "(no)") != (para_lbl == "(no)")
            one_is_pillar = (de_lbl in pillar_names) or (para_lbl in pillar_names)
            if one_is_node and one_is_pillar:
                short_stubs.append({
                    "severidade": "ALTA",
                    "tipo_alerta": "trecho_curto_apoio",
                    "viga": bname,
                    "trecho_id": sp["trecho_id"],
                    "de": de_lbl,
                    "para": para_lbl,
                    "comprimento_cm": comp,
                    "secao_cm": f"{sp.get('bw_cm')}x{sp.get('h_cm')}",
                    "mensagem": (
                        f"Trecho muito curto ({comp:.1f} cm) na viga {bname} entre '{de_lbl}' e '{para_lbl}'. "
                        f"Provável viga ortogonal apoiada ligeiramente fora do pilar, gerando alto cisalhamento."
                    ),
                })

        # Evaluate both endpoints of this span
        for end_tag, end_lbl, pt in (("inicio", de_lbl, sp["inicio_cm"]), ("fim", para_lbl, sp["fim_cm"])):
            if not pt or len(pt) < 2:
                continue
            px, py = float(pt[0]), float(pt[1])

            if end_lbl in pillar_names:
                direct_pillar_supports += 1
                # Also record whether it hits off-center (face/corner) — valid in Eberick!
                p_obj = next((p for p in pillars if p["nome"] == end_lbl), None)
                if p_obj:
                    pg = p_obj["geometria"]
                    dist_center = math.hypot(px - pg["x_cm"], py - pg["y_cm"])
                    if dist_center > 2.0:
                        edge_or_corner_supports.append({
                            "viga": bname,
                            "trecho_id": sp["trecho_id"],
                            "extremidade": end_tag,
                            "pilar": end_lbl,
                            "ponto_eixo_cm": [px, py],
                            "centro_pilar_cm": [pg["x_cm"], pg["y_cm"]],
                            "excentricidade_cm": round(dist_center, 2),
                            "status": "OK (eixo sobre a seção/quina do pilar)",
                        })
                continue

            # Endpoint is NOT attached directly to a pillar — check nearest pillar boundary!
            best_p = None
            best_clear = float("inf")
            best_shift = (0.0, 0.0)
            best_inside = False
            for p_obj in pillars:
                pg = p_obj["geometria"]
                inside, clear, shift = _point_to_pillar_clearance(
                    px,
                    py,
                    pg["x_cm"],
                    pg["y_cm"],
                    pg.get("b_cm") or 15.0,
                    pg.get("h_cm") or 30.0,
                    pg.get("angulo_graus") or 0.0,
                    pg.get("secao_tipo") or "retangular",
                )
                if clear < best_clear:
                    best_clear = clear
                    best_p = p_obj
                    best_shift = shift
                    best_inside = inside

            if best_p is not None and not best_inside and 0.0 < best_clear <= near_miss_cm:
                # Identify which other beam(s) this endpoint landed on!
                supporting_beams = sorted({
                    other["viga"]
                    for other in all_spans
                    if other["viga"] != bname
                    and other.get("inicio_cm")
                    and other.get("fim_cm")
                    and _point_to_segment_distance(
                        px,
                        py,
                        other["inicio_cm"][0],
                        other["inicio_cm"][1],
                        other["fim_cm"][0],
                        other["fim_cm"][1],
                    )
                    <= 1.0
                })
                pg = best_p["geometria"]
                near_misses.append({
                    "severidade": "ALTA" if best_clear <= 15.0 else "MEDIA",
                    "tipo_alerta": "quase_apoio_em_pilar",
                    "viga": bname,
                    "trecho_id": sp["trecho_id"],
                    "extremidade": end_tag,
                    "ponto_eixo_cm": [px, py],
                    "apoiada_na_viga": supporting_beams or None,
                    "pilar_proximo": best_p["nome"],
                    "pilar_secao_cm": f"{pg.get('b_cm')}x{pg.get('h_cm')}",
                    "pilar_centro_cm": [pg["x_cm"], pg["y_cm"]],
                    "distancia_borda_pilar_cm": best_clear,
                    "deslocamento_sugerido_cm": [best_shift[0], best_shift[1]],
                    "mensagem": (
                        f"Eixo da viga {bname} ({end_tag} em {px:.1f},{py:.1f}) ficou a {best_clear:.1f} cm "
                        f"fora da face do pilar {best_p['nome']}"
                        + (f", apoiando-se em {'/'.join(supporting_beams)}" if supporting_beams else "")
                        + f". Desloque o eixo em ({best_shift[0]:+.1f}, {best_shift[1]:+.1f}) cm ou amplie a seção de {best_p['nome']} "
                        f"para apoiar diretamente no pilar e evitar trecho curto de alto cisalhamento."
                    ),
                })

    return {
        "pavimento": fl_lbl,
        "subnivel": sublevel,
        "total_pilares": len(pillars),
        "total_vigas": len(beams),
        "total_trechos": len(all_spans),
        "apoios_diretos_em_pilar": direct_pillar_supports,
        "apoios_em_face_ou_quina_ok": len(edge_or_corner_supports),
        "quase_apoios_fora_do_pilar": len(near_misses),
        "trechos_curtos_de_apoio": len(short_stubs),
        "status": "OK" if (not near_misses and not short_stubs) else "ATENCAO",
        "alertas_quase_apoio": near_misses,
        "alertas_trecho_curto": short_stubs,
        "apoios_face_quina_detalhes": edge_or_corner_supports[:20],
        "parametros": {
            "short_span_cm": short_span_cm,
            "near_miss_cm": near_miss_cm,
        },
    }

