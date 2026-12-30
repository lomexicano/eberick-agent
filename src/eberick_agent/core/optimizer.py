# -*- coding: utf-8 -*-
"""
eberick_agent.core.optimizer - Motor de otimização iterativa/interativa de armaduras e
seções estruturais para o AltoQi Eberick.

Fluxo seguro (dry-run por padrão; exige `apply=True` para qualquer modificação no Eberick):
  1. `diagnose_and_plan(...)`:
       Analisa erros ELU (`Erro D12`, `D16/A04/A07/A09`, `D09`, `D31/D32`, `D36`, `D68`),
       flechas ELS-DEF (`Diagnostico_estrutura.html`) e taxas de armadura/esbeltez de pilares
       (`Pilares em prumada`), gerando um plano de ações priorizado (P1 Crítica ELU, P2 Alta
       ELS-DEF, P3 Taxa/Esbeltez de Pilares, P4 Padronização/Descongestionamento de Bitolas).
  2. `edit_beam_section(...)` / `edit_pillar_section(...)`:
       Edita diretamente `bw × h` (Vigas -> guia `Seção`, `Edit 40821/40822`) ou `b × h`
       (Pilares em prumada -> guia `Seção`, `Edit 40541/40542`, sempre garantindo `b <= h`
       contra `Erro L24`) e recalcula opcionalmente.
  3. `set_element_rebar(...)`:
       Seleciona outra bitola **somente entre as bitolas permitidas pelo Eberick** nos
       ComboBoxes nativos de Vigas (`Nó`/`Vão`/`Cisalhamento`), Pilares (`Resultado`) ou
       Lajes (`Positiva`/`Negativa`).
  4. `run_native_optimizer(...)`:
       Aciona os otimizadores nativos do Eberick (`Otimização seção` / `Uniformização armadura`
       em `Pilares do projeto`, ou `Otimizar viga`/`Otimizar todas` em `Vigas`).
  5. `run_optimization_cycle(...)`:
       Ciclo iterativo supervisionado: Snapshot ANTES -> Plano -> Aplicação seletiva ->
       Reprocessamento (`Processar`) -> Comparação ANTES vs DEPOIS.
"""
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import win32con
import win32gui
from pywinauto import mouse
from pywinauto.keyboard import send_keys

from eberick_agent.core.driver import (
    EberickDriver,
    check_abort,
    get_combo_items,
    get_win_text,
    safe_sleep,
)
from eberick_agent.core.element_extractor import (
    _dismiss_popups,
    _ensure_pilar_resultado_tab,
    _ensure_viga_trechos_mode,
    _find_visible_child_by_class,
    _iter_grid_rows,
    _list_visible_editors,
    _open_tree_element_window,
    _probe_cell,
    extract_pillars_prumada,
)
from eberick_agent.core.element_query import list_floors_detailed, search_elements
from eberick_agent.core.report_parser import (
    find_project_docs_dir,
    parse_diagnostico_html,
    parse_otimizacao_html,
)


def _ceil_step(val: float, step: float) -> float:
    if step <= 0:
        return round(val, 1)
    return float(math.ceil(val / step) * step)


def _parse_ratio_denom(rel_str: str) -> Optional[float]:
    """Extrai o denominador X de uma relação tipo 'L/151' ou 'L/500 10 mm 0.0017 rad'."""
    if not rel_str:
        return None
    m = re.search(r"L\s*/\s*(\d+(?:[.,]\d+)?)", rel_str, re.I)
    if not m:
        return None
    val = float(m.group(1).replace(",", "."))
    # Guard against legacy concatenated 'L/50010 mm' -> 500
    if val >= 10000 and str(int(val)).endswith("10"):
        val = float(int(val) // 100)
    return val


def _type_grid_edit_value(container: int, x: int, y: int, edit_id: int, new_val: float) -> Tuple[str, str]:
    """Lê o valor atual de um Edit de TGrid16 e, se diferente, sobrescreve e confirma com Enter."""
    cls, cid, old_txt, _ = _probe_cell(container, x, y, expect_id=edit_id, dismiss_after=False)
    if cid != edit_id:
        raise RuntimeError(f"Controle Edit id={edit_id} não ativou em ({x}, {y}) (obtido: {cls} id={cid}).")
    val_str = f"{new_val:.2f}"
    # Select all text WITHOUT Ctrl+A (Ctrl+A = Abrir!) and type new numeric value + ENTER
    send_keys("{END}+{HOME}{BACKSPACE}" + val_str + "{ENTER}", pause=0.025)
    safe_sleep(0.15)
    return old_txt, val_str


def _select_grid_combo_value(
    container: int,
    x: int,
    y: int,
    combo_id: int,
    new_value: str,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lê as opções permitidas de um ComboBox em TGrid16 e, se `apply=True`, seleciona
    a opção exata (ou match case-insensitive normalizado), recusando qualquer valor
    não permitido pelo Eberick!
    """
    cls, cid, cur_txt, items = _probe_cell(container, x, y, expect_id=combo_id, dismiss_after=False)
    if cls != "ComboBox" or cid != combo_id:
        _dismiss_popups()
        raise RuntimeError(f"ComboBox id={combo_id} não disponível em ({x}, {y}) (elemento pode estar com erro ELU ou célula não editável).")

    clean_items = [it.strip() for it in (items or [])]
    norm_want = re.sub(r"\s+", " ", new_value.strip().lower()).replace("phi", "ø").replace("diam", "ø")
    match_idx = None
    for idx, opt in enumerate(clean_items):
        norm_opt = re.sub(r"\s+", " ", opt.lower())
        if norm_opt == norm_want or norm_want in norm_opt:
            match_idx = idx
            break

    if match_idx is None:
        _dismiss_popups()
        raise ValueError(
            f"Valor '{new_value}' NÃO está entre as bitolas permitidas pelo Eberick para esta célula. "
            f"Opções válidas: {clean_items}"
        )

    chosen = clean_items[match_idx]
    if not apply:
        _dismiss_popups()
        return {
            "applied": False,
            "mode": "dry-run",
            "atual": cur_txt,
            "proposto": chosen,
            "permitidas": clean_items,
        }

    # Find live ComboBox HWND and set selection via CB_SETCURSEL + notify parent CBN_SELCHANGE!
    cb_hwnd = None
    def cb(h, _):
        nonlocal cb_hwnd
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "ComboBox" and win32gui.GetDlgCtrlID(h) == combo_id:
            cb_hwnd = h
    win32gui.EnumChildWindows(container, cb, None)
    if not cb_hwnd:
        _dismiss_popups()
        raise RuntimeError(f"Handle do ComboBox id={combo_id} não localizado após ativação.")

    # CB_SETCURSEL (0x014E) + notify parent WM_COMMAND with CBN_SELCHANGE (1)
    win32gui.SendMessage(cb_hwnd, 0x014E, match_idx, 0)
    parent = win32gui.GetParent(cb_hwnd)
    if parent:
        win32gui.SendMessage(parent, win32con.WM_COMMAND, (1 << 16) | (combo_id & 0xFFFF), cb_hwnd)
    safe_sleep(0.12)
    send_keys("{ENTER}", pause=0.04)
    safe_sleep(0.15)
    _dismiss_popups()

    # Re-read cell to confirm persistence
    _, _, after_txt, _ = _probe_cell(container, x, y, expect_id=combo_id, dismiss_after=True)
    return {
        "applied": True,
        "mode": "applied",
        "anterior": cur_txt,
        "selecionado": chosen,
        "verificado_apos": after_txt,
        "permitidas": clean_items,
    }


# ==============================================================================
# 1. EDIÇÃO AO VIVO DE SEÇÕES (VIGAS E PILARES)
# ==============================================================================

def edit_beam_section(
    drv: EberickDriver,
    floor_name: str,
    beam_name: str,
    bw_cm: Optional[float] = None,
    h_cm: Optional[float] = None,
    span_indices: Optional[List[int]] = None,
    recalculate: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Edita `bw (cm)` e/ou `h (cm)` de uma viga diretamente na guia `Seção` de `Vigas-<floor_name>`.
      - `span_indices`: lista 1-based de trechos a alterar (None = todos os trechos da viga).
      - `recalculate=True`: clica em `Calcular viga` (id=2042) após aplicar (quando `apply=True`).
      - Dry-run por padrão (`apply=False`).
    """
    if bw_cm is None and h_cm is None:
        raise ValueError("Informe ao menos `bw_cm` ou `h_cm` para editar a seção da viga.")
    if bw_cm is not None and bw_cm < 12.0:
        raise ValueError(f"Largura bw={bw_cm} cm inferior ao mínimo usual de 12 cm (NBR 6118).")
    if h_cm is not None and h_cm < 20.0:
        raise ValueError(f"Altura h={h_cm} cm inferior ao mínimo de 20 cm.")

    tab = _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
    vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
    if not vw:
        raise RuntimeError(f"Janela 'VigaWindow' não encontrada para '{floor_name}'.")
    _ensure_viga_trechos_mode(drv, vw)

    grid_l = drv._find_visible_ctrl(vw, 997)
    grid_r = drv._find_visible_ctrl(vw, 998)
    nt = drv._find_visible_ctrl(vw, 1100)
    glr = win32gui.GetWindowRect(grid_l)
    gr = win32gui.GetWindowRect(grid_r)
    ntr = win32gui.GetWindowRect(nt)
    nty = (ntr[1] + ntr[3]) // 2

    target_up = beam_name.strip().upper()
    found = False
    for _, bname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1796, max_items=150):
        if bname.strip().upper() == target_up:
            found = True
            break
    if not found:
        raise ValueError(f"Viga '{beam_name}' não encontrada em 'Vigas-{floor_name}'.")

    # Switch to 'Seção' tab (ntr[0] + 121) and verify ComboBox 40820 / Edit 40821
    for _ in range(2):
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + 121, nty))
        safe_sleep(0.18)
        _, cid0, _, _ = _probe_cell(grid_r, gr[0] + 340, gr[1] + 53, expect_id=40821, dismiss_after=False)
        if cid0 == 40821:
            break

    changes = []
    for ri in range(20):
        ry = gr[1] + 53 + ri * 21
        if ry > gr[3] - 14:
            break
        _, cid_bw, cur_bw, _ = _probe_cell(grid_r, gr[0] + 340, ry, expect_id=40821, dismiss_after=False)
        if cid_bw != 40821 or not cur_bw:
            break
        _, cid_h, cur_h, _ = _probe_cell(grid_r, gr[0] + 560, ry, expect_id=40822, dismiss_after=False)
        if cid_h != 40822:
            break

        span_no = ri + 1
        if span_indices and span_no not in span_indices:
            continue

        row_change = {
            "trecho": span_no,
            "bw_anterior_cm": float(cur_bw.replace(",", ".")),
            "h_anterior_cm": float(cur_h.replace(",", ".")),
            "bw_proposto_cm": bw_cm if bw_cm is not None else float(cur_bw.replace(",", ".")),
            "h_proposto_cm": h_cm if h_cm is not None else float(cur_h.replace(",", ".")),
            "applied": False,
        }
        if apply:
            if bw_cm is not None:
                _type_grid_edit_value(grid_r, gr[0] + 340, ry, 40821, bw_cm)
            if h_cm is not None:
                _type_grid_edit_value(grid_r, gr[0] + 560, ry, 40822, h_cm)
            row_change["applied"] = True
        changes.append(row_change)

    _dismiss_popups()

    recalc_done = False
    if apply and recalculate and changes:
        btn_calc = drv._find_visible_ctrl(vw, 2042)
        if btn_calc and win32gui.IsWindowEnabled(btn_calc):
            br = win32gui.GetWindowRect(btn_calc)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
            safe_sleep(0.8)
            recalc_done = True

    return {
        "action": "edit_beam_section",
        "pavimento": floor_name,
        "viga": beam_name,
        "tab": tab,
        "applied": apply,
        "recalculado": recalc_done,
        "trechos": changes,
    }


