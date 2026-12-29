# -*- coding: utf-8 -*-
"""
Gera um arquivo .crq 100% sintético (sem dados de clientes) demonstrando todos os
elementos estruturais mais comuns do AltoQi Eberick:
  - Pilar de fundação (bloco)       : P1
  - Fundação direta em bloco        : B1 (bloco explícito sobre 1 estaca)
  - Fundação direta em sapata       : S1 (sapata explícita com colarinho)
  - Pilares comuns                  : P2, P3, P4, P5, P6 (incluindo rotacionados 90°)
  - Nós de bordo livre              : N1, N2
  - Vigas contínuas + parede/janela + carga extra Q : V1..V6
  - Barras de contorno (espessura 0): 3 barras fechando o balanço
  - Laje maciça                     : L1 (engastada com o balanço L4)
  - Laje treliçada 1D               : L2
  - Laje pré-moldada                : L3
  - Laje maciça em balanço          : L4 (3 bordos livres + engaste na laje interna L1)
"""
import math
import os
import uuid

OUT_CRQ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exemplo_completo_sintetico.crq")


def build_minimal_header():
    return [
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
    ]


def f6(v):
    return f"{float(v):.6f}"


def emit(pairs, tag, val):
    pairs.append((str(tag), str(val)))


def pilar_dims(wx, hy):
    if wx > hy:
        return hy, wx, 1.570796
    return wx, hy, 0.0


def emit_consolo(pairs, face_num, width, enabled=0):
    emit(pairs, 5051, "class TElementoConsolo")
    emit(pairs, 5060, face_num); emit(pairs, 5061, enabled); emit(pairs, 5075, 1)
    emit(pairs, 5062, f6(width)); emit(pairs, 5063, f6(20.0)); emit(pairs, 5072, f6(40.0))
    emit(pairs, 5064, f6(20.0)); emit(pairs, 5065, f6(0.0))
    emit(pairs, 5069, 1); emit(pairs, 5070, 1); emit(pairs, 5071, 1)
    emit(pairs, 5067, 2); emit(pairs, 5068, f6(0.0))
    emit(pairs, 5066, 0); emit(pairs, 5073, 0); emit(pairs, 5074, 0)
    emit(pairs, 5051, "END")


