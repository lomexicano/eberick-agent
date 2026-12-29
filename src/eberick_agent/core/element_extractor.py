# -*- coding: utf-8 -*-
"""
eberick_agent.core.element_extractor - Extração detalhada ao vivo (e enriquecida via HTML)
de esforços, taxa de armadura, número de barras e TODAS as bitolas permitidas pelo Eberick
em cada elemento estrutural dimensionado:

  - Pilares em prumada (`PilarWindow` -> 'Pilares do projeto'):
      Por pilar e por lance: Esbeltez, Fd, Barras, Taxa de armadura (%), As efetivo (cm²),
      Mrd/Msd, Estribo, Erros (`Static id=2011`) + bitolas permitidas nos ComboBoxes da guia
      `Resultado`: `Armadura B` (`40527`), `Armadura H` (`40528`) e `Estribo centro` (`40532`).
  - Vigas (`VigaWindow` -> 'Vigas-<Pavimento>'):
      Por viga:
        * Guia `Nó` (armaduras negativas superiores + bitolas permitidas `40815` por apoio)
        * Guia `Vão` (armaduras positivas `40843` + porta-estribo `40845` + bitolas permitidas por trecho)
        * Guia `Cisalhamento` (estribos `40772` + nº ramos `40773` + opções permitidas por trecho)
      Enriquecimento automático opcional com HTML nativo (`*_Calculo.html` e `Diagnostico_estrutura.html`)
      para Md+, Md-, Vd, VRd2, % armadura, yLN, fissuração (mm) e flechas ELS-DEF!
  - Lajes (`LajeWindow` -> 'Lajes-<Pavimento>'):
      * Guia `Positiva`: por laje (`Edit id=1208`), Mdx+, Mdy+, As_calc (`Static id=410`) +
        bitolas permitidas em `Arm. X+` (`40204`) e `Arm. Y+` (`40206`).
      * Guia `Negativa`: por continuidade/apoio (`Edit id=1260`), Md, Md,yn, As_calc (`Static id=410`) +
        bitolas permitidas em `Arm. Negativa` (`1265`).
  - Fundações (`SapataWindow` / `BlocoWindow`):
      Por sapata/bloco: situação estruturada, carga F (tf), estacas, armaduras e erros (`Static id=2011`),
      com enriquecimento opcional de `Projeto_CargasFundacao.html`.
"""
import os
import re
from typing import Any, Dict, List, Optional, Tuple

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
from eberick_agent.core.report_parser import (
    find_project_docs_dir,
    parse_cargas_fundacao_html,
    parse_diagnostico_html,
    parse_vigas_calculo_dir,
)


# ==============================================================================
# Parsers dos painéis Static (Pilares id=2011, Lajes id=410, Sapatas/Blocos id=2011)
# ==============================================================================

def _fnum(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", s)
    return float(m.group(0).replace(",", ".")) if m else None


def parse_pilar_status_text(raw: str) -> Dict[str, Any]:
    """Faz parse estruturado do `Static id=2011` ('Situação do pilar') na janela PilarWindow."""
    out: Dict[str, Any] = {
        "raw_text": raw.strip(),
        "erro": None,
        "esbeltez": None,
        "Fd_tf": None,
        "barras": None,
        "taxa_armadura_pct": None,
        "As_efetivo_cm2": None,
        "Mrd_Msd": None,
        "estribo": None,
    }
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith("erro "):
            out["erro"] = s
        elif "esbeltez" in low:
            out["esbeltez"] = _fnum(s)
        elif low.startswith("fd"):
            out["Fd_tf"] = _fnum(s)
        elif low.startswith("barras"):
            out["barras"] = s.split("=", 1)[-1].strip() if "=" in s else s
        elif "taxa de armadura" in low:
            out["taxa_armadura_pct"] = _fnum(s)
        elif "as efetivo" in low:
            out["As_efetivo_cm2"] = _fnum(s)
        elif "mrd/msd" in low:
            out["Mrd_Msd"] = _fnum(s)
        elif low.startswith("estribo"):
            out["estribo"] = s.split("=", 1)[-1].strip() if "=" in s else s
    return out


def parse_laje_status_text(raw: str) -> Dict[str, Any]:
    """Faz parse estruturado do `Static id=410` na LajeWindow (tanto aba Positiva quanto Negativa)."""
    out: Dict[str, Any] = {
        "raw_text": raw.strip(),
        "positivos": {},
        "negativos": {},
        "continuidade": {},
    }
    section = None
    cur_dir = None
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if "momentos positivos" in low:
            section = "positivos"
            cur_dir = None
        elif "momentos negativos" in low:
            section = "negativos"
            cur_dir = None
        elif low.startswith("continuidade"):
            section = "continuidade"
            cur_dir = None
        elif section == "continuidade":
            if low.startswith("md,yn"):
                out["continuidade"]["Md_yn_kgfm_m"] = _fnum(s)
            elif low.startswith("md"):
                out["continuidade"]["Md_kgfm_m"] = _fnum(s)
            elif "as,calc" in low or "a's,calc" in low:
                out["continuidade"]["As_calc_cm2_m"] = _fnum(s)
            elif "ø" in s:
                out["continuidade"]["armadura"] = s
        elif section in ("positivos", "negativos"):
            if low.startswith("mdx"):
                cur_dir = "X"
                out[section]["X"] = {"Md_kgfm_m": _fnum(s)}
            elif low.startswith("mdy"):
                cur_dir = "Y"
                out[section]["Y"] = {"Md_kgfm_m": _fnum(s)}
            elif cur_dir and ("as,calc" in low or "a's,calc" in low):
                out[section][cur_dir]["As_calc_cm2_m"] = _fnum(s)
            elif cur_dir and "ø" in s:
                out[section][cur_dir]["armadura"] = s
    return out


def parse_foundation_status_text(raw: str) -> Dict[str, Any]:
    """Faz parse estruturado do `Static id=2011` de `SapataWindow` ou `BlocoWindow`."""
    out: Dict[str, Any] = {
        "raw_text": raw.strip(),
        "erro": None,
        "F_tf": None,
        "estacas": None,
        "armaduras": {},
    }
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    cur_key = None
    for s in lines:
        low = s.lower()
        if low.startswith("erro "):
            out["erro"] = s
            cur_key = None
        elif re.match(r"^f\s*=", low):
            out["F_tf"] = _fnum(s)
            cur_key = None
        elif "estaca" in low:
            out["estacas"] = s
            cur_key = None
        elif s.endswith(":"):
            cur_key = s[:-1].strip()
        elif cur_key:
            out["armaduras"][cur_key] = s
            cur_key = None
    return out


# ==============================================================================
# Helpers de navegação nas janelas OWL (`VigaWindow`, `PilarWindow`, `LajeWindow`, etc.)
# ==============================================================================

def _find_visible_child_by_class(parent_hwnd: int, cls_name: str) -> Optional[int]:
    found = []
    target = cls_name.lower()

    def cb(h, _):
        try:
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h).lower() == target:
                found.append(h)
        except Exception:
            pass

    win32gui.EnumChildWindows(parent_hwnd, cb, None)
    return found[0] if found else None