def edit_pillar_section(
    drv: EberickDriver,
    pillar_name: str,
    b_cm: Optional[float] = None,
    h_cm: Optional[float] = None,
    lances: Optional[List[str]] = None,
    recalculate: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Edita `b (cm)` e/ou `h (cm)` de um pilar na guia `Seção` de `Pilares do projeto`
    (`Pilares em prumada`). Garante rigorosamente `b <= h` (regra contra Erro L24!).
      - `lances`: ex. `['L2', 'L1']` (None = todos os lances da prumada!).
      - Dry-run por padrão (`apply=False`).
    """
    if b_cm is None and h_cm is None:
        raise ValueError("Informe ao menos `b_cm` ou `h_cm` para editar a seção do pilar.")
    if b_cm is not None and h_cm is not None and b_cm > h_cm:
        raise ValueError(f"Seção inconsistente (Erro L24): b={b_cm} cm > h={h_cm} cm. No Eberick, b <= h sempre!")

    tab = _open_tree_element_window(drv, None, "Pilares em prumada", "Pilares do projeto")
    pw = _find_visible_child_by_class(drv.main_hwnd, "PilarWindow")
    if not pw:
        raise RuntimeError("Janela 'PilarWindow' não encontrada.")

    grid_l = drv._find_visible_ctrl(pw, 10102)
    grid_r = drv._find_visible_ctrl(pw, 10101)
    nt = drv._find_visible_ctrl(pw, 1100)
    glr = win32gui.GetWindowRect(grid_l)
    gr = win32gui.GetWindowRect(grid_r)
    ntr = win32gui.GetWindowRect(nt)
    nty = (ntr[1] + ntr[3]) // 2

    target_up = pillar_name.strip().upper()
    found = False
    for _, pname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1547, max_items=150):
        if pname.strip().upper() == target_up:
            found = True
            break
    if not found:
        raise ValueError(f"Pilar '{pillar_name}' não encontrado em 'Pilares do projeto'.")

    # Switch to 'Seção' tab (ntr[0] + 30) and verify Edit 40541
    for _ in range(2):
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + 30, nty))
        safe_sleep(0.18)
        _, cid0, _, _ = _probe_cell(grid_r, gr[0] + 365, gr[1] + 53, expect_id=40541, dismiss_after=False)
        if cid0 == 40541:
            break

    want_lances = {l.strip().upper() for l in lances} if lances else None
    changes = []
    seen_l = set()
    for li in range(30):
        ly = gr[1] + 53 + li * 21
        if ly > gr[3] - 14:
            break
        _, cid_l, l_txt, _ = _probe_cell(grid_r, gr[0] + 75, ly, expect_id=1547, dismiss_after=False)
        if cid_l != 1547 or not l_txt or l_txt in seen_l:
            break
        seen_l.add(l_txt)
        if want_lances is not None and l_txt.strip().upper() not in want_lances:
            continue

        _, cid_b, cur_b, _ = _probe_cell(grid_r, gr[0] + 365, ly, expect_id=40541, dismiss_after=False)
        _, cid_h, cur_h, _ = _probe_cell(grid_r, gr[0] + 490, ly, expect_id=40542, dismiss_after=False)
        if cid_b != 40541 or cid_h != 40542:
            continue

        cur_b_f = float(cur_b.replace(",", "."))
        cur_h_f = float(cur_h.replace(",", "."))
        new_b = b_cm if b_cm is not None else cur_b_f
        new_h = h_cm if h_cm is not None else cur_h_f
        if new_b > new_h:
            raise ValueError(f"Lance {l_txt}: seção resultante {new_b}x{new_h} cm violaria b <= h (Erro L24)!")

        row_change = {
            "lance": l_txt,
            "b_anterior_cm": cur_b_f,
            "h_anterior_cm": cur_h_f,
            "b_proposto_cm": new_b,
            "h_proposto_cm": new_h,
            "applied": False,
        }
        if apply:
            # Always update h first when growing (so intermediate b never exceeds old h!)
            if h_cm is not None and new_h >= cur_h_f:
                _type_grid_edit_value(grid_r, gr[0] + 490, ly, 40542, new_h)
            if b_cm is not None:
                _type_grid_edit_value(grid_r, gr[0] + 365, ly, 40541, new_b)
            if h_cm is not None and new_h < cur_h_f:
                _type_grid_edit_value(grid_r, gr[0] + 490, ly, 40542, new_h)
            row_change["applied"] = True
        changes.append(row_change)

    _dismiss_popups()

    recalc_done = False
    if apply and recalculate and changes:
        # Return to Resultado tab and click Calcular (2043) if enabled
        mouse.click(coords=(ntr[0] + 295, nty))
        safe_sleep(0.2)
        btn_calc = drv._find_visible_ctrl(pw, 2043)
        if btn_calc and win32gui.IsWindowEnabled(btn_calc):
            br = win32gui.GetWindowRect(btn_calc)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
            safe_sleep(1.0)
            recalc_done = True

    return {
        "action": "edit_pillar_section",
        "pilar": pillar_name,
        "tab": tab,
        "applied": apply,
        "recalculado": recalc_done,
        "lances": changes,
    }


# ==============================================================================
# 2. TROCA SEGURA DE BITOLA ADOTADA (SOMENTE ENTRE AS PERMITIDAS PELO EBERICK!)
# ==============================================================================

def set_element_rebar(
    drv: EberickDriver,
    elem_type: str,
    elem_name: str,
    new_value: str,
    floor_name: Optional[str] = None,
    target: str = "positiva",
    row_index: int = 0,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Troca a bitola selecionada no ComboBox nativo de um elemento dimensionado, validando
    rigorosamente que `new_value` consta na lista de bitolas permitidas pelo Eberick!

    Targets suportados:
      - `elem_type='viga'`  (requer `floor_name`):
          `target`: 'positiva' (40843), 'porta_estribo' (40845), 'negativa' (40815),
                    'estribo' (40772), 'ramos' (40773) | `row_index` (0-based trecho/apoio)
      - `elem_type='pilar'` (`Pilares em prumada`):
          `target`: 'armadura_B' (40527), 'armadura_H' (40528), 'estribo' (40532)
          | `row_index` (0-based lance: 0 = topo, 1 = seguinte...)
      - `elem_type='laje'`  (requer `floor_name`):
          `target`: 'pos_X' (40204), 'pos_Y' (40206), 'negativa' (1265)
    """
    et = elem_type.strip().lower()
    tg = target.strip().lower()

    if et in ("viga", "vigas"):
        if not floor_name:
            raise ValueError("`floor_name` é obrigatório para trocar bitola de viga.")
        _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
        vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
        _ensure_viga_trechos_mode(drv, vw)
        grid_l, grid_r, nt = drv._find_visible_ctrl(vw, 997), drv._find_visible_ctrl(vw, 998), drv._find_visible_ctrl(vw, 1100)
        glr, gr, ntr = win32gui.GetWindowRect(grid_l), win32gui.GetWindowRect(grid_r), win32gui.GetWindowRect(nt)
        nty = (ntr[1] + ntr[3]) // 2

        found = False
        for _, bname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1796, max_items=150):
            if bname.strip().upper() == elem_name.strip().upper():
                found = True
                break
        if not found:
            raise ValueError(f"Viga '{elem_name}' não encontrada em '{floor_name}'.")

        spec = {
            "negativa": (164, 890, 40815),
            "positiva": (206, 640, 40843),
            "porta_estribo": (206, 930, 40845),
            "superior": (206, 930, 40845),
            "estribo": (264, 580, 40772),
            "ramos": (264, 800, 40773),
        }.get(tg)
        if not spec:
            raise ValueError(f"Target inválido para viga: '{target}'. Use positiva|porta_estribo|negativa|estribo|ramos.")
        tab_dx, col_dx, cb_id = spec
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + tab_dx, nty))
        safe_sleep(0.2)
        ry = gr[1] + 53 + row_index * 21
        res = _select_grid_combo_value(grid_r, gr[0] + col_dx, ry, cb_id, new_value, apply=apply)
        return {"action": "set_element_rebar", "tipo": "viga", "pavimento": floor_name, "elemento": elem_name, "target": tg, "row_index": row_index, **res}

    if et in ("pilar", "pilares"):
        _open_tree_element_window(drv, None, "Pilares em prumada", "Pilares do projeto")
        pw = _find_visible_child_by_class(drv.main_hwnd, "PilarWindow")
        grid_l, grid_r, nt = drv._find_visible_ctrl(pw, 10102), drv._find_visible_ctrl(pw, 10101), drv._find_visible_ctrl(pw, 1100)
        glr, gr = win32gui.GetWindowRect(grid_l), win32gui.GetWindowRect(grid_r)
        _ensure_pilar_resultado_tab(drv, pw, grid_r, nt)

        found = False
        for _, pname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1547, max_items=150):
            if pname.strip().upper() == elem_name.strip().upper():
                found = True
                break
        if not found:
            raise ValueError(f"Pilar '{elem_name}' não encontrado em 'Pilares do projeto'.")

        spec = {
            "armadura_b": (340, 40527),
            "b": (340, 40527),
            "armadura_h": (510, 40528),
            "h": (510, 40528),
            "estribo": (680, 40532),
        }.get(tg)
        if not spec:
            raise ValueError(f"Target inválido para pilar: '{target}'. Use armadura_B|armadura_H|estribo.")
        col_dx, cb_id = spec
        ly = gr[1] + 53 + row_index * 21
        res = _select_grid_combo_value(grid_r, gr[0] + col_dx, ly, cb_id, new_value, apply=apply)
        return {"action": "set_element_rebar", "tipo": "pilar", "elemento": elem_name, "target": tg, "row_index": row_index, **res}

    if et in ("laje", "lajes"):
        if not floor_name:
            raise ValueError("`floor_name` é obrigatório para trocar bitola de laje.")
        _open_tree_element_window(drv, floor_name, "Lajes", f"Lajes-{floor_name}")
        lw = _find_visible_child_by_class(drv.main_hwnd, "LajeWindow")
        grid = drv._find_visible_ctrl(lw, 10012) or _find_visible_child_by_class(lw, "TGrid16")
        nt = drv._find_visible_ctrl(lw, 1100)
        mgr, ntr = win32gui.GetWindowRect(grid), win32gui.GetWindowRect(nt)
        nty = (ntr[1] + ntr[3]) // 2

        if tg in ("pos_x", "x", "positiva", "pos_y", "y"):
            _dismiss_popups()
            mouse.click(coords=(ntr[0] + 120, nty))
            safe_sleep(0.22)
            sy_hit = None
            for _, sname, sy in _iter_grid_rows(grid, mgr[0] + 80, edit_id=1208, max_items=120):
                if sname.strip().upper() == elem_name.strip().upper():
                    sy_hit = sy
                    break
            if sy_hit is None:
                raise ValueError(f"Laje '{elem_name}' não encontrada em '{floor_name}'.")
            col_dx, cb_id = (870, 40206) if tg in ("pos_y", "y") else (600, 40204)
            res = _select_grid_combo_value(lw, mgr[0] + col_dx, sy_hit, cb_id, new_value, apply=apply)
            return {"action": "set_element_rebar", "tipo": "laje", "pavimento": floor_name, "elemento": elem_name, "target": tg, **res}

        if tg == "negativa":
            _dismiss_popups()
            mouse.click(coords=(ntr[0] + 310, nty))
            safe_sleep(0.22)
            ny = mgr[1] + 53 + row_index * 21
            res = _select_grid_combo_value(lw, mgr[0] + 800, ny, 1265, new_value, apply=apply)
            return {"action": "set_element_rebar", "tipo": "laje", "pavimento": floor_name, "elemento": elem_name, "target": tg, "row_index": row_index, **res}

        raise ValueError(f"Target inválido para laje: '{target}'. Use pos_X|pos_Y|negativa.")

    raise ValueError(f"Tipo '{elem_type}' não suportado em set_element_rebar. Use viga|pilar|laje.")