def emit_pilar_or_fund(pairs, eid, name, xc, yc, wx, hy, kind="pilar", amb=0):
    """
    kind:
      - 'pilar'        : ElementoPilar comum
      - 'pilar_fund'   : ElPilarFundacao (Pilar de Fundação — Bloco)
      - 'bloco_direto' : ElPilarFundacao (Fundação direta — Bloco explícito 1 estaca)
      - 'sapata_direta': ElPilarFundacao (Fundação direta — Sapata explícita com colarinho)
    """
    b, h, rot = pilar_dims(wx, hy)
    assert b <= h, f"ERRO L24 em {name}: b={b} > h={h}"
    is_fund = kind != "pilar"
    emit(pairs, 0, "ElPilarFundacao" if is_fund else "ElementoPilar")
    emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Pilares"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(xc)); emit(pairs, 101, f6(yc))
    emit(pairs, 5050, "class TConjuntoElemConsolo")
    emit_consolo(pairs, 1, h, 0); emit_consolo(pairs, 2, b, 0)
    emit_consolo(pairs, 3, h, 0); emit_consolo(pairs, 4, b, 0)
    emit(pairs, 5050, "END")
    emit(pairs, 610, name); emit(pairs, 626, 0)
    emit(pairs, 620, f6(b)); emit(pairs, 621, f6(0.0))
    emit(pairs, 622, f6(b)); emit(pairs, 623, f6(0.0))
    emit(pairs, 624, f6(0.0)); emit(pairs, 625, f6(h))
    emit(pairs, 607, "1.570796"); emit(pairs, 612, f6(rot))
    emit(pairs, 619, 1); emit(pairs, 527, 0); emit(pairs, 613, 0); emit(pairs, 6800, 5)
    emit(pairs, 104, "0.052950"); emit(pairs, 105, "0.052950")
    emit(pairs, 614, 0); emit(pairs, 615, 0); emit(pairs, 617, f6(0.0)); emit(pairs, 618, 0)
    emit(pairs, 627, 2 if is_fund else amb)
    emit(pairs, 777, 0); emit(pairs, 781, 0); emit(pairs, 770, 0); emit(pairs, 782, 1)
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0); emit(pairs, 775, 1)

    if not is_fund:
        return

    t630 = 1 if kind == "sapata_direta" else 0
    t5183 = 2 if kind in ("bloco_direto", "sapata_direta") else 0
    t5280 = 1 if kind == "bloco_direto" else 0
    t5290 = 1 if kind == "sapata_direta" else 0
    df = 45.0 if kind == "sapata_direta" else (100.0 if kind == "bloco_direto" else 130.0)
    hb = 45.0 if kind == "sapata_direta" else (60.0 if kind == "bloco_direto" else 112.0)

    emit(pairs, 630, t630); emit(pairs, 5180, 0); emit(pairs, 631, f6(hb)); emit(pairs, 5183, t5183)
    emit(pairs, 5182, f6(0.0)); emit(pairs, 5097, f6(df)); emit(pairs, 5181, f6(100.0))
    emit(pairs, 634, 0); emit(pairs, 636, 0); emit(pairs, 638, 1); emit(pairs, 637, 0)
    emit(pairs, 639, f6(60.0)); emit(pairs, 629, f6(360.0)); emit(pairs, 648, f6(360.0))
    emit(pairs, 628, f6(500.0)); emit(pairs, 6100, f6(100.0)); emit(pairs, 6101, 1)
    for t in (5284, 5285, 5286, 5287):
        emit(pairs, t, f6(0.0))
    emit(pairs, 800, 0); emit(pairs, 801, f6(500.0)); emit(pairs, 802, f6(2.0))
    emit(pairs, 803, f6(0.3)); emit(pairs, 804, f6(0.6))
    for td, tk, val in [(750, 756, 1), (751, 757, 1), (752, 758, 1), (753, 759, 0), (754, 760, 0), (755, 761, 0)]:
        emit(pairs, td, val); emit(pairs, tk, f6(0.0))
    emit(pairs, 633, 0)
    emit(pairs, 4800, "C25"); emit(pairs, 4801, 1); emit(pairs, 4802, 1)
    emit(pairs, 4803, f6(25.0)); emit(pairs, 4804, f6(25.0))
    emit(pairs, 4805, f6(0.0)); emit(pairs, 4806, f6(0.0))
    emit(pairs, 4807, f6(10000.0)); emit(pairs, 4808, f6(0.0)); emit(pairs, 4809, 0)
    emit(pairs, 4810, f6(3000.0)); emit(pairs, 4811, f6(50000.0))
    emit(pairs, 4812, "Concreto"); emit(pairs, 4813, "C-20")
    emit(pairs, 5096, 0)
    emit(pairs, 5280, t5280)
    if t5280 == 1:
        emit(pairs, 5281, f6(0.0)); emit(pairs, 5282, f6(0.0)); emit(pairs, 5283, f6(60.0))
    emit(pairs, 5290, t5290)
    if t5290 == 1:
        emit(pairs, 5291, f6(80.0)); emit(pairs, 5292, f6(100.0)); emit(pairs, 5293, f6(45.0))
        emit(pairs, 5294, 1); emit(pairs, 5295, f6(30.0))
        emit(pairs, 5296, f6(20.0)); emit(pairs, 5297, f6(30.0))
        emit(pairs, 5298, f6(0.0)); emit(pairs, 5299, f6(0.0))
        emit(pairs, 5288, 0); emit(pairs, 5289, 4)


def emit_no(pairs, eid, xc, yc):
    emit(pairs, 0, "ElementoNo"); emit(pairs, 3, eid); emit(pairs, 240, "CR-Vigas")
    emit(pairs, 100, f6(xc)); emit(pairs, 101, f6(yc))
    emit(pairs, 5050, "class TConjuntoElemConsolo")
    emit_consolo(pairs, 2, 15.0, 1); emit_consolo(pairs, 4, 15.0, 1)
    emit(pairs, 5050, "END")