def _dismiss_popups():
    """Garante que nenhum ComboBox ou Edit inline permaneça aberto absorvendo o próximo clique."""
    try:
        send_keys("{ESC}", pause=0.03)
    except Exception:
        pass
    safe_sleep(0.05)


def _open_tree_element_window(drv: EberickDriver, floor_name: Optional[str], node_label: str, tab_prefix: str) -> str:
    """
    Abre (ou ativa, se já aberta) uma janela de dimensionamento pela árvore 'Edificação':
      - floor_name=None, node_label='Pilares em prumada', tab_prefix='Pilares do projeto'
      - floor_name='Baldrame', node_label='Vigas', tab_prefix='Vigas-Baldrame'
      - floor_name='Baldrame', node_label='Lajes', tab_prefix='Lajes-Baldrame'
      - floor_name='Baldrame', node_label='Sapatas', tab_prefix='Sapatas-Baldrame'
      - floor_name='Baldrame', node_label='Blocos', tab_prefix='Blocos-Baldrame'
    """
    check_abort()
    drv.ensure_project_open()
    drv._bring_to_front_maximized()
    _dismiss_popups()

    # Check if already open in MDI tabs!
    want_tab = tab_prefix.strip().lower()
    for title, tab in drv.list_croqui_tabs():
        if want_tab in title.strip().lower():
            r = tab.rectangle()
            if r.left > 5 and r.top > 5:
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            else:
                tab.select()
            safe_sleep(0.45)
            return title

    # Open via Edificação tree
    tv_w32 = drv.app_w32.window(handle=drv.tree_hwnd).wrapper_object()
    target_node = None

    if floor_name is None:
        rn = tv_w32.tree_root()
        while rn is not None:
            if (rn.text() or "").strip().lower() == node_label.strip().lower():
                target_node = rn
                break
            rn = rn.next_item() if hasattr(rn, "next_item") else None
    else:
        def find_fl(node):
            txt = (node.text() or "").strip()
            if txt.lower() == floor_name.strip().lower():
                return node
            if txt.lower() == "pavimentos":
                try:
                    node.expand()
                    safe_sleep(0.15)
                except Exception:
                    pass
            for ch in node.children():
                res = find_fl(ch)
                if res is not None:
                    return res
            return None

        rn = tv_w32.tree_root()
        fl_node = None
        while rn is not None and fl_node is None:
            fl_node = find_fl(rn)
            rn = rn.next_item() if hasattr(rn, "next_item") else None
        if fl_node is None:
            raise ValueError(f"Pavimento '{floor_name}' não encontrado na árvore Edificação.")
        try:
            fl_node.expand()
            safe_sleep(0.2)
        except Exception:
            pass
        for ch in fl_node.children():
            if (ch.text() or "").strip().lower() == node_label.strip().lower():
                target_node = ch
                break

    if target_node is None:
        raise ValueError(
            f"Nó '{node_label}'" + (f" sob '{floor_name}'" if floor_name else "") + " não encontrado na árvore Edificação."
        )

    target_node.ensure_visible()
    safe_sleep(0.15)

    tv_uia = drv.app_uia.window(handle=drv.tree_hwnd)
    min_top = 5
    if floor_name:
        for ti in tv_uia.descendants(control_type="TreeItem"):
            if (ti.window_text() or "").strip().lower() == floor_name.strip().lower():
                fr = ti.rectangle()
                if fr.left > 5 and fr.top > 5:
                    min_top = fr.top
                    break
    clicked = False
    for ti in tv_uia.descendants(control_type="TreeItem"):
        if (ti.window_text() or "").strip().lower() == node_label.strip().lower():
            r = ti.rectangle()
            if r.left > 5 and r.top >= min_top:
                mouse.double_click(coords=(r.mid_point().x, r.mid_point().y))
                clicked = True
                break
    if not clicked:
        target_node.click_input(double=True)
    safe_sleep(0.75)

    for title, _ in drv.list_croqui_tabs():
        if want_tab in title.strip().lower():
            return title
    return tab_prefix