# ==============================================================================
# 3. AVALIAÇÃO NATIVA DE SEÇÕES (Alt+J) & OTIMIZADORES NATIVOS DO EBERICK
# ==============================================================================

def _find_newest_optimization_html(
    t_start: float,
    elem_name: str,
    project_dir: Optional[str] = None,
) -> Optional[str]:
    """Localiza o relatório HTML recém-gerado por 'Avaliar seções (Alt+J)' (em Memória ou Documentos\\Eberick)."""
    search_dirs: List[str] = []
    if project_dir:
        dd = find_project_docs_dir(project_dir)
        if dd:
            search_dirs.append(dd)
        p_abs = os.path.abspath(project_dir)
        base_d = os.path.dirname(p_abs) if os.path.isfile(p_abs) else p_abs
        for sub in ("Memória", "Memoria", os.path.join("Arquivos do projeto", "Documentos", "Eberick")):
            cand = os.path.join(base_d, sub)
            if os.path.isdir(cand) and cand not in search_dirs:
                search_dirs.append(cand)
    # Also scan common temp/Documents fallbacks if project_dir was omitted
    for fb in (
        os.environ.get("TEMP", ""),
        os.path.expanduser("~\\Documents"),
    ):
        if fb and os.path.isdir(fb) and fb not in search_dirs:
            search_dirs.append(fb)

    el_low = elem_name.strip().lower()
    best_path = None
    best_mtime = 0.0
    for d in search_dirs:
        try:
            for fn in os.listdir(d):
                fl = fn.lower()
                if not fl.endswith(".html"):
                    continue
                if "otimiz" in fl or "avaliac" in fl or el_low in fl:
                    fp = os.path.join(d, fn)
                    mt = os.path.getmtime(fp)
                    if mt >= t_start - 5.0 and mt > best_mtime:
                        best_mtime = mt
                        best_path = fp
        except Exception:
            pass
    return best_path