def emit_trecho(pairs, eid, id1, id2, bw, h, sx, sy, ex, ey, dx1, dy1, dx2, dy2,
                wall=None, extra_loads=None, vinc1=2, vinc2=2, red1=0.25, red2=0.25):
    assert bw > 0 and h > 0
    emit(pairs, 0, "ElementoTrecho"); emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Vigas"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(0.0)); emit(pairs, 101, f6(0.0))
    for grp, q_m in (extra_loads or []):
        emit(pairs, 762, grp); emit(pairs, 763, f6(q_m / 100.0))
    emit(pairs, 521, id1); emit(pairs, 522, id2)
    emit(pairs, 640, 0); emit(pairs, 641, vinc1); emit(pairs, 642, vinc2)
    if wall is not None:
        wid, wh, wt, gamma_m3, openings = wall
        span = math.hypot(ex - sx, ey - sy)
        assert sum(ow * oh for ow, oh in openings) < span * wh
        emit(pairs, 520, "Parede")
        emit(pairs, 0, "ElementoParede"); emit(pairs, 3, wid); emit(pairs, 240, "CR-Vigas")
        emit(pairs, 100, f6(sx)); emit(pairs, 101, f6(sy))
        emit(pairs, 102, f6(ex)); emit(pairs, 103, f6(ey))
        emit(pairs, 700, f6(wh)); emit(pairs, 701, f6(wt)); emit(pairs, 702, f6(gamma_m3 / 1_000_000.0))
        emit(pairs, 260, 4); emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0)
        emit(pairs, 4914, 0)
        for ow, oh in openings:
            emit(pairs, 520, "Abertura"); emit(pairs, 690, f6(ow)); emit(pairs, 691, f6(oh)); emit(pairs, 520, "End Abertura")
        emit(pairs, 7, "END Parede")
    emit(pairs, 643, f6(0.0))
    emit(pairs, 644, f6(dx1)); emit(pairs, 645, f6(dy1))
    emit(pairs, 646, f6(dx2)); emit(pairs, 647, f6(dy2))
    emit(pairs, 5470, 0); emit(pairs, 626, 0)
    for t in (620, 621, 622, 623):
        emit(pairs, t, f6(0.0))
    emit(pairs, 624, f6(bw)); emit(pairs, 625, f6(h)); emit(pairs, 607, "1.570796")
    emit(pairs, 655, 0); emit(pairs, 652, f6(0.0)); emit(pairs, 653, f6(0.0))
    emit(pairs, 654, 0); emit(pairs, 656, 0)
    emit(pairs, 805, f6(red1)); emit(pairs, 806, f6(red2)); emit(pairs, 807, 0); emit(pairs, 808, 0)
    for ext_t in (5133, 5134):
        emit(pairs, ext_t, "class TExtremidadeTrecho")
        emit(pairs, 5130, 0); emit(pairs, 5131, f6(0.0)); emit(pairs, 5132, 1)
        emit(pairs, ext_t, "END")
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0)
    emit(pairs, 816, 0); emit(pairs, 817, 1); emit(pairs, 818, "0.003000"); emit(pairs, 819, "0.150000")
    emit(pairs, 824, f6(0.0)); emit(pairs, 825, f6(0.0)); emit(pairs, 6060, f6(0.0)); emit(pairs, 6062, 1)


def emit_barra(pairs, eid, id1, id2, dx1, dy1, dx2, dy2):
    """Barra de contorno / bordo livre (espessura 0). NÃO entra em SECTION/VIGAS."""
    emit(pairs, 0, "ElementoBarra"); emit(pairs, 3, eid); emit(pairs, 240, "CR-Vigas")
    emit(pairs, 100, f6(0.0)); emit(pairs, 101, f6(0.0))
    emit(pairs, 521, id1); emit(pairs, 522, id2)
    emit(pairs, 640, 0); emit(pairs, 641, 2); emit(pairs, 642, 2); emit(pairs, 643, f6(0.0))
    emit(pairs, 644, f6(dx1)); emit(pairs, 645, f6(dy1))
    emit(pairs, 646, f6(dx2)); emit(pairs, 647, f6(dy2))
    emit(pairs, 5470, 0)


def emit_viga(pairs, name, trecho_ids, amb=0):
    emit(pairs, 0, "ElementoViga"); emit(pairs, 660, name); emit(pairs, 661, 0)
    emit(pairs, 662, amb); emit(pairs, 663, 1); emit(pairs, 5401, 0); emit(pairs, 842, 1)
    emit(pairs, 6301, -1); emit(pairs, 658, 0); emit(pairs, 649, 0); emit(pairs, 657, f6(30.0))
    emit(pairs, 5400, "337000003727550702683655951914398384128.000000")
    for tid in trecho_ids:
        emit(pairs, 523, tid)
    emit(pairs, 6570, 0)