def _list_visible_editors(container_hwnd: int) -> List[Tuple[str, int, Tuple[int, int, int, int], str, Optional[List[str]]]]:
    found = []

    def cb(h, _):
        try:
            if win32gui.IsWindowVisible(h):
                cls = win32gui.GetClassName(h)
                if cls in ("ComboBox", "Edit"):
                    cid = win32gui.GetDlgCtrlID(h)
                    r = win32gui.GetWindowRect(h)
                    txt = get_win_text(h).strip()
                    items = get_combo_items(h) if cls == "ComboBox" else None
                    if cls == "ComboBox" and not txt and items:
                        try:
                            cur_idx = win32gui.SendMessage(h, 0x0147, 0, 0)  # CB_GETCURSEL
                            if 0 <= cur_idx < len(items):
                                txt = items[cur_idx].strip()
                        except Exception:
                            pass
                    found.append((cls, cid, r, txt, items))
        except Exception:
            pass

    win32gui.EnumChildWindows(container_hwnd, cb, None)
    return found


def _probe_cell(
    container_hwnd: int,
    x: int,
    y: int,
    expect_id: Optional[int] = None,
    dismiss_after: bool = True,
) -> Tuple[Optional[str], Optional[int], str, Optional[List[str]]]:
    """
    Clica em (x, y) dentro de um TGrid16 com ativação inteligente em 2 etapas:
      - 1º clique seleciona a linha/célula (se outro editor estava aberto, fecha-o)
      - Se nenhum editor aparecer sob (x, y) (ou com `expect_id`), faz um 2º clique para ativar!
      - Se um ComboBox aparecer, lê texto + TODAS as opções via Win32 `CB_GETLBTEXT` e envia
        `{ESC}` (quando `dismiss_after=True`) para fechar o dropdown sem consumir o próximo clique!
    """
    def _pick(editors):
        if expect_id is not None:
            for e in editors:
                if e[1] == expect_id:
                    return e
        # Prefer editor whose rect contains (x, y)
        for e in editors:
            r = e[2]
            if r[0] - 8 <= x <= r[2] + 8 and r[1] - 8 <= y <= r[3] + 8:
                return e
        return None

    mouse.click(coords=(x, y))
    safe_sleep(0.08)
    hit = _pick(_list_visible_editors(container_hwnd))
    if hit is None:
        mouse.click(coords=(x, y))
        safe_sleep(0.08)
        hit = _pick(_list_visible_editors(container_hwnd))

    if hit is None:
        return (None, None, "", None)

    cls, cid, _, txt, items = hit
    if dismiss_after and cls == "ComboBox":
        _dismiss_popups()
    return (cls, cid, txt, items)


# ==============================================================================
# 1. EXTRATOR DE PILARES EM PRUMADA ('Pilares do projeto')
# ==============================================================================