def evaluate_sections_native(
    drv: EberickDriver,
    elem_type: str,
    elem_name: str,
    floor_name: Optional[str] = None,
    pavimento_pilar: Optional[str] = None,
    materiais: str = "Aço e concreto",
    incluir_execucao: bool = True,
    otimizar_altura: bool = True,
    passo_altura_cm: float = 5.0,
    acrescimos_altura: int = 2,
    reducoes_altura: int = 2,
    otimizar_largura: bool = False,
    passo_largura_cm: float = 1.0,
    acrescimos_largura: int = 2,
    reducoes_largura: int = 1,
    project_dir: Optional[str] = None,
    apply_best: bool = False,
    apply: bool = False,
    timeout: float = 90.0,
) -> Dict[str, Any]:
    """
    Executa o fluxo REAL de avaliação de seções por custo nativo do Eberick (`Alt+J`):
      - **Pilares (`elem_type='pilar'`)**:
          `Pilares em prumada` -> guia `Otimização seção` -> seleciona `elem_name` ->
          clica `Avaliar seções de pilar (Alt+J)` (`id=1580`) -> configura o diálogo
          (`Pavimento` id=201, `Materiais` id=104, `Execução` id=101, Altura 102/105/106/107,
          Largura 103/108/109/110) -> OK -> lê o relatório HTML de custos e destaca a
          seção de menor custo (em negrito `<B>`).
      - **Vigas (`elem_type='viga'`, requer `floor_name`)**:
          `Vigas-<floor_name>` -> seleciona `elem_name` -> ativa `Otimização (Alt+B)` (`id=10418`) ->
          clica `Avaliar seções de viga (Alt+J)` (`id=1883`) -> configura o diálogo
          (`104/101/102/105/106/107/103/108/109/110`) -> OK -> lê o relatório HTML de custos
          com a seção de menor custo (em negrito `<B>`) -> restaura `Trechos (Alt+S)`.

    Dry-run por padrão (`apply=False`): abre e configura o diálogo, lê de volta os valores e
    fecha com `Cancelar`. Com `apply=True`, confirma `OK` e retorna a tabela completa de custos.
    Com `apply_best=True` (junto com `apply=True`), aplica automaticamente a seção vencedora!
    """
    check_abort()
    et = elem_type.strip().lower()
    if et not in ("pilar", "pilares", "viga", "vigas"):
        raise ValueError(f"elem_type inválido: '{elem_type}'. Use 'pilar' ou 'viga'.")

    is_pilar = et in ("pilar", "pilares")
    vw = None

    if is_pilar:
        _open_tree_element_window(drv, None, "Pilares em prumada", "Pilares do projeto")
        pw = _find_visible_child_by_class(drv.main_hwnd, "PilarWindow")
        if not pw:
            raise RuntimeError("Janela 'PilarWindow' não encontrada.")
        grid_l = drv._find_visible_ctrl(pw, 10102)
        nt = drv._find_visible_ctrl(pw, 1100)
        glr, ntr = win32gui.GetWindowRect(grid_l), win32gui.GetWindowRect(nt)
        nty = (ntr[1] + ntr[3]) // 2

        # Select target pillar cleanly (with scroll >13 support!)
        found = False
        for _, pname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1547, max_items=150):
            if pname.strip().upper() == elem_name.strip().upper():
                found = True
                break
        if not found:
            raise ValueError(f"Pilar '{elem_name}' não encontrado em 'Pilares do projeto'.")

        # Switch to 'Otimização seção' tab (ntr[0] + 390)
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + 390, nty))
        safe_sleep(0.3)

        before = {h for h, _, _ in drv.list_dialogs()}
        btn_eval = drv._find_visible_ctrl(pw, 1580)
        if btn_eval and win32gui.IsWindowEnabled(btn_eval):
            br = win32gui.GetWindowRect(btn_eval)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
        else:
            send_keys("%j", pause=0.05)
        safe_sleep(0.65)
    else:
        if not floor_name:
            raise ValueError("`floor_name` é obrigatório para avaliar seções de viga.")
        _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
        vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
        if not vw:
            raise RuntimeError(f"Janela 'VigaWindow' não encontrada para '{floor_name}'.")

        # Select target beam while in Trechos (Alt+S) mode (supports >13 rows cleanly!)
        _ensure_viga_trechos_mode(drv, vw)
        grid_l = drv._find_visible_ctrl(vw, 997)
        glr = win32gui.GetWindowRect(grid_l)
        found = False
        for _, bname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1796, max_items=150):
            if bname.strip().upper() == elem_name.strip().upper():
                found = True
                break
        if not found:
            raise ValueError(f"Viga '{elem_name}' não encontrada em 'Vigas-{floor_name}'.")

        # Switch to 'Otimização (Alt+B)' view mode (Button id=10418)
        _dismiss_popups()
        btn_opt_mode = drv._find_visible_ctrl(vw, 10418)
        if btn_opt_mode:
            br = win32gui.GetWindowRect(btn_opt_mode)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
        else:
            send_keys("%b", pause=0.05)
        safe_sleep(0.45)

        before = {h for h, _, _ in drv.list_dialogs()}
        btn_eval = drv._find_visible_ctrl(vw, 1883)
        if btn_eval and win32gui.IsWindowEnabled(btn_eval):
            br = win32gui.GetWindowRect(btn_eval)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
        else:
            send_keys("%j", pause=0.05)
        safe_sleep(0.65)

    dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    if not dlgs:
        if vw is not None:
            _ensure_viga_trechos_mode(drv, vw)
        raise RuntimeError(f"Diálogo 'Avaliar seções (Alt+J)' não abriu para '{elem_name}'.")
    dh, dlg_title, _ = dlgs[0]

    # Configure modal dialog controls (IDs 201, 104, 101, 102/105/106/107, 103/108/109/110)
    applied_cfg: Dict[str, Any] = {"dialog_title": dlg_title}
    try:
        if is_pilar and pavimento_pilar:
            lb_h = drv._find_visible_ctrl(dh, 201)
            if lb_h:
                # Select matching floor in ListBox id=201 via LB_GETCOUNT/LB_GETTEXT/LB_SETCURSEL
                cnt = win32gui.SendMessage(lb_h, 0x018B, 0, 0)  # LB_GETCOUNT
                want_fl = pavimento_pilar.strip().lower()
                for idx in range(cnt):
                    buf = win32gui.PyMakeBuffer(256)
                    ln = win32gui.SendMessage(lb_h, 0x0189, idx, buf)  # LB_GETTEXT
                    txt = bytes(buf[: ln * 2]).decode("utf-16-le", errors="ignore").strip("\x00 ")
                    if txt.lower() == want_fl or want_fl in txt.lower():
                        win32gui.SendMessage(lb_h, 0x0186, idx, 0)  # LB_SETCURSEL
                        applied_cfg["pavimento_pilar"] = txt
                        break

        if materiais:
            applied_cfg["materiais"] = drv.select_combo_item(dh, 104, materiais)
        applied_cfg["incluir_execucao"] = drv.set_checkbox(dh, 101, bool(incluir_execucao))

        applied_cfg["otimizar_altura"] = drv.set_checkbox(dh, 102, bool(otimizar_altura))
        safe_sleep(0.12)
        if otimizar_altura:
            drv.set_edit_value(dh, 105, f"{float(passo_altura_cm):.2f}")
            drv.set_edit_value(dh, 106, str(int(acrescimos_altura)))
            drv.set_edit_value(dh, 107, str(int(reducoes_altura)))
            applied_cfg["altura"] = {
                "passo_cm": float(passo_altura_cm),
                "acrescimos": int(acrescimos_altura),
                "reducoes": int(reducoes_altura),
            }

        applied_cfg["otimizar_largura"] = drv.set_checkbox(dh, 103, bool(otimizar_largura))
        safe_sleep(0.12)
        if otimizar_largura:
            drv.set_edit_value(dh, 108, f"{float(passo_largura_cm):.2f}")
            drv.set_edit_value(dh, 109, str(int(acrescimos_largura)))
            drv.set_edit_value(dh, 110, str(int(reducoes_largura)))
            applied_cfg["largura"] = {
                "passo_cm": float(passo_largura_cm),
                "acrescimos": int(acrescimos_largura),
                "reducoes": int(reducoes_largura),
            }

        if not apply:
            drv.close_dialog(dh)
            if vw is not None:
                _ensure_viga_trechos_mode(drv, vw)
            return {
                "action": "evaluate_sections_native",
                "mode": "dry-run",
                "tipo": "pilar" if is_pilar else "viga",
                "pavimento": pavimento_pilar if is_pilar else floor_name,
                "elemento": elem_name,
                "configuracao": applied_cfg,
                "applied": False,
                "note": "Dry-run: diálogo 'Avaliar seções (Alt+J)' configurado e fechado com Cancelar. Passe --apply para rodar a avaliação de custos.",
            }

        # Confirm OK (id=1) and wait for calculation + HTML cost report!
        t_start = time.time()
        drv.click_button(dh, 1)
        safe_sleep(1.0)

        end = time.time() + timeout
        while time.time() < end:
            check_abort()
            cur_dlgs = drv.list_dialogs()
            if not cur_dlgs:
                break
            # Dismiss any informational popups that aren't progress bars
            still_prog = False
            for ch_h, ch_t, _ in cur_dlgs:
                tl = (ch_t or "").lower()
                if any(k in tl for k in ("cálculo", "calculo", "avaliando", "otimiz", "process")):
                    still_prog = True
                elif ch_h != dh:
                    # Unexpected info popup -> accept OK
                    ok_p = drv._find_visible_ctrl(ch_h, 1) or drv._find_visible_ctrl(ch_h, 6)
                    if ok_p:
                        drv.click_button(ch_h, win32gui.GetDlgCtrlID(ok_p))
            if not still_prog and not any(h == dh for h, _, _ in cur_dlgs):
                break
            safe_sleep(0.45)

        safe_sleep(1.2)
    except Exception:
        if win32gui.IsWindow(dh) and win32gui.IsWindowVisible(dh):
            drv.close_dialog(dh)
        if vw is not None:
            _ensure_viga_trechos_mode(drv, vw)
        raise

    # Restore VigaWindow to Trechos (Alt+S) cleanly
    if vw is not None:
        try:
            _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
            vw2 = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
            if vw2:
                _ensure_viga_trechos_mode(drv, vw2)
        except Exception:
            pass

    # Locate & parse the newly generated cost comparison HTML report!
    html_file = _find_newest_optimization_html(t_start, elem_name, project_dir=project_dir)
    report = parse_otimizacao_html(html_file) if html_file else None

    applied_best_res = None
    if apply_best and report and report.get("melhor_secao"):
        best = report["melhor_secao"]
        b_new, h_new = best.get("b_ou_bw_cm"), best.get("h_cm")
        if b_new and h_new:
            if is_pilar:
                applied_best_res = edit_pillar_section(
                    drv, elem_name, b_cm=min(b_new, h_new), h_cm=max(b_new, h_new), apply=True
                )
            else:
                applied_best_res = edit_beam_section(
                    drv, floor_name, elem_name, bw_cm=b_new, h_cm=h_new, apply=True
                )

    return {
        "action": "evaluate_sections_native",
        "mode": "applied",
        "tipo": "pilar" if is_pilar else "viga",
        "pavimento": pavimento_pilar if is_pilar else floor_name,
        "elemento": elem_name,
        "configuracao": applied_cfg,
        "applied": True,
        "html_relatorio": html_file,
        "resultado_custos": report,
        "secao_vencedora_aplicada": applied_best_res,
    }