def emit_rect_laje(pairs, eid, name, x1, y1, x2, y2, bw, h_cm, acid_m2, rev_m2,
                   edges_and_vinc, contour_ids, slab_type="macica", amb=0):
    """
    slab_type:
      - 'macica'       (673=3)
      - 'trelicada_1d' (673=4, EPS Unidirecional B8/30/125, ec=4, ee=8)
      - 'premoldada'   (673=2, EPS Unidirecional B8/30/125, ec=4, ee=8)
    """
    sx, sy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    hb = bw / 2.0
    pin = [(x1 + hb, y1 + hb), (x2 - hb, y1 + hb), (x2 - hb, y2 - hb), (x1 + hb, y2 - hb), (x1 + hb, y1 + hb)]
    pmid = [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]
    pout = [(x1 - hb, y1 - hb), (x2 + hb, y1 - hb), (x2 + hb, y2 + hb), (x1 - hb, y2 + hb), (x1 - hb, y1 - hb)]

    cfg = {
        "macica": (3, 5.0, max(1.0, h_cm - 5.0), 40.0, 40.0, None),
        "trelicada_1d": (4, 4.0, 8.0, 30.0, 0.0, ("Treliçada 1D", "EPS Unidirecional", "B8/30/125")),
        "premoldada": (2, 4.0, 8.0, 30.0, 0.0, ("Pré-moldada", "EPS Unidirecional", "B8/30/125")),
    }[slab_type]
    t673, ec, ee, bx, by, cat = cfg

    emit(pairs, 0, "ElementoLajeContornoComPilar"); emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Lajes"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(0.0)); emit(pairs, 101, f6(0.0))
    for tid, vinc in edges_and_vinc:
        emit(pairs, 523, tid); emit(pairs, 671, vinc)
    emit(pairs, 670, name); emit(pairs, 102, f6(0.0)); emit(pairs, 103, f6(0.0))
    emit(pairs, 672, f6(h_cm)); emit(pairs, 673, t673)
    emit(pairs, 430, "TR 08844"); emit(pairs, 431, f6(8.0)); emit(pairs, 432, f6(8.0))
    emit(pairs, 433, 11); emit(pairs, 434, 4); emit(pairs, 435, 4); emit(pairs, 437, "0.009070")
    emit(pairs, 439, 6); emit(pairs, 438, f6(20.0)); emit(pairs, 440, f6(27.88)); emit(pairs, 441, f6(21.64))
    emit(pairs, 674, f6(acid_m2 / 10000.0)); emit(pairs, 675, f6(rev_m2 / 10000.0))
    emit(pairs, 677, f6(ec)); emit(pairs, 678, f6(ee))
    emit(pairs, 679, f6(9.0)); emit(pairs, 680, f6(9.0)); emit(pairs, 681, f6(bx)); emit(pairs, 682, f6(by))
    emit(pairs, 683, "0.000020"); emit(pairs, 684, "1.570796326795")
    emit(pairs, 685, "337000003727550702683655951914398384128.000000")
    emit(pairs, 686, "337000003727550702683655951914398384128.000000")
    emit(pairs, 687, f6(0.0)); emit(pairs, 667, amb); emit(pairs, 668, f6(0.0)); emit(pairs, 669, f6(0.0))
    emit(pairs, 705, 1); emit(pairs, 706, f6(sx)); emit(pairs, 707, f6(sy))
    emit(pairs, 4900, 1); emit(pairs, 4901, f6(400.0)); emit(pairs, 4902, f6(200.0)); emit(pairs, 4903, 1)
    emit(pairs, 4904, f6(12.0)); emit(pairs, 4905, f6(2.0)); emit(pairs, 4906, "0.005000")
    emit(pairs, 4907, "0.250000"); emit(pairs, 4908, f6(min(x2 - x1, y2 - y1)))
    emit(pairs, 4913, 0); emit(pairs, 4909, 1)
    if cat is not None:
        emit(pairs, 4910, cat[0]); emit(pairs, 4911, cat[1]); emit(pairs, 4912, cat[2])
    for t, v in [(4914, 0), (4943, 0), (5300, 0), (6564, 0), (4980, 0)]:
        emit(pairs, t, v)
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0); emit(pairs, 540, 1)
    emit(pairs, 554, f6(sx)); emit(pairs, 555, f6(sy)); emit(pairs, 556, f6(sx)); emit(pairs, 557, f6(sy))
    emit(pairs, 558, 0); emit(pairs, 559, 0)
    for ot, ct, poly in [(560, 561, pin), (562, 563, pmid), (564, 565, pout), (566, 567, pmid)]:
        emit(pairs, ot, 1)
        for px, py in poly:
            emit(pairs, 568, f6(px)); emit(pairs, 569, f6(py)); emit(pairs, 579, 0)
        emit(pairs, ct, 1)
    emit(pairs, 571, 1)
    for cid in contour_ids:
        emit(pairs, 570, cid)
    emit(pairs, 572, 1); emit(pairs, 541, 1); emit(pairs, 542, 1); emit(pairs, 543, 1); emit(pairs, 708, 0)