def extract_pillars_prumada(drv: EberickDriver, max_pillars: int = 120) -> Dict[str, Any]:
    """
    Abre 'Pilares em prumada' ('Pilares do projeto') e extrai para cada pilar e cada lance:
      - Situação (`Static id=2011`): erro, esbeltez, Fd (tf), barras, taxa de armadura (%),
        As efetivo (cm²), Mrd/Msd, estribo
      - Bitolas permitidas nos ComboBoxes da aba 'Resultado':
        `Armadura B` (40527), `Armadura H` (40528), `Estribo centro` (40532)
    """
    tab = _open_tree_element_window(drv, None, "Pilares em prumada", "Pilares do projeto")
    pw = _find_visible_child_by_class(drv.main_hwnd, "PilarWindow")
    if not pw:
        raise RuntimeError("Janela 'PilarWindow' não encontrada após abrir 'Pilares em prumada'.")

    grid_l = drv._find_visible_ctrl(pw, 10102)
    grid_r = drv._find_visible_ctrl(pw, 10101)
    nt = drv._find_visible_ctrl(pw, 1100)
    st2011 = drv._find_visible_ctrl(pw, 2011)

    glr = win32gui.GetWindowRect(grid_l)
    gr = win32gui.GetWindowRect(grid_r)
    ntr = win32gui.GetWindowRect(nt)
    row_h = 20
    row0_y = glr[1] + 53
    max_vis_rows = max(1, (glr[3] - 20 - row0_y) // row_h + 1)

    # Activate 'Resultado' tab (4th tab in PilarWindow: Seção | Carga | Comprimentos e escalas | Resultado)
    _dismiss_popups()
    mouse.click(coords=(ntr[0] + 295, (ntr[1] + ntr[3]) // 2))
    safe_sleep(0.25)

    # Focus left grid at top
    mouse.click(coords=(glr[0] + 100, row0_y))
    safe_sleep(0.1)
    send_keys("^{HOME}", pause=0.05)
    safe_sleep(0.12)

    pillars_out = []
    seen_names = set()

    for pi in range(max_pillars):
        check_abort()
        _dismiss_popups()

        if pi < max_vis_rows:
            py = row0_y + pi * row_h
            _, _, pname, _ = _probe_cell(grid_l, glr[0] + 100, py, expect_id=1547, dismiss_after=False)
        else:
            # Scroll down 1 row past visible window
            py = row0_y + (max_vis_rows - 1) * row_h
            mouse.click(coords=(glr[0] + 100, py))
            safe_sleep(0.06)
            send_keys("{ESC}{DOWN}", pause=0.05)
            safe_sleep(0.12)
            _, _, pname, _ = _probe_cell(grid_l, glr[0] + 100, py, expect_id=1547, dismiss_after=False)

        if not pname or pname in seen_names:
            break
        seen_names.add(pname)
        _dismiss_popups()
        safe_sleep(0.08)

        # Walk all lances (rows) in right grid (10101) for this pillar
        lances = []
        seen_lances = set()
        for li in range(30):
            ly = gr[1] + 53 + li * row_h
            if ly > gr[3] - 18:
                break
            _, _, l_txt, _ = _probe_cell(grid_r, gr[0] + 75, ly, expect_id=1547, dismiss_after=False)
            if not l_txt or l_txt in seen_lances:
                break
            seen_lances.add(l_txt)
            _dismiss_popups()
            safe_sleep(0.05)

            # Read Static id=2011 for THIS specific lance!
            status_raw = get_win_text(st2011) if st2011 else ""
            parsed = parse_pilar_status_text(status_raw)

            arm_b_sel, arm_b_opts = None, []
            arm_h_sel, arm_h_opts = None, []
            est_sel, est_opts = None, []

            if not parsed.get("erro"):
                c1, _, t1, opts1 = _probe_cell(grid_r, gr[0] + 340, ly, expect_id=40527, dismiss_after=True)
                if c1 == "ComboBox":
                    arm_b_sel, arm_b_opts = t1, [o.strip() for o in (opts1 or [])]
                c2, _, t2, opts2 = _probe_cell(grid_r, gr[0] + 510, ly, expect_id=40528, dismiss_after=True)
                if c2 == "ComboBox":
                    arm_h_sel, arm_h_opts = t2, [o.strip() for o in (opts2 or [])]
                c3, _, t3, opts3 = _probe_cell(grid_r, gr[0] + 680, ly, expect_id=40532, dismiss_after=True)
                if c3 == "ComboBox":
                    est_sel, est_opts = t3, [o.strip() for o in (opts3 or [])]

            lances.append({
                "lance": l_txt,
                "erro": parsed["erro"],
                "esbeltez": parsed["esbeltez"],
                "Fd_tf": parsed["Fd_tf"],
                "barras": parsed["barras"],
                "taxa_armadura_pct": parsed["taxa_armadura_pct"],
                "As_efetivo_cm2": parsed["As_efetivo_cm2"],
                "Mrd_Msd": parsed["Mrd_Msd"],
                "estribo": parsed["estribo"],
                "armadura_B": {"selecionada": arm_b_sel, "permitidas": arm_b_opts},
                "armadura_H": {"selecionada": arm_h_sel, "permitidas": arm_h_opts},
                "estribo_opcoes": {"selecionada": est_sel, "permitidas": est_opts},
            })

        pillars_out.append({"pilar": pname, "lances": lances})

    _dismiss_popups()
    return {
        "tipo": "pilares_prumada",
        "tab": tab,
        "count": len(pillars_out),
        "pilares": pillars_out,
    }


# ==============================================================================
# 2. EXTRATOR DE VIGAS POR PAVIMENTO ('Vigas-<Pavimento>')
# ==============================================================================

def extract_beams_floor(
    drv: EberickDriver,
    floor_name: str,
    max_beams: int = 120,
    docs_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Abre 'Vigas-<floor_name>' e extrai para cada viga:
      - Guia `Nó`: apoios + armadura negativa superior selecionada e TODAS as bitolas permitidas (`40815`)
      - Guia `Vão`: trechos/vãos + armadura positiva selecionada/permitidas (`40843`) e porta-estribo (`40845`)
      - Guia `Cisalhamento`: estribos selecionados/permitidos (`40772`) e nº de ramos (`40773`)
      - Se `docs_dir` contiver `*_Vigas_<Viga>_Calculo.html` ou `Diagnostico_estrutura.html`,
        enriquece cada viga com esforços (Md, Vd, VRd2), taxa de aço (% armad.), fissuração (mm)
        e flechas ELS-DEF!
    """
    tab = _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
    vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
    if not vw:
        raise RuntimeError(f"Janela 'VigaWindow' não encontrada para '{floor_name}'.")

    grid_l = drv._find_visible_ctrl(vw, 997)
    grid_r = drv._find_visible_ctrl(vw, 998)
    nt = drv._find_visible_ctrl(vw, 1100)

    glr = win32gui.GetWindowRect(grid_l)
    gr = win32gui.GetWindowRect(grid_r)
    ntr = win32gui.GetWindowRect(nt)
    nty = (ntr[1] + ntr[3]) // 2
    row_h = 20
    row0_y = glr[1] + 53
    max_vis_rows = max(1, (glr[3] - 20 - row0_y) // row_h + 1)

    # Exact VigaWindow OWL_Notetab offsets (verified via live screenshot + scan):
    # Carga (+32), Barra (+76), Seção (+121), Nó (+164), Vão (+206), Cisalhamento (+264)
    TAB_NO_X = ntr[0] + 164
    TAB_VAO_X = ntr[0] + 206
    TAB_CIS_X = ntr[0] + 264

    # Optional offline HTML enrichment
    calc_by_beam = parse_vigas_calculo_dir(docs_dir) if docs_dir else {}
    els_by_beam: Dict[str, List[Dict[str, Any]]] = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        try:
            diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))
            for fl in diag.get("flechas_els") or []:
                if fl.get("pavimento", "").strip().lower() == floor_name.strip().lower():
                    els_by_beam.setdefault(fl["elemento"].strip().upper(), []).append(fl)
        except Exception:
            pass

    # Scroll left grid to top
    _dismiss_popups()
    mouse.click(coords=(glr[0] + 100, row0_y))
    safe_sleep(0.1)
    send_keys("^{HOME}", pause=0.05)
    safe_sleep(0.12)

    beams_out = []
    seen_names = set()

    for bi in range(max_beams):
        check_abort()
        _dismiss_popups()

        if bi < max_vis_rows:
            by = row0_y + bi * row_h
            _, _, bname, _ = _probe_cell(grid_l, glr[0] + 100, by, expect_id=1796, dismiss_after=False)
        else:
            by = row0_y + (max_vis_rows - 1) * row_h
            mouse.click(coords=(glr[0] + 100, by))
            safe_sleep(0.06)
            send_keys("{ESC}{DOWN}", pause=0.05)
            safe_sleep(0.12)
            _, _, bname, _ = _probe_cell(grid_l, glr[0] + 100, by, expect_id=1796, dismiss_after=False)

        if not bname or bname in seen_names:
            break
        seen_names.add(bname)
        _dismiss_popups()
        safe_sleep(0.08)

        # --- Guia Nó (armaduras negativas superiores: Edit 40810 + ComboBox 40815) ---
        mouse.click(coords=(TAB_NO_X, nty))
        safe_sleep(0.16)
        nos = []
        for ri in range(20):
            ry = gr[1] + 53 + ri * row_h
            if ry > gr[3] - 18:
                break
            _, _, apoio, _ = _probe_cell(grid_r, gr[0] + 75, ry, expect_id=40810, dismiss_after=False)
            if not apoio:
                break
            _dismiss_popups()
            c_neg, _, t_neg, opts_neg = _probe_cell(grid_r, gr[0] + 890, ry, expect_id=40815, dismiss_after=True)
            nos.append({
                "apoio": apoio,
                "as_neg_superior": {
                    "selecionada": t_neg if c_neg == "ComboBox" else None,
                    "permitidas": [o.strip() for o in (opts_neg or [])] if c_neg == "ComboBox" else [],
                },
            })

        # --- Guia Vão (armaduras positivas 40843 + porta-estribo 40845) ---
        _dismiss_popups()
        mouse.click(coords=(TAB_VAO_X, nty))
        safe_sleep(0.16)
        vaos = []
        for ri in range(20):
            ry = gr[1] + 53 + ri * row_h
            if ry > gr[3] - 18:
                break
            _, _, trecho_lbl, _ = _probe_cell(grid_r, gr[0] + 80, ry, expect_id=40840, dismiss_after=False)
            if not trecho_lbl:
                break
            _dismiss_popups()
            c_pos, _, t_pos, opts_pos = _probe_cell(grid_r, gr[0] + 640, ry, expect_id=40843, dismiss_after=True)
            c_sup, _, t_sup, opts_sup = _probe_cell(grid_r, gr[0] + 930, ry, expect_id=40845, dismiss_after=True)
            vaos.append({
                "trecho": trecho_lbl,
                "as_positiva": {
                    "selecionada": t_pos if c_pos == "ComboBox" else None,
                    "permitidas": [o.strip() for o in (opts_pos or [])] if c_pos == "ComboBox" else [],
                },
                "as_superior": {
                    "selecionada": t_sup if c_sup == "ComboBox" else None,
                    "permitidas": [o.strip() for o in (opts_sup or [])] if c_sup == "ComboBox" else [],
                },
            })

        # --- Guia Cisalhamento (estribos 40772 + nº ramos 40773) ---
        _dismiss_popups()
        mouse.click(coords=(TAB_CIS_X, nty))
        safe_sleep(0.16)
        estribos = []
        for ri in range(max(1, len(vaos) + 2)):
            ry = gr[1] + 53 + ri * row_h
            if ry > gr[3] - 18:
                break
            c_est, _, t_est, opts_est = _probe_cell(grid_r, gr[0] + 580, ry, expect_id=40772, dismiss_after=True)
            if c_est != "ComboBox":
                if ri >= len(vaos):
                    break
                continue
            c_ram, _, t_ram, opts_ram = _probe_cell(grid_r, gr[0] + 800, ry, expect_id=40773, dismiss_after=True)
            estribos.append({
                "trecho_idx": ri + 1,
                "estribo": {"selecionada": t_est, "permitidas": [o.strip() for o in (opts_est or [])]},
                "ramos": {
                    "selecionada": t_ram if c_ram == "ComboBox" else None,
                    "permitidas": [o.strip() for o in (opts_ram or [])] if c_ram == "ComboBox" else [],
                },
            })

        entry: Dict[str, Any] = {
            "viga": bname,
            "nos": nos,
            "vaos": vaos,
            "cisalhamento": estribos,
        }
        bkey = bname.strip().upper()
        if bkey in calc_by_beam:
            entry["esforcos_calculo_html"] = calc_by_beam[bkey]
        if bkey in els_by_beam:
            entry["flechas_els"] = els_by_beam[bkey]
        beams_out.append(entry)

    _dismiss_popups()
    return {
        "tipo": "vigas",
        "pavimento": floor_name,
        "tab": tab,
        "count": len(beams_out),
        "vigas": beams_out,
    }


# ==============================================================================
# 3. EXTRATOR DE LAJES POR PAVIMENTO ('Lajes-<Pavimento>')
# ==============================================================================

def extract_slabs_floor(
    drv: EberickDriver,
    floor_name: str,
    max_slabs: int = 120,
    docs_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Abre 'Lajes-<floor_name>' e extrai:
      - Guia `Positiva`: por laje (`Edit 1208`), Mdx+, Mdy+, As_calc (`Static 410`) +
        bitolas permitidas em `Arm. X+` (`40204`) e `Arm. Y+` (`40206`).
      - Guia `Negativa`: por continuidade/apoio (`Edit 1260`), Md, Md,yn, As_calc (`Static 410`) +
        bitolas permitidas em `Arm. Negativa` (`1265`).
    """
    tab = _open_tree_element_window(drv, floor_name, "Lajes", f"Lajes-{floor_name}")
    lw = _find_visible_child_by_class(drv.main_hwnd, "LajeWindow")
    if not lw:
        raise RuntimeError(f"Janela 'LajeWindow' não encontrada para '{floor_name}'.")

    grid = drv._find_visible_ctrl(lw, 10012) or _find_visible_child_by_class(lw, "TGrid16")
    mgr = win32gui.GetWindowRect(grid)
    nt = drv._find_visible_ctrl(lw, 1100)
    ntr = win32gui.GetWindowRect(nt)
    nty = (ntr[1] + ntr[3]) // 2
    st410 = drv._find_visible_ctrl(lw, 410)
    row_h = 20
    row0_y = mgr[1] + 53

    # Optional ELS deflection map
    els_by_slab: Dict[str, List[Dict[str, Any]]] = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        try:
            diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))
            for fl in diag.get("flechas_els") or []:
                if fl.get("pavimento", "").strip().lower() == floor_name.strip().lower():
                    els_by_slab.setdefault(fl["elemento"].strip().upper(), []).append(fl)
        except Exception:
            pass

    # --- 1) Guia Positiva ---
    _dismiss_popups()
    mouse.click(coords=(ntr[0] + 120, nty))
    safe_sleep(0.22)

    slabs_pos = []
    seen_pos = set()
    for si in range(max_slabs):
        check_abort()
        sy = row0_y + si * row_h
        if sy > mgr[3] - 18:
            break
        _, _, sname, _ = _probe_cell(lw, mgr[0] + 80, sy, expect_id=1208, dismiss_after=False)
        if not sname or sname in seen_pos:
            break
        seen_pos.add(sname)
        _dismiss_popups()
        safe_sleep(0.05)

        st_parsed = parse_laje_status_text(get_win_text(st410) if st410 else "")
        cx, _, tx, ox = _probe_cell(lw, mgr[0] + 600, sy, expect_id=40204, dismiss_after=True)
        cy, _, ty, oy = _probe_cell(lw, mgr[0] + 870, sy, expect_id=40206, dismiss_after=True)

        pos_x_arm = (st_parsed["positivos"].get("X") or {}).get("armadura")
        pos_y_arm = (st_parsed["positivos"].get("Y") or {}).get("armadura")
        entry: Dict[str, Any] = {
            "laje": sname,
            "esforcos": {
                "positivos": st_parsed["positivos"],
                "negativos": st_parsed["negativos"],
            },
            "armadura_pos_X": {
                "selecionada": (tx or pos_x_arm) if cx == "ComboBox" else pos_x_arm,
                "permitidas": [o.strip() for o in (ox or [])] if cx == "ComboBox" else [],
            },
            "armadura_pos_Y": {
                "selecionada": (ty or pos_y_arm) if cy == "ComboBox" else pos_y_arm,
                "permitidas": [o.strip() for o in (oy or [])] if cy == "ComboBox" else [],
            },
        }
        skey = sname.strip().upper()
        if skey in els_by_slab:
            entry["flechas_els"] = els_by_slab[skey]
        slabs_pos.append(entry)

    # --- 2) Guia Negativa (continuidades sobre vigas/apoios) ---
    _dismiss_popups()
    mouse.click(coords=(ntr[0] + 310, nty))
    safe_sleep(0.22)

    negativas = []
    seen_neg = set()
    for ni in range(max_slabs):
        check_abort()
        ny = row0_y + ni * row_h
        if ny > mgr[3] - 18:
            break
        _, _, apoio, _ = _probe_cell(lw, mgr[0] + 80, ny, expect_id=1260, dismiss_after=False)
        if not apoio:
            break
        _dismiss_popups()
        safe_sleep(0.05)
        st_neg = parse_laje_status_text(get_win_text(st410) if st410 else "")
        cn, _, tn, on = _probe_cell(lw, mgr[0] + 800, ny, expect_id=1265, dismiss_after=True)
        sig = (apoio, tn, st_neg["continuidade"].get("Md_kgfm_m"))
        if sig in seen_neg and ni > 0:
            break
        seen_neg.add(sig)
        negativas.append({
            "apoio": apoio,
            "continuidade": st_neg["continuidade"],
            "armadura_negativa": {
                "selecionada": tn if cn == "ComboBox" else None,
                "permitidas": [o.strip() for o in (on or [])] if cn == "ComboBox" else [],
            },
        })

    _dismiss_popups()
    return {
        "tipo": "lajes",
        "pavimento": floor_name,
        "tab": tab,
        "count": len(slabs_pos),
        "lajes": slabs_pos,
        "negativas": negativas,
    }


# ==============================================================================
# 4. EXTRATOR DE FUNDAÇÕES (SAPATAS / BLOCOS)
# ==============================================================================

def extract_foundations_floor(
    drv: EberickDriver,
    floor_name: str,
    kind: str = "Sapatas",
    max_items: int = 80,
    docs_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Extrai situação estruturada, carga, armaduras e erros (`Static id=2011`) de Sapatas ou Blocos."""
    cls_map = {"sapatas": ("SapataWindow", 40710), "blocos": ("BlocoWindow", 40165)}
    k_low = kind.strip().lower()
    win_cls, edit_id = cls_map.get(k_low, ("SapataWindow", 40710))
    tab = _open_tree_element_window(drv, floor_name, kind, f"{kind}-{floor_name}")
    fw = _find_visible_child_by_class(drv.main_hwnd, win_cls)
    if not fw:
        return {"tipo": k_low, "pavimento": floor_name, "tab": tab, "count": 0, "elementos": []}

    grid = drv._find_visible_ctrl(fw, 10101) or _find_visible_child_by_class(fw, "TGrid16")
    st2011 = drv._find_visible_ctrl(fw, 2011)
    gr = win32gui.GetWindowRect(grid)
    row_h = 20
    row0_y = gr[1] + 53

    cargas_map = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Projeto_CargasFundacao.html")):
        for row in parse_cargas_fundacao_html(os.path.join(docs_dir, "Projeto_CargasFundacao.html")):
            cargas_map[row["elemento"].upper()] = row

    _dismiss_popups()
    items = []
    seen = set()
    for idx in range(max_items):
        check_abort()
        ry = row0_y + idx * row_h
        if ry > gr[3] - 18:
            break
        _, _, ename, _ = _probe_cell(fw, gr[0] + 95, ry, expect_id=edit_id, dismiss_after=False)
        if not ename or ename in seen:
            break
        seen.add(ename)
        _dismiss_popups()
        safe_sleep(0.05)

        raw_st = get_win_text(st2011).strip() if st2011 else ""
        parsed = parse_foundation_status_text(raw_st)
        entry: Dict[str, Any] = {
            "elemento": ename,
            "erro": parsed["erro"],
            "F_tf": parsed["F_tf"],
            "estacas": parsed["estacas"],
            "armaduras": parsed["armaduras"],
            "situacao_raw": raw_st,
        }
        if ename.upper() in cargas_map:
            entry["cargas_html"] = cargas_map[ename.upper()]
        items.append(entry)

    _dismiss_popups()
    return {"tipo": k_low, "pavimento": floor_name, "tab": tab, "count": len(items), "elementos": items}


# ==============================================================================
# 5. ORQUESTRADOR COMPLETO + RELATÓRIO DETALHADO EM MARKDOWN
# ==============================================================================

def extract_all_elements(
    drv: EberickDriver,
    floors: Optional[List[str]] = None,
    types: Optional[List[str]] = None,
    project_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Extrai em lote todos os elementos solicitados (`pilares`, `vigas`, `lajes`, `sapatas`, `blocos`)
    nos pavimentos informados (ou em todos os pavimentos detectados na árvore Edificação).
    """
    wanted = [t.strip().lower() for t in (types or ["pilares", "vigas", "lajes", "sapatas", "blocos"])]
    docs_dir = find_project_docs_dir(project_dir) if project_dir else None

    if not floors:
        floors = [p["nome"] for p in drv.list_floors().get("pavimentos", [])]

    out: Dict[str, Any] = {
        "project": drv.get_project_name(),
        "floors": floors,
        "docs_dir": docs_dir,
        "pilares": None,
        "vigas": [],
        "lajes": [],
        "fundacoes": [],
        "warnings": [],
    }

    if "pilares" in wanted:
        try:
            out["pilares"] = extract_pillars_prumada(drv)
        except Exception as e:
            out["warnings"].append(f"Pilares em prumada: {e}")

    for fl in floors:
        if "vigas" in wanted:
            try:
                out["vigas"].append(extract_beams_floor(drv, fl, docs_dir=docs_dir))
            except Exception as e:
                out["warnings"].append(f"Vigas ({fl}): {e}")
        if "lajes" in wanted:
            try:
                out["lajes"].append(extract_slabs_floor(drv, fl, docs_dir=docs_dir))
            except Exception as e:
                out["warnings"].append(f"Lajes ({fl}): {e}")
        if "sapatas" in wanted:
            try:
                res = extract_foundations_floor(drv, fl, "Sapatas", docs_dir=docs_dir)
                if res.get("count", 0) > 0:
                    out["fundacoes"].append(res)
            except Exception:
                pass
        if "blocos" in wanted:
            try:
                res = extract_foundations_floor(drv, fl, "Blocos", docs_dir=docs_dir)
                if res.get("count", 0) > 0:
                    out["fundacoes"].append(res)
            except Exception:
                pass

    return out


def render_detailed_elements_md(data: Dict[str, Any]) -> str:
    """Renderiza em Markdown claro os esforços, taxas de aço, nº barras e bitolas permitidas."""
    proj = data.get("project") or "Projeto Eberick"
    md = [f"# Relatório Detalhado de Elementos Dimensionados — {proj}\n"]

    pil = data.get("pilares")
    if pil and pil.get("pilares"):
        md.append("## 1. Pilares em Prumada")
        md.append("| Pilar | Lance | Fd (tf) | Esbeltez | Barras / Erro | Taxa (%) | As (cm²) | Mrd/Msd | Bitolas Permitidas (B / H) |")
        md.append("| :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- |")
        for p in pil["pilares"]:
            for l in p["lances"]:
                bar_or_err = f"**{l['erro']}**" if l.get("erro") else (l.get("barras") or "-")
                b_opts = ", ".join(l["armadura_B"]["permitidas"]) or "-"
                h_opts = ", ".join(l["armadura_H"]["permitidas"]) or "-"
                opts_str = f"B: [{b_opts}] ; H: [{h_opts}]" if (b_opts != "-" or h_opts != "-") else "-"
                md.append(
                    f"| `{p['pilar']}` | `{l['lance']}` | {l.get('Fd_tf') if l.get('Fd_tf') is not None else '-'} | "
                    f"{l.get('esbeltez') if l.get('esbeltez') is not None else '-'} | {bar_or_err} | "
                    f"{l.get('taxa_armadura_pct') if l.get('taxa_armadura_pct') is not None else '-'} | "
                    f"{l.get('As_efetivo_cm2') if l.get('As_efetivo_cm2') is not None else '-'} | "
                    f"{l.get('Mrd_Msd') if l.get('Mrd_Msd') is not None else '-'} | {opts_str} |"
                )

    for vblk in data.get("vigas") or []:
        if not vblk.get("vigas"):
            continue
        md.append(f"\n## 2. Vigas — {vblk['pavimento']}")
        for v in vblk["vigas"]:
            md.append(f"\n### Viga `{v['viga']}`")
            if v["vaos"]:
                md.append("- **Armadura Positiva (Guia Vão):**")
                for vao in v["vaos"]:
                    p_sel = vao["as_positiva"]["selecionada"] or "-"
                    p_opts = ", ".join(vao["as_positiva"]["permitidas"]) or "-"
                    s_sel = vao["as_superior"]["selecionada"] or "-"
                    s_opts = ", ".join(vao["as_superior"]["permitidas"]) or "-"
                    md.append(
                        f"  - Trecho `{vao['trecho']}`: Positiva **`{p_sel}`** *(permitidas: `{p_opts}`)* | "
                        f"Porta-estribo: `{s_sel}` *(permitidas: `{s_opts}`)*"
                    )
            neg_lines = [n for n in v["nos"] if n["as_neg_superior"]["selecionada"]]
            if neg_lines:
                md.append("- **Armadura Negativa Superior (Guia Nó):**")
                for n in neg_lines:
                    n_sel = n["as_neg_superior"]["selecionada"]
                    n_opts = ", ".join(n["as_neg_superior"]["permitidas"]) or "-"
                    md.append(f"  - Apoio `{n['apoio']}`: **`{n_sel}`** *(permitidas: `{n_opts}`)*")
            if v["cisalhamento"]:
                md.append("- **Estribos (Guia Cisalhamento):**")
                for c in v["cisalhamento"]:
                    e_sel = c["estribo"]["selecionada"] or "-"
                    e_opts = ", ".join(c["estribo"]["permitidas"]) or "-"
                    ram = c["ramos"]["selecionada"] or "-"
                    r_opts = ", ".join(c["ramos"]["permitidas"]) or "-"
                    md.append(f"  - Trecho {c['trecho_idx']}: **`{e_sel}`** ({ram} ramos; opções ramos: `{r_opts}`) *(permitidas: `{e_opts}`)*")
            calc = v.get("esforcos_calculo_html")
            if calc:
                for cv in calc.get("vaos") or []:
                    md.append(
                        f"  - *Cálculo HTML (Vão {cv['trecho']}):* {cv.get('bw_cm')}x{cv.get('h_cm')} cm | "
                        f"Md={cv.get('Md_kgfm')} kgf·m | As={cv.get('As_final_cm2')} cm² | "
                        f"Taxa={cv.get('taxa_armadura_pct')}% | yLN={cv.get('yLN_cm')} cm | fiss={cv.get('fissura_mm')} mm"
                    )
                for cc in calc.get("cisalhamento") or []:
                    md.append(
                        f"  - *Cisalhamento HTML (Vão {cc['trecho']}):* Vd={cc.get('Vd_tf')} tf | "
                        f"VRd2={cc.get('VRd2_tf')} tf | Vd/VRd2={cc.get('relacao_Vd_VRd2')}"
                    )
            if v.get("flechas_els"):
                for fl in v["flechas_els"]:
                    md.append(
                        f"  - **Alerta ELS-DEF ({fl['categoria']}):** flecha `{fl['flecha_cm']} cm` (`{fl['relacao']}`, limite `{fl['limite']}`)"
                    )

    for lblk in data.get("lajes") or []:
        if not lblk.get("lajes") and not lblk.get("negativas"):
            continue
        md.append(f"\n## 3. Lajes — {lblk['pavimento']}")
        if lblk.get("lajes"):
            md.append("### Armaduras Positivas")
            md.append("| Laje | Mdx+ / Asx+ | Arm. X+ (permitidas) | Mdy+ / Asy+ | Arm. Y+ (permitidas) |")
            md.append("| :--- | :--- | :--- | :--- | :--- |")
            for l in lblk["lajes"]:
                px = l["esforcos"]["positivos"].get("X", {})
                py = l["esforcos"]["positivos"].get("Y", {})
                ax_opts = ", ".join(l["armadura_pos_X"]["permitidas"]) or "-"
                ay_opts = ", ".join(l["armadura_pos_Y"]["permitidas"]) or "-"
                md.append(
                    f"| `{l['laje']}` | {px.get('Md_kgfm_m','-')} / {px.get('As_calc_cm2_m','-')} | "
                    f"`{l['armadura_pos_X']['selecionada'] or '-'}` [{ax_opts}] | "
                    f"{py.get('Md_kgfm_m','-')} / {py.get('As_calc_cm2_m','-')} | "
                    f"`{l['armadura_pos_Y']['selecionada'] or '-'}` [{ay_opts}] |"
                )
        if lblk.get("negativas"):
            md.append("\n### Armaduras Negativas (Continuidades)")
            md.append("| Apoio | Md / Md,yn (kgf·m/m) | As,calc (cm²/m) | Arm. Negativa (permitidas) |")
            md.append("| :--- | :--- | ---: | :--- |")
            for n in lblk["negativas"]:
                ct = n.get("continuidade") or {}
                an_opts = ", ".join(n["armadura_negativa"]["permitidas"]) or "-"
                md.append(
                    f"| `{n['apoio']}` | {ct.get('Md_kgfm_m','-')} / {ct.get('Md_yn_kgfm_m','-')} | "
                    f"{ct.get('As_calc_cm2_m','-')} | "
                    f"`{n['armadura_negativa']['selecionada'] or '-'}` [{an_opts}] |"
                )

    for fblk in data.get("fundacoes") or []:
        if fblk.get("elementos"):
            md.append(f"\n## 4. Fundações ({fblk['tipo'].title()}) — {fblk['pavimento']}")
            for el in fblk["elementos"]:
                if el.get("erro"):
                    md.append(f"- **`{el['elemento']}`:** **{el['erro']}**")
                else:
                    arm_txt = " | ".join(f"{k}: `{v}`" for k, v in (el.get("armaduras") or {}).items())
                    md.append(
                        f"- **`{el['elemento']}`:** F = `{el.get('F_tf')} tf`"
                        + (f" ({el['estacas']})" if el.get("estacas") else "")
                        + (f" — {arm_txt}" if arm_txt else "")
                    )

    return "\n".join(md) + "\n"