def render_evaluation_report_md(eval_res: Dict[str, Any]) -> str:
    """Renderiza em Markdown a tabela de custos do `Avaliar seções (Alt+J)` destacando cada vencedor em negrito."""
    rep = eval_res.get("resultado_custos")
    if not rep:
        return f"Avaliação concluída para `{eval_res.get('elemento')}` (dry-run ou relatório HTML não localizado; informe `--project-dir`).\n"

    def _fmt(v):
        return "-" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)

    md = [f"# {rep.get('titulo', 'Avaliação de Seções')} — {eval_res.get('elemento')}\n"]
    groups = rep.get("por_pavimento") or [{"pavimento": "Geral", "melhor_secao": rep.get("melhor_secao"), "avaliacoes": rep.get("avaliacoes") or []}]

    for grp in groups:
        if len(groups) > 1:
            md.append(f"\n## {grp['pavimento']}")
        best = grp.get("melhor_secao")
        if best:
            md.append(
                f"- **Seção de menor custo (negrito no Eberick):** **`{best['secao']} cm`** — **R$ {_fmt(best.get('custo_total_brl'))}**\n"
            )
        md.append("| Seção (cm) | Aço Mat. | Aço Exec. | Conc. Mat. | Conc. Exec. | Forma Mat. | Forma Exec. | Total (R$) | Melhor |")
        md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |")
        for a in grp.get("avaliacoes") or []:
            sec = f"**{a['secao']}**" if a["melhor_custo"] else a["secao"]
            tot_raw = _fmt(a.get("custo_total_brl")) if a.get("custo_total_brl") is not None else (a.get("situacao") or "-")
            tot = f"**{tot_raw}**" if a["melhor_custo"] else tot_raw
            mark = "★" if a["melhor_custo"] else ""
            md.append(
                f"| {sec} | {_fmt(a.get('aco_material_brl'))} | {_fmt(a.get('aco_execucao_brl'))} | "
                f"{_fmt(a.get('concreto_material_brl'))} | {_fmt(a.get('concreto_execucao_brl'))} | "
                f"{_fmt(a.get('forma_material_brl'))} | {_fmt(a.get('forma_execucao_brl'))} | {tot} | {mark} |"
            )
    return "\n".join(md) + "\n"


# ==============================================================================
# 3B. ACIONADOR DE UNIFORMIZAÇÃO / OTIMIZAÇÃO EM LOTE DO EBERICK
# ==============================================================================