def main():
    ep, vp = [], []
    # 1..8: Pilares & Fundações
    emit_pilar_or_fund(ep, 1, "P1",    0.0,    0.0, 30.0, 15.0, kind="pilar_fund")    # Pilar de fundação (bloco)
    emit_pilar_or_fund(ep, 2, "B1",  350.0,    0.0, 55.0, 55.0, kind="bloco_direto")  # Fundação bloco 1 estaca
    emit_pilar_or_fund(ep, 3, "S1",  700.0,    0.0, 20.0, 30.0, kind="sapata_direta") # Fundação sapata com colarinho
    emit_pilar_or_fund(ep, 4, "P2", 1050.0,    0.0, 30.0, 15.0, kind="pilar")         # Pilar comum horizontal (rot 90°)
    emit_pilar_or_fund(ep, 5, "P3",    0.0, -300.0, 15.0, 30.0, kind="pilar")         # Pilar comum vertical
    emit_pilar_or_fund(ep, 6, "P4",  350.0, -300.0, 15.0, 30.0, kind="pilar")
    emit_pilar_or_fund(ep, 7, "P5",  700.0, -300.0, 15.0, 30.0, kind="pilar")
    emit_pilar_or_fund(ep, 8, "P6", 1050.0, -300.0, 15.0, 30.0, kind="pilar")

    # 9..10: Nós do bordo livre da laje em balanço L4
    emit_no(ep, 9,    0.0, -420.0)
    emit_no(ep, 10, 350.0, -420.0)

    # 11..20: Vigas (ElementoTrecho) — V1 superior (3 trechos), V2 inferior (3 trechos), V3..V6 verticais
    # V1 (15x40): T1 com parede + janela 120x120 (id parede=12), T2 com carga extra Q=200 kgf/m, T3 simples
    emit_trecho(ep, 11, 1, 2, 15.0, 40.0, 15.0, 0.0, 322.5, 0.0, +15.0, 0.0, -27.5, 0.0,
                wall=(12, 260.0, 15.0, 1292.0, [(120.0, 120.0)]))
    emit_trecho(ep, 13, 2, 3, 15.0, 40.0, 377.5, 0.0, 690.0, 0.0, +27.5, 0.0, -10.0, 0.0,
                extra_loads=[("Q", 200.0)])
    emit_trecho(ep, 14, 3, 4, 15.0, 40.0, 710.0, 0.0, 1035.0, 0.0, +10.0, 0.0, -15.0, 0.0)
    emit_viga(vp, "V1", [11, 13, 14], amb=0)

    # V2 (15x40): inferior
    emit_trecho(ep, 15, 5, 6, 15.0, 40.0,   7.5, -300.0,  342.5, -300.0, +7.5, 0.0, -7.5, 0.0)
    emit_trecho(ep, 16, 6, 7, 15.0, 40.0, 357.5, -300.0,  692.5, -300.0, +7.5, 0.0, -7.5, 0.0)
    emit_trecho(ep, 17, 7, 8, 15.0, 40.0, 707.5, -300.0, 1042.5, -300.0, +7.5, 0.0, -7.5, 0.0)
    emit_viga(vp, "V2", [15, 16, 17], amb=0)

    # V3..V6 (15x35 — demonstra altura livre; sugestão prática: múltiplos de 10 cm)
    emit_trecho(ep, 18, 1, 5, 15.0, 35.0,    0.0,  -7.5,    0.0, -285.0, 0.0,  -7.5, 0.0, +15.0)
    emit_viga(vp, "V3", [18], amb=0)
    emit_trecho(ep, 19, 2, 6, 15.0, 35.0,  350.0, -27.5,  350.0, -285.0, 0.0, -27.5, 0.0, +15.0)
    emit_viga(vp, "V4", [19], amb=0)
    emit_trecho(ep, 20, 3, 7, 15.0, 35.0,  700.0, -15.0,  700.0, -285.0, 0.0, -15.0, 0.0, +15.0)
    emit_viga(vp, "V5", [20], amb=0)
    emit_trecho(ep, 21, 4, 8, 15.0, 35.0, 1050.0,  -7.5, 1050.0, -285.0, 0.0,  -7.5, 0.0, +15.0)
    emit_viga(vp, "V6", [21], amb=0)

    # 22..24: Barras de contorno (espessura 0) fechando o balanço L4
    emit_barra(ep, 22, 5, 9,  0.0, -15.0, 0.0, 0.0)
    emit_barra(ep, 23, 9, 10, 0.0,   0.0, 0.0, 0.0)
    emit_barra(ep, 24, 10, 6, 0.0,   0.0, 0.0, -15.0)

    # 25..28: Lajes (Maciça, Treliçada 1D, Pré-moldada e Balanço Maciço engastado em L1!)
    # L1 (Maciça 10 cm): bordo inferior (trecho 15) ENGASTADO com L4 (671=2)
    emit_rect_laje(ep, 25, "L1",   0.0, -300.0,  350.0, 0.0, 15.0, 10.0, 150.0, 100.0,
                   edges_and_vinc=[(15, 2), (19, 1), (11, 1), (18, 1)],
                   contour_ids=[5, 15, 6, 19, 2, 11, 1, 18], slab_type="macica")
    # L2 (Treliçada 1D 12 cm): apoiada nos 4 bordos
    emit_rect_laje(ep, 26, "L2", 350.0, -300.0,  700.0, 0.0, 15.0, 12.0, 150.0, 100.0,
                   edges_and_vinc=[(16, 1), (20, 1), (13, 1), (19, 1)],
                   contour_ids=[6, 16, 7, 20, 3, 13, 2, 19], slab_type="trelicada_1d")
    # L3 (Pré-moldada 12 cm): apoiada nos 4 bordos
    emit_rect_laje(ep, 27, "L3", 700.0, -300.0, 1050.0, 0.0, 15.0, 12.0, 150.0, 100.0,
                   edges_and_vinc=[(17, 1), (21, 1), (14, 1), (20, 1)],
                   contour_ids=[7, 17, 8, 21, 4, 14, 3, 20], slab_type="premoldada")
    # L4 (Maciça em balanço 10 cm): 3 bordos livres (671=0) + engastada em L1 (671=2 no trecho 15!)
    emit_rect_laje(ep, 28, "L4",   0.0, -420.0,  350.0, -300.0, 0.0, 10.0, 200.0, 100.0,
                   edges_and_vinc=[(23, 0), (24, 0), (15, 2), (22, 0)],
                   contour_ids=[9, 23, 10, 24, 6, 15, 5, 22], slab_type="macica")

    out = build_minimal_header()
    out += ["0", "SECTION", "2", "ENTITIES", "8", "28"]
    for k, v in ep:
        out += [k, v]
    out += ["7", "ENDSEC"]
    out += [
        "0", "SECTION", "2", "DADOS_BASE",
        "20", "", "4505", str(uuid.uuid4()).upper(),
        "26", "0", "22", "0.020000", "23", "5", "27", "1020", "24", "0", "25", "1",
        "7", "ENDSEC",
    ]
    out += ["0", "SECTION", "2", "VIGAS", "8", "6"]
    for k, v in vp:
        out += [k, v]
    out += ["7", "ENDSEC"]
    out += [
        "0", "SECTION", "2", "PAREDES", "8", "0", "7", "ENDSEC",
        "0", "SECTION", "2", "FUNDACOESASSOCIADAS", "7", "ENDSEC",
        "0", "SECTION", "2", "PAREDESALVENARIA", "8", "0", "7", "ENDSEC",
        "7", "EOF",
    ]
    with open(OUT_CRQ, "w", encoding="latin-1", newline="") as f:
        f.write("\r\n".join(out) + "\r\n")
    print(f"CRQ sintético completo gerado com sucesso: {OUT_CRQ} ({len(out)//2} pares tag/valor)")


if __name__ == "__main__":
    main()