def run_native_optimizer(
    drv: EberickDriver,
    target: str = "pilares",
    mode: str = "secao",
    scope: str = "all",
    floor_name: Optional[str] = None,
    elem_name: Optional[str] = None,
    apply_changes: bool = False,
) -> Dict[str, Any]:
    """
    Aciona os otimizadores nativos do próprio Eberick:
      - `target='pilares'`, `mode='secao'`: guia `Otimização seção` -> `1580` (1 pilar) ou `1581` (todos) -> opcional `1582` (Aplicar)
      - `target='pilares'`, `mode='uniformizacao'`: guia `Uniformização armadura` -> `1577`/`1579` -> opcional `1583` (Aplicar)
      - `target='vigas'` (requer `floor_name`): `1883` (1 viga) ou `1886` (todas) -> opcional `1882` (Aplicar)
    """
    check_abort()
    tg = target.strip().lower()
    md = mode.strip().lower()
    sc = scope.strip().lower()

    if tg in ("pilar", "pilares"):
        tab = _open_tree_element_window(drv, None, "Pilares em prumada", "Pilares do projeto")
        pw = _find_visible_child_by_class(drv.main_hwnd, "PilarWindow")
        grid_l, nt = drv._find_visible_ctrl(pw, 10102), drv._find_visible_ctrl(pw, 1100)
        glr, ntr = win32gui.GetWindowRect(grid_l), win32gui.GetWindowRect(nt)
        nty = (ntr[1] + ntr[3]) // 2

        if elem_name and sc != "all":
            found = False
            for _, pname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1547, max_items=150):
                if pname.strip().upper() == elem_name.strip().upper():
                    found = True
                    break
            if not found:
                raise ValueError(f"Pilar '{elem_name}' não encontrado.")

        if md == "secao":
            tab_dx, run_id, apply_id = 390, (1581 if sc == "all" else 1580), 1582
        elif md in ("uniformizacao", "armadura"):
            tab_dx, run_id, apply_id = 520, (1579 if sc == "all" else 1577), 1583
        else:
            raise ValueError(f"Modo inválido para pilares: '{mode}'. Use 'secao' ou 'uniformizacao'.")

        _dismiss_popups()
        mouse.click(coords=(ntr[0] + tab_dx, nty))
        safe_sleep(0.3)

        btn_run = drv._find_visible_ctrl(pw, run_id)
        if not btn_run or not win32gui.IsWindowEnabled(btn_run):
            raise RuntimeError(f"Botão nativo id={run_id} desabilitado na guia '{mode}' de Pilares.")
        if not apply_changes:
            return {
                "action": "run_native_optimizer",
                "target": "pilares",
                "mode": md,
                "scope": sc,
                "elemento": elem_name,
                "applied": False,
                "note": "Dry-run: guia validada e botão nativo habilitado. Passe --apply para executar.",
            }

        br = win32gui.GetWindowRect(btn_run)
        mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
        safe_sleep(1.5)
        # Wait for any progress/confirmation dialog
        drv._confirm_followup_popups(0, accept_yes=True)
        safe_sleep(1.0)

        btn_app = drv._find_visible_ctrl(pw, apply_id)
        app_clicked = False
        if btn_app and win32gui.IsWindowEnabled(btn_app):
            ar = win32gui.GetWindowRect(btn_app)
            mouse.click(coords=((ar[0] + ar[2]) // 2, (ar[1] + ar[3]) // 2))
            safe_sleep(0.8)
            drv._confirm_followup_popups(0, accept_yes=True)
            app_clicked = True

        return {
            "action": "run_native_optimizer",
            "target": "pilares",
            "mode": md,
            "scope": sc,
            "elemento": elem_name,
            "applied": True,
            "otimizacao_aplicada": app_clicked,
        }

    if tg in ("viga", "vigas"):
        if not floor_name:
            raise ValueError("`floor_name` é obrigatório para otimizador nativo de vigas.")
        _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
        vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
        _ensure_viga_trechos_mode(drv, vw)
        grid_l = drv._find_visible_ctrl(vw, 997)
        glr = win32gui.GetWindowRect(grid_l)

        if elem_name and sc != "all":
            found = False
            for _, bname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1796, max_items=150):
                if bname.strip().upper() == elem_name.strip().upper():
                    found = True
                    break
            if not found:
                raise ValueError(f"Viga '{elem_name}' não encontrada em '{floor_name}'.")

        run_id, apply_id = (1886 if sc == "all" else 1883), 1882
        btn_run = drv._find_visible_ctrl(vw, run_id)
        if not btn_run or not win32gui.IsWindowEnabled(btn_run):
            raise RuntimeError(f"Botão nativo id={run_id} desabilitado em 'Vigas-{floor_name}'.")
        if not apply_changes:
            return {
                "action": "run_native_optimizer",
                "target": "vigas",
                "pavimento": floor_name,
                "scope": sc,
                "elemento": elem_name,
                "applied": False,
                "note": "Dry-run: botão nativo de otimização de vigas habilitado. Passe --apply para executar.",
            }

        br = win32gui.GetWindowRect(btn_run)
        mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
        safe_sleep(1.5)
        drv._confirm_followup_popups(0, accept_yes=True)
        safe_sleep(1.0)
        btn_app = drv._find_visible_ctrl(vw, apply_id)
        app_clicked = False
        if btn_app and win32gui.IsWindowEnabled(btn_app):
            ar = win32gui.GetWindowRect(btn_app)
            mouse.click(coords=((ar[0] + ar[2]) // 2, (ar[1] + ar[3]) // 2))
            safe_sleep(0.8)
            drv._confirm_followup_popups(0, accept_yes=True)
            app_clicked = True
        return {
            "action": "run_native_optimizer",
            "target": "vigas",
            "pavimento": floor_name,
            "scope": sc,
            "elemento": elem_name,
            "applied": True,
            "otimizacao_aplicada": app_clicked,
        }

    raise ValueError(f"Target inválido: '{target}'. Use 'pilares' ou 'vigas'.")


# ==============================================================================
# 4. MOTOR DE DIAGNÓSTICO & PLANO INTERATIVO DE OTIMIZAÇÃO (NBR 6118)
# ==============================================================================

def diagnose_and_plan(
    drv: EberickDriver,
    project_dir: Optional[str] = None,
    floors: Optional[List[str]] = None,
    max_pillar_taxa_pct: float = 2.5,
    round_h_cm: float = 5.0,
    include_rebar_tuning: bool = True,
) -> Dict[str, Any]:
    """
    Analisa a estrutura processada (erros ELU + flechas ELS + taxas de armadura/esbeltez)
    e constrói um plano priorizado e interativo de ações corretivas e de otimização,
    sem modificar nada no projeto (100% somente-leitura!).
    """
    check_abort()
    floors_info = list_floors_detailed(drv)
    all_floor_names = [p["nome"] for p in floors_info["pavimentos"]]
    target_floors = floors or all_floor_names
    tf_low = {f.strip().lower() for f in target_floors}

    # 1. ELU Sizing Errors
    sizing_errs = drv.get_sizing_errors(close_after=True)
    err_list = sizing_errs.get("errors") or []

    # 2. ELS Deflections & Diagnostic HTML (if project_dir provided)
    diag = None
    docs_dir = find_project_docs_dir(project_dir) if project_dir else None
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))

    # 3. Pillar steel ratios, slenderness & allowed bars
    pil_data = extract_pillars_prumada(drv)

    # 4. Current beam & pillar geometry (via fast CRQ export of target floors!)
    geo_search = search_elements(
        drv=drv,
        floors=target_floors,
        include_sublevels=False,
        elem_types=["viga", "pilar", "pilar_fundacao"],
    )
    beam_geo: Dict[Tuple[str, str], Dict[str, Any]] = {}
    pillar_geo: Dict[str, Dict[str, Any]] = {}
    for el in geo_search.get("elementos") or []:
        if el["tipo"] == "viga":
            beam_geo[(el["pavimento"].lower(), el["nome"].upper())] = el["geometria"]
        elif el["tipo"] in ("pilar", "pilar_fundacao"):
            # Keep largest/ground-most section or first seen
            pillar_geo.setdefault(el["nome"].upper(), el["geometria"])

    # Aggregate beam problems by (floor, beam) so we propose ONE unified section upgrade per beam!
    beam_issues: Dict[Tuple[str, str], Dict[str, Any]] = {}
    actions: List[Dict[str, Any]] = []

    # Helper to find which floor a beam error belongs to when tree didn't include floor name
    def _guess_beam_floors(bname_up: str, hint_pav: str) -> List[str]:
        if hint_pav and hint_pav.lower() in tf_low:
            return [hint_pav]
        # Match against Diagnostico ELU error floors (floors where Vigas erros > 0)
        if diag:
            err_fls = [
                d["pavimento"] for d in diag.get("dimensionamento", [])
                if d["tipo"].lower().startswith("viga") and d["erros"] > 0 and d["pavimento"].lower() in tf_low
            ]
            if err_fls:
                return [f for f in err_fls if (f.lower(), bname_up) in beam_geo] or err_fls
        return [f for f in target_floors if (f.lower(), bname_up) in beam_geo][:1]

    for er in err_list:
        cat = (er.get("categoria") or er.get("pavimento") or "").lower()
        el_name = er["elemento"].strip()
        err_txt = er["erro"]
        dets = er.get("detalhes") or []

        if "viga" in cat or re.match(r"^V[A-Z]?\d+$", el_name, re.I):
            for fl in _guess_beam_floors(el_name.upper(), er.get("pavimento", "")):
                key = (fl, el_name.upper())
                rec = beam_issues.setdefault(key, {"elu_errors": [], "els_ratios": [], "els_msgs": []})
                rec["elu_errors"].append(err_txt + ((" [" + "; ".join(dets) + "]") if dets else ""))
        elif "escada" in cat:
            actions.append({
                "prioridade": 1,
                "categoria": "CRITICA_ELU",
                "pavimento": er.get("pavimento") or "-",
                "elemento": el_name,
                "tipo": "escada",
                "acao": "manual_review",
                "motivo": err_txt,
                "atual": None,
                "proposto": "Aumentar espessura da escada (+2 a +3 cm) ou verificar apoios/engastes no croqui.",
                "parametros": {},
            })
        elif "continuidade" in cat:
            actions.append({
                "prioridade": 1,
                "categoria": "CRITICA_ELU",
                "pavimento": er.get("pavimento") or "-",
                "elemento": el_name,
                "tipo": "laje_continuidade",
                "acao": "manual_review",
                "motivo": err_txt,
                "atual": None,
                "proposto": "Aumentar espessura das lajes adjacentes, revisar engaste/continuidade ou liberar bitola negativa maior.",
                "parametros": {},
            })
        elif "sapata" in cat or el_name.upper().startswith("S"):
            actions.append({
                "prioridade": 1,
                "categoria": "CRITICA_ELU",
                "pavimento": er.get("pavimento") or "-",
                "elemento": el_name,
                "tipo": "sapata",
                "acao": "manual_review",
                "motivo": err_txt,
                "atual": None,
                "proposto": "Aumentar base/altura da sapata ou profundidade de assentamento (cota) para atender deslizamento/tensão.",
                "parametros": {},
            })

    # Attach ELS-DEF beam deflections from Diagnostico_estrutura.html
    if diag:
        for fl_row in diag.get("flechas_els") or []:
            cat_l = (fl_row.get("categoria") or "").lower()
            if "(vigas)" not in cat_l:
                continue
            fl = fl_row.get("pavimento", "")
            if fl.lower() not in tf_low:
                continue
            bname = fl_row["elemento"].strip().split()[0].upper()
            rel_cur = _parse_ratio_denom(fl_row.get("relacao", ""))
            rel_lim = _parse_ratio_denom(fl_row.get("limite", ""))
            rec = beam_issues.setdefault((fl, bname), {"elu_errors": [], "els_ratios": [], "els_msgs": []})
            rec["els_msgs"].append(f"{fl_row['categoria']}: {fl_row['flecha_cm']} cm ({fl_row['relacao']} vs {fl_row['limite']})")
            if rel_cur and rel_lim and rel_cur > 0 and rel_lim > rel_cur:
                # f_atual / f_lim = rel_lim / rel_cur
                rec["els_ratios"].append(rel_lim / rel_cur)

    # Convert beam_issues into concrete `edit_beam_section` actions!
    for (fl, bname), info in sorted(beam_issues.items()):
        g = beam_geo.get((fl.lower(), bname)) or {}
        bw_raw = g.get("bw_cm")
        h_raw = g.get("h_cm")
        cur_bw = float(bw_raw[0] if isinstance(bw_raw, list) and bw_raw else (bw_raw or 15.0))
        cur_h = float(h_raw[0] if isinstance(h_raw, list) and h_raw else (h_raw or 30.0))

        has_elu = bool(info["elu_errors"])
        elu_joined = " | ".join(info["elu_errors"])
        has_d12 = "d12" in elu_joined.lower()
        has_d16 = "d16" in elu_joined.lower()
        max_els_ratio = max(info["els_ratios"]) if info["els_ratios"] else 1.0

        prop_bw = cur_bw
        prop_h = cur_h

        if has_d12:
            # Compression strut crushing: need wider bw (+3..5 cm, min 15) AND taller h (+10 cm)
            prop_bw = max(15.0, cur_bw + 3.0)
            prop_h = _ceil_step(cur_h + 10.0, round_h_cm)
        if has_d16:
            # High CG / rebar congestion: taller h (+10 cm) and wider bw if narrow (<15 cm)
            if cur_bw < 15.0:
                prop_bw = max(prop_bw, 15.0)
            prop_h = max(prop_h, _ceil_step(cur_h + 10.0, round_h_cm))
        if max_els_ratio > 1.05:
            # Stiffness scales as h^3 -> h_new = h * (f/f_lim)^(1/3) * 1.05 (cap +20 cm/step)
            h_els = _ceil_step(cur_h * (max_els_ratio ** (1.0 / 3.0)) * 1.05, round_h_cm)
            h_els = min(h_els, _ceil_step(cur_h + 20.0, round_h_cm))
            prop_h = max(prop_h, h_els)

        if prop_bw == cur_bw and prop_h == cur_h:
            continue

        prio = 1 if has_elu else 2
        cat_lbl = "CRITICA_ELU" if has_elu else "ALTA_ELS_DEF"
        motivos = []
        if info["elu_errors"]:
            motivos.append("ELU: " + "; ".join(info["elu_errors"][:2]))
        if info["els_msgs"]:
            motivos.append("ELS: " + "; ".join(info["els_msgs"][:2]))

        actions.append({
            "prioridade": prio,
            "categoria": cat_lbl,
            "pavimento": fl,
            "elemento": bname,
            "tipo": "viga",
            "acao": "edit_beam_section",
            "motivo": " | ".join(motivos),
            "atual": f"{cur_bw:.0f}x{cur_h:.0f} cm",
            "proposto": f"{prop_bw:.0f}x{prop_h:.0f} cm",
            "parametros": {
                "floor_name": fl,
                "beam_name": bname,
                "bw_cm": prop_bw if prop_bw != cur_bw else None,
                "h_cm": prop_h if prop_h != cur_h else None,
            },
        })

    # Analyze Pillars (Erro D09, high steel ratio > max_pillar_taxa_pct, or rebar decongestion!)
    for p in pil_data.get("pilares") or []:
        pname = p["pilar"]
        lances = p.get("lances") or []
        p_errs = [f"{l['lance']}: {l['erro']}" for l in lances if l.get("erro")]
        max_taxa = max((l["taxa_armadura_pct"] for l in lances if l.get("taxa_armadura_pct") is not None), default=0.0)
        max_esb = max((l["esbeltez"] for l in lances if l.get("esbeltez") is not None), default=0.0)
        g = pillar_geo.get(pname.upper()) or {}
        if g.get("secao_tipo") == "circular":
            continue  # Skip rectangular b/h rules for circular piles/columns

        cur_b = float(g.get("b_cm") or 14.0)
        cur_h = float(g.get("h_cm") or 30.0)

        if p_errs or max_taxa > max_pillar_taxa_pct:
            # Increase smaller side b first (improves slenderness & concrete area while respecting b <= h!)
            new_b = min(cur_h, max(15.0, cur_b + (5.0 if (p_errs or max_taxa >= 3.2) else 3.0)))
            new_h = cur_h if (new_b > cur_b and max_taxa < 3.5) else _ceil_step(cur_h + 10.0, 5.0)
            if new_b > new_h:
                new_h = new_b
            prio = 1 if p_errs else 3
            actions.append({
                "prioridade": prio,
                "categoria": "CRITICA_ELU" if p_errs else "MEDIA_TAXA_ACO",
                "pavimento": "Prumada",
                "elemento": pname,
                "tipo": "pilar",
                "acao": "edit_pillar_section",
                "motivo": ("; ".join(p_errs) if p_errs else f"Taxa de armadura alta ({max_taxa:.2f}% > {max_pillar_taxa_pct:.2f}%, esbeltez máx {max_esb:.1f})"),
                "atual": f"{cur_b:.0f}x{cur_h:.0f} cm",
                "proposto": f"{new_b:.0f}x{new_h:.0f} cm",
                "parametros": {
                    "pillar_name": pname,
                    "b_cm": new_b if new_b != cur_b else None,
                    "h_cm": new_h if new_h != cur_h else None,
                },
            })
        elif include_rebar_tuning:
            # Check if any lance has congested thin bars (>= 6 bars on H side) AND Eberick already allows larger diameter with fewer bars!
            for idx_l, l in enumerate(lances):
                h_sel = (l.get("armadura_H") or {}).get("selecionada") or ""
                h_opts = (l.get("armadura_H") or {}).get("permitidas") or []
                m_cur = re.match(r"(\d+)\s*ø\s*([\d.]+)", h_sel.strip())
                if m_cur and int(m_cur.group(1)) >= 6 and len(h_opts) > 1:
                    # Pick an allowed option with fewer bars (reduces congestion!)
                    better = None
                    for opt in h_opts:
                        m_o = re.match(r"(\d+)\s*ø\s*([\d.]+)", opt.strip())
                        if m_o and int(m_o.group(1)) < int(m_cur.group(1)):
                            better = opt
                            break
                    if better:
                        actions.append({
                            "prioridade": 4,
                            "categoria": "OTIMIZACAO_BITOLA",
                            "pavimento": f"Prumada ({l['lance']})",
                            "elemento": pname,
                            "tipo": "pilar",
                            "acao": "set_element_rebar",
                            "motivo": f"Descongestionar armadura em {l['lance']} ({h_sel} -> {better}, taxa={l.get('taxa_armadura_pct')}%)",
                            "atual": h_sel,
                            "proposto": better,
                            "parametros": {
                                "elem_type": "pilar",
                                "elem_name": pname,
                                "target": "armadura_H",
                                "row_index": idx_l,
                                "new_value": better,
                            },
                        })
                        break  # 1 suggestion per pillar

    # Sort by priority, then floor, then element name
    actions.sort(key=lambda a: (a["prioridade"], a["pavimento"], a["elemento"]))
    for i, act in enumerate(actions, 1):
        act["id"] = f"A{i}"

    snapshot = {
        "erros_elu_total": len(err_list),
        "flechas_els_fora_limite": len(diag["flechas_els"]) if diag else None,
        "pilar_taxa_max_pct": max(
            (l["taxa_armadura_pct"] for p in pil_data.get("pilares", []) for l in p.get("lances", []) if l.get("taxa_armadura_pct") is not None),
            default=None,
        ),
        "espessura_media_cm": diag.get("espessura_media_cm") if diag else None,
    }

    return {
        "projeto": drv.get_project_name(),
        "snapshot": snapshot,
        "total_acoes": len(actions),
        "acoes": actions,
    }


def render_optimization_plan_md(plan: Dict[str, Any]) -> str:
    """Renderiza o plano de otimização priorizado em Markdown legível para revisão interativa."""
    snap = plan.get("snapshot") or {}
    md = [f"# Plano Interativo de Otimização Estrutural — {plan.get('projeto')}\n"]
    md.append("## Resumo do Estado Atual")
    md.append(
        f"- **Erros ELU:** `{snap.get('erros_elu_total')}` | "
        f"**Flechas ELS-DEF fora do limite:** `{snap.get('flechas_els_fora_limite')}` | "
        f"**Taxa máxima em pilares:** `{snap.get('pilar_taxa_max_pct')}%` | "
        f"**Espessura média:** `{snap.get('espessura_media_cm')} cm`\n"
    )
    if not plan.get("acoes"):
        md.append("Nenhuma ação corretiva ou de otimização pendente dentro dos critérios configurados.")
        return "\n".join(md) + "\n"

    md.append("## Ações Propostas (ordenadas por prioridade)")
    md.append("| ID | Prio | Pavimento | Elemento | Ação | Atual → Proposto | Motivo |")
    md.append("| :--- | :---: | :--- | :--- | :--- | :--- | :--- |")
    for a in plan["acoes"]:
        tr = f"`{a['atual']}` → **`{a['proposto']}`**" if a.get("atual") else str(a.get("proposto") or "-")
        md.append(
            f"| `{a['id']}` | P{a['prioridade']} | {a['pavimento']} | `{a['elemento']}` | "
            f"`{a['acao']}` | {tr} | {a['motivo']} |"
        )
    md.append(
        "\n> **Modo interativo:** para aplicar ações específicas com segurança, execute por exemplo:\n"
        "> `eberick-cli optimize run --ids A1,A2 --reprocess-preset completo --apply`"
    )
    return "\n".join(md) + "\n"


def run_optimization_cycle(
    drv: EberickDriver,
    project_dir: Optional[str] = None,
    floors: Optional[List[str]] = None,
    max_priority: int = 2,
    only_ids: Optional[List[str]] = None,
    max_pillar_taxa_pct: float = 2.5,
    round_h_cm: float = 5.0,
    reprocess_preset: str = "completo",
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Executa 1 iteração completa do ciclo interativo de otimização:
      1. Diagnóstico + Snapshot ANTES + geração do plano priorizado
      2. Filtra as ações executáveis (`only_ids` ou `prioridade <= max_priority`)
      3. Se `apply=False`: retorna preview (dry-run) sem modificar nada!
      4. Se `apply=True`: aplica cada ação aprovada -> dispara `Processar` (`reprocess_preset`)
         -> gera `Diagnóstico da estrutura` -> coleta Snapshot DEPOIS e compara a convergência!
    """
    plan = diagnose_and_plan(
        drv,
        project_dir=project_dir,
        floors=floors,
        max_pillar_taxa_pct=max_pillar_taxa_pct,
        round_h_cm=round_h_cm,
    )
    want_ids = {i.strip().upper() for i in only_ids} if only_ids else None
    selected = []
    for a in plan["acoes"]:
        if a["acao"] == "manual_review":
            continue
        if want_ids is not None:
            if a["id"].upper() in want_ids:
                selected.append(a)
        elif a["prioridade"] <= max_priority:
            selected.append(a)

    if not apply:
        return {
            "action": "run_optimization_cycle",
            "mode": "dry-run",
            "projeto": plan["projeto"],
            "snapshot_antes": plan["snapshot"],
            "acoes_selecionadas": selected,
            "acoes_totais_plano": plan["acoes"],
            "markdown_plan": render_optimization_plan_md(plan),
        }

    executed = []
    for a in selected:
        check_abort()
        p = a["parametros"]
        try:
            if a["acao"] == "edit_beam_section":
                res = edit_beam_section(drv, recalculate=False, apply=True, **p)
            elif a["acao"] == "edit_pillar_section":
                res = edit_pillar_section(drv, recalculate=False, apply=True, **p)
            elif a["acao"] == "set_element_rebar":
                res = set_element_rebar(drv, apply=True, **p)
            else:
                res = {"skipped": True}
            executed.append({"id": a["id"], "elemento": a["elemento"], "status": "ok", "result": res})
        except Exception as e:
            executed.append({"id": a["id"], "elemento": a["elemento"], "status": "error", "error": str(e)})

    # Reprocess structure after applying structural edits!
    reproc = None
    if any(x["status"] == "ok" for x in executed) and reprocess_preset and reprocess_preset.lower() != "none":
        p_low = reprocess_preset.lower()
        defaults = {
            "portico": (True, False, False, False, False),
            "elu": (True, True, False, False, False),
            "els": (True, False, False, True, True),
            "completo": (True, True, True, True, True),
        }.get(p_low, (True, True, True, True, True))
        reproc = drv.process_structure(
            analise_estatica=defaults[0],
            dimensionar=defaults[1],
            verificar_redistribuicao=defaults[2],
            flechas_portico=defaults[3],
            flechas_portico_fissurada=True,
            flechas_lajes=defaults[4],
            flechas_lajes_fissurada=True,
            generate_diagnostico=True,
            apply=True,
        )

    # Collect AFTER snapshot
    errs_after = drv.get_sizing_errors(close_after=True)
    docs_dir = find_project_docs_dir(project_dir) if project_dir else None
    diag_after = None
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        diag_after = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))

    snap_after = {
        "erros_elu_total": errs_after.get("total_elements_with_errors"),
        "flechas_els_fora_limite": len(diag_after["flechas_els"]) if diag_after else None,
        "espessura_media_cm": diag_after.get("espessura_media_cm") if diag_after else None,
    }

    return {
        "action": "run_optimization_cycle",
        "mode": "applied",
        "projeto": plan["projeto"],
        "snapshot_antes": plan["snapshot"],
        "snapshot_depois": snap_after,
        "acoes_executadas": executed,
        "reprocessamento": reproc,
    }

