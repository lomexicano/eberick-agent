# -*- coding: utf-8 -*-
"""
eberick_agent.core.element_extractor - Extração detalhada ao vivo (e enriquecida via HTML/DXF)
de esforços, taxa de armadura, número de barras, deslocamentos e TODAS as bitolas permitidas
pelo Eberick em cada elemento estrutural dimensionado:

  - Pilares em prumada (`PilarWindow` -> 'Pilares do projeto'):
      Garante que a guia `Resultado` esteja ativa (evitando 'Otimização seção' ou
      'Uniformização armadura'), suporta rolagem acima de 13 pilares e seções circulares.
      Extrai: Esbeltez, Fd, Barras, Taxa (%), As efetivo, Mrd/Msd, Estribo, Erros (`Static 2011`)
      + bitolas permitidas em `Armadura B` (`40527`), `Armadura H` (`40528`) e `Estribo` (`40532`).
  - Vigas (`VigaWindow` -> 'Vigas-<Pavimento>'):
      Garante que o modo `Trechos (Alt+S)` (`Button id=10415`) esteja ativado, suporta rolagem
      acima de 13 vigas e verifica explicitamente as guias `Nó` (`40810`/`40815`), `Vão`
      (`40840`/`40843`/`40845`) e `Cisalhamento` (`40772`/`40773`).
  - Deslocamentos de Vigas (`Deslocamentos (Alt+X)` + `GDWG` DXF):
      Abre `Deslocamentos-Vigas-<Pavimento>`, captura a árvore flutuante de 'Flechas excessivas'
      e 'Viga(s) com erro(s)', exporta a planta/tabela via `GDWG` (DXF AutoCAD 2018) e extrai
      TODOS os vãos (Imediatos, Recalculados, Diferidos, Total, Variação EI % e flag `excessivo`).
  - Lajes (`LajeWindow` -> 'Lajes-<Pavimento>'):
      Guia `Positiva` (por laje `Edit 1208`, Mdx+, Mdy+, As_calc + bitolas `40204`/`40206`)
      e Guia `Negativa` (por continuidade `Edit 1260`, Md, Md,yn, As_calc + bitolas `1265`).
  - Escadas (`EscadaWindow` -> 'Escadas-<Pavimento>'):
      Por escada (`Edit 40338`) e lance/patamar (`Edit 1101`), situação, esforços e erros (`Static 410`).
  - Fundações (`SapataWindow` / `BlocoWindow`):
      Por sapata/bloco: situação estruturada, carga F (tf), estacas, armaduras e erros (`Static 2011`).
"""
import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import win32con
import win32gui
import win32process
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
    parse_deflections_dxf,
    parse_diagnostico_html,
    parse_vigas_calculo_dir,
)


# ==============================================================================
# Parsers dos painéis Static (Pilares 2011, Lajes/Escadas 410, Sapatas/Blocos 2011)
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
    """Faz parse estruturado do `Static id=410` em LajeWindow / EscadaWindow."""
    out: Dict[str, Any] = {
        "raw_text": raw.strip(),
        "erro": None,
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
        if low.startswith("erro "):
            out["erro"] = s
        elif "momentos positivos" in low:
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
# Helpers de navegação nas janelas OWL + Rolagem Dinâmica (>13 linhas)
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
    """Abre (ou ativa, se já aberta) uma janela de dimensionamento pela árvore 'Edificação'."""
    check_abort()
    drv.ensure_project_open()
    drv._bring_to_front_maximized()
    drv.close_floating_owl_windows()
    _dismiss_popups()

    want_tab = tab_prefix.strip().lower()
    # Prefer exact tab title match first (avoids matching 'Deslocamentos-Vigas-Laje 1' when looking for 'Vigas-Laje 1'!)
    open_tabs = drv.list_croqui_tabs()
    match_tab = next(((t, tb) for t, tb in open_tabs if t.strip().lower() == want_tab), None)
    if match_tab is None:
        match_tab = next(((t, tb) for t, tb in open_tabs if t.strip().lower().startswith(want_tab)), None)
    if match_tab is not None:
        title, tab = match_tab
        r = tab.rectangle()
        if r.left > 5 and r.top > 5 and r.right < 1550:
            mouse.click(coords=(r.mid_point().x, r.mid_point().y))
        else:
            tab.select()
        safe_sleep(0.45)
        return title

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
    safe_sleep(0.12)
    target_node.select()
    safe_sleep(0.15)
    # Focus the Win32 TreeView explicitly and press ENTER (100% immune to sibling-floor ambiguity & DPI!)
    try:
        cr = target_node.client_rect()
        sx, sy = win32gui.ClientToScreen(drv.tree_hwnd, ((cr.left + cr.right) // 2, (cr.top + cr.bottom) // 2))
        mouse.click(coords=(sx, sy))
        safe_sleep(0.1)
    except Exception:
        pass
    target_node.select()
    safe_sleep(0.08)
    send_keys("{ENTER}", pause=0.05)
    safe_sleep(0.95)

    for title, _ in drv.list_croqui_tabs():
        tl = title.strip().lower()
        if tl == want_tab or tl.startswith(want_tab):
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
      - Se nenhum editor aparecer sob (x, y) (ou com `expect_id`), faz 2º clique para ativar!
      - Se um ComboBox aparecer, lê texto + TODAS as opções via Win32 `CB_GETLBTEXT` e envia
        `{ESC}` (quando `dismiss_after=True`) para fechar o dropdown sem consumir o próximo clique!
    """
    def _pick(editors):
        if expect_id is not None:
            for e in editors:
                if e[1] == expect_id:
                    return e
        for e in editors:
            r = e[2]
            if r[0] - 8 <= x <= r[2] + 8 and r[1] - 8 <= y <= r[3] + 8:
                return e
        return None

    hit = None
    for _ in range(3):
        mouse.click(coords=(x, y))
        safe_sleep(0.065)
        hit = _pick(_list_visible_editors(container_hwnd))
        if hit is not None:
            break

    if hit is None:
        return (None, None, "", None)

    cls, cid, _, txt, items = hit
    if dismiss_after and cls == "ComboBox":
        _dismiss_popups()
    return (cls, cid, txt, items)


def _measure_grid_rows(grid_hwnd: int, click_x: int, edit_id: int) -> Tuple[int, int, int]:
    """
    Rola o TGrid16 até o topo e mede dinamicamente:
      - `row0_top` (Y do topo da 1ª linha de dados, tipicamente gr.top + 44)
      - `pitch` (altura exata de cada linha em pixels, tipicamente 21px)
      - `vis_rows` (quantidade de linhas visíveis antes da barra de rolagem, tipicamente 13)
    """
    gr = win32gui.GetWindowRect(grid_hwnd)
    for _ in range(15):
        mouse.scroll(coords=(click_x, gr[1] + 140), wheel_dist=5)
    safe_sleep(0.12)

    row0_top = gr[1] + 44
    pitch = 21
    _, _, t0, _ = _probe_cell(grid_hwnd, click_x, gr[1] + 53, expect_id=edit_id, dismiss_after=False)
    eds = [e for e in _list_visible_editors(grid_hwnd) if e[1] == edit_id]
    if eds:
        r0 = eds[0][2]
        row0_top = r0[1]
        _, _, t1, _ = _probe_cell(grid_hwnd, click_x, r0[3] + 10, expect_id=edit_id, dismiss_after=False)
        eds1 = [e for e in _list_visible_editors(grid_hwnd) if e[1] == edit_id]
        if eds1 and eds1[0][2][1] > r0[1]:
            pitch = eds1[0][2][1] - r0[1]
            # Re-select row 0 so callers start cleanly at the top
            _probe_cell(grid_hwnd, click_x, row0_top + pitch // 2, expect_id=edit_id, dismiss_after=False)

    vis_rows = max(1, (gr[3] - 4 - row0_top) // pitch)
    return row0_top, pitch, vis_rows


def _iter_grid_rows(grid_hwnd: int, click_x: int, edit_id: int, max_items: int = 150):
    """
    Iterador seguro com rolagem automática sobre qualquer TGrid16 (mesmo com >13 elementos!).
    Produz `(idx, name, row_y)` deixando a linha selecionada e ativa a cada iteração.
    """
    gr = win32gui.GetWindowRect(grid_hwnd)
    row0_top, pitch, vis_rows = _measure_grid_rows(grid_hwnd, click_x, edit_id)
    seen = set()

    for idx in range(max_items):
        check_abort()
        _dismiss_popups()
        if idx < vis_rows:
            y = row0_top + pitch // 2 + idx * pitch
            _, _, name, _ = _probe_cell(grid_hwnd, click_x, y, expect_id=edit_id, dismiss_after=False)
        else:
            # Scroll down 1 row (in Eberick TGrid16, wheel_dist=-3 scrolls 1 row!)
            y = row0_top + pitch // 2 + (vis_rows - 1) * pitch
            mouse.scroll(coords=(click_x, gr[1] + 140), wheel_dist=-3)
            safe_sleep(0.1)
            _, _, name, _ = _probe_cell(grid_hwnd, click_x, y, expect_id=edit_id, dismiss_after=False)
            if not name or name in seen:
                # Fallback: scan bottom 3 visible rows in case wheel moved >1 row or slightly less
                name = ""
                for back in range(1, min(4, vis_rows)):
                    yb = row0_top + pitch // 2 + (vis_rows - 1 - back) * pitch
                    _, _, cand, _ = _probe_cell(grid_hwnd, click_x, yb, expect_id=edit_id, dismiss_after=False)
                    if cand and cand not in seen:
                        name = cand
                        y = yb
                        break
        if not name or name in seen:
            break
        seen.add(name)
        _dismiss_popups()
        safe_sleep(0.05)
        yield idx, name, y


# ==============================================================================
# 1. EXTRATOR DE PILARES EM PRUMADA ('Pilares do projeto')
# ==============================================================================

def _ensure_pilar_resultado_tab(drv: EberickDriver, pw: int, grid_r: int, nt: int):
    """
    Garante explicitamente que a guia `Resultado` está ativa em `PilarWindow`
    (evitando 'Otimização seção' ou 'Uniformização armadura', onde colunas e botões mudam!).
    """
    ntr = win32gui.GetWindowRect(nt)
    gr = win32gui.GetWindowRect(grid_r)
    nty = (ntr[1] + ntr[3]) // 2
    # In 'Pilares do projeto': Seção | Carga | Comprimentos e escalas | Resultado | Otimização seção | Uniformização armadura
    # 'Resultado' tab center sits at ntr.left + 295 (width ~68px: +265..+333)
    for attempt in range(3):
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + 295, nty))
        safe_sleep(0.22)
        # Verify by probing Lance col (Edit 1547) or Armadura B (ComboBox 40527)
        # On 'Otimização seção', Armadura B does not exist; on 'Resultado', col +340 is 40527 or status text has 'Situação do pilar'
        cls0, cid0, l_txt, _ = _probe_cell(grid_r, gr[0] + 75, gr[1] + 53, expect_id=1547, dismiss_after=False)
        if cid0 == 1547 and l_txt:
            # Also verify 'Otimização seção' is NOT active (on Otimização, col +340 is Edit/text, NOT ComboBox 40527)
            c_b, cid_b, _, _ = _probe_cell(grid_r, gr[0] + 340, gr[1] + 53, expect_id=40527, dismiss_after=True)
            if cid_b == 40527 or attempt >= 1:
                return
        safe_sleep(0.15)


def extract_pillars_prumada(
    drv: EberickDriver,
    max_pillars: int = 150,
    only_names: Optional[set] = None,
    include_alternatives: bool = False,
) -> Dict[str, Any]:
    """
    Abre 'Pilares em prumada' ('Pilares do projeto') e extrai para cada pilar (ou somente
    os nomes em `only_names`, em busca rápida) e cada lance:
      - Situação (`Static id=2011`): erro, esbeltez, Fd (tf), barras, taxa (%), As, Mrd/Msd, estribo
      - Somente quando `include_alternatives=True`: lê também TODAS as bitolas permitidas
        nos ComboBoxes `Armadura B` (40527), `Armadura H` (40528) e `Estribo centro` (40532).
        Por padrão (`False`), evita abrir dropdowns, ficando ~10x mais rápido!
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
    _ensure_pilar_resultado_tab(drv, pw, grid_r, nt)

    want_set = {n.strip().upper() for n in only_names} if only_names else None
    pillars_out = []
    for _, pname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1547, max_items=max_pillars):
        if want_set is not None and pname.strip().upper() not in want_set:
            continue
        lances = []
        seen_lances = set()
        pitch_r = 21
        for li in range(30):
            ly = gr[1] + 53 + li * pitch_r
            if ly > gr[3] - 14:
                break
            _, _, l_txt, _ = _probe_cell(grid_r, gr[0] + 75, ly, expect_id=1547, dismiss_after=False)
            if not l_txt or l_txt in seen_lances:
                break
            seen_lances.add(l_txt)
            _dismiss_popups()
            safe_sleep(0.04)

            status_raw = get_win_text(st2011) if st2011 else ""
            parsed = parse_pilar_status_text(status_raw)

            arm_b_sel, arm_b_opts = None, []
            arm_h_sel, arm_h_opts = None, []
            est_sel, est_opts = None, []

            if include_alternatives and not parsed.get("erro"):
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
        if want_set is not None and len(pillars_out) >= len(want_set):
            break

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

def _ensure_viga_trechos_mode(drv: EberickDriver, vw: int):
    """
    Garante que o botão `Trechos (Alt+S)` (`Button id=10415`) esteja ativado na `VigaWindow`
    para que as grades divididas (`TGrid16 id=997` + `id=998`) e as guias Nó/Vão/Cisalhamento
    estejam no layout esperado!
    """
    btn_trechos = drv._find_visible_ctrl(vw, 10415)
    if btn_trechos:
        checked = win32gui.SendMessage(btn_trechos, win32con.BM_GETCHECK, 0, 0)
        if checked != 1:
            br = win32gui.GetWindowRect(btn_trechos)
            mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
            safe_sleep(0.35)


def extract_beams_floor(
    drv: EberickDriver,
    floor_name: str,
    max_beams: int = 150,
    docs_dir: Optional[str] = None,
    only_names: Optional[set] = None,
    include_alternatives: bool = False,
) -> Dict[str, Any]:
    """
    Abre 'Vigas-<floor_name>', garante o modo `Trechos (Alt+S)`, percorre TODAS as vigas
    (com rolagem automática acima de 13 vigas) e extrai:
      - Guia `Nó` (`40810`/`40815`): apoios + armadura negativa superior + bitolas permitidas
      - Guia `Vão` (`40840`/`40843`/`40845`): trechos + positiva + porta-estribo + bitolas permitidas
      - Guia `Cisalhamento` (`40772`/`40773`): estribos + nº ramos + opções permitidas
      - Enriquecimento opcional com HTML de cálculo (`*_Calculo.html`) e flechas ELS (`Diagnostico_estrutura.html`).
    """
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
    pitch_r = 21

    TAB_NO_X = ntr[0] + 164
    TAB_VAO_X = ntr[0] + 206
    TAB_CIS_X = ntr[0] + 264

    calc_by_beam = parse_vigas_calculo_dir(docs_dir) if docs_dir else {}
    els_by_beam: Dict[str, List[Dict[str, Any]]] = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        try:
            diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))
            for fl in diag.get("flechas_els") or []:
                if fl.get("pavimento", "").strip().lower() == floor_name.strip().lower():
                    # Match "V7 (vão 1)" -> "V7"
                    base_el = fl["elemento"].strip().split()[0].upper()
                    els_by_beam.setdefault(base_el, []).append(fl)
        except Exception:
            pass

    want_set = {n.strip().upper() for n in only_names} if only_names else None
    beams_out = []
    for _, bname, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=1796, max_items=max_beams):
        if want_set is not None and bname.strip().upper() not in want_set:
            continue
        # --- Guia Nó (garante troca real de aba verificando Edit 40810) ---
        nos = []
        for _try in range(2):
            _dismiss_popups()
            mouse.click(coords=(TAB_NO_X, nty))
            safe_sleep(0.16)
            _, cid0, ap0, _ = _probe_cell(grid_r, gr[0] + 75, gr[1] + 53, expect_id=40810, dismiss_after=False)
            if cid0 == 40810 and ap0:
                break
        for ri in range(20):
            ry = gr[1] + 53 + ri * pitch_r
            if ry > gr[3] - 14:
                break
            _, cid, apoio, _ = _probe_cell(grid_r, gr[0] + 75, ry, expect_id=40810, dismiss_after=False)
            if cid != 40810 or not apoio:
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

        # --- Guia Vão (verifica Edit 40840) ---
        vaos = []
        for _try in range(2):
            _dismiss_popups()
            mouse.click(coords=(TAB_VAO_X, nty))
            safe_sleep(0.16)
            _, cid0, tr0, _ = _probe_cell(grid_r, gr[0] + 80, gr[1] + 53, expect_id=40840, dismiss_after=False)
            if cid0 == 40840 and tr0:
                break
        for ri in range(20):
            ry = gr[1] + 53 + ri * pitch_r
            if ry > gr[3] - 14:
                break
            _, cid, trecho_lbl, _ = _probe_cell(grid_r, gr[0] + 80, ry, expect_id=40840, dismiss_after=False)
            if cid != 40840 or not trecho_lbl:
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

        # --- Guia Cisalhamento (verifica ComboBox 40772) ---
        _dismiss_popups()
        mouse.click(coords=(TAB_CIS_X, nty))
        safe_sleep(0.16)
        estribos = []
        for ri in range(max(1, len(vaos) + 2)):
            ry = gr[1] + 53 + ri * pitch_r
            if ry > gr[3] - 14:
                break
            c_est, cid_e, t_est, opts_est = _probe_cell(grid_r, gr[0] + 580, ry, expect_id=40772, dismiss_after=True)
            if c_est != "ComboBox" or cid_e != 40772:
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
        if want_set is not None and len(beams_out) >= len(want_set):
            break

    _dismiss_popups()
    return {
        "tipo": "vigas",
        "pavimento": floor_name,
        "tab": tab,
        "count": len(beams_out),
        "vigas": beams_out,
    }


# ==============================================================================
# 3. EXTRATOR DE DESLOCAMENTOS DE VIGAS ('Deslocamentos (Alt+X)' + GDWG DXF)
# ==============================================================================

def _read_floating_deslocamentos_tree(drv: EberickDriver) -> Dict[str, Any]:
    """Lê (e fecha) a janela flutuante `OWL_Window:F` 'Deslocamentos - ...' (Flechas excessivas + Vigas com erro)."""
    res: Dict[str, Any] = {"titulo": None, "flechas_excessivas": [], "vigas_com_erros": []}
    found = []

    def cb(h, _):
        try:
            if win32gui.IsWindowVisible(h):
                _, p = win32process.GetWindowThreadProcessId(h)
                if p == drv.pid and win32gui.GetClassName(h) == "OWL_Window:F":
                    ttl = get_win_text(h).strip()
                    if "deslocamento" in ttl.lower():
                        found.append((h, ttl))
        except Exception:
            pass

    win32gui.EnumWindows(cb, None)
    if not found:
        return res

    fh, ttl = found[0]
    res["titulo"] = ttl
    tv_h = drv._find_visible_ctrl(fh, 1001)
    if tv_h:
        tv = drv.app_w32.window(handle=tv_h).wrapper_object()

        def expand_collect(node):
            txt = (node.text() or "").strip()
            try:
                node.expand()
                safe_sleep(0.04)
            except Exception:
                pass
            return {"text": txt, "children": [expand_collect(ch) for ch in node.children()]}

        rn = tv.tree_root()
        while rn is not None:
            tree = expand_collect(rn)
            low = tree["text"].lower()
            if "flechas excessivas" in low:
                for vn in tree["children"]:
                    det = [c["text"] for c in vn["children"]]
                    res["flechas_excessivas"].append({"viga": vn["text"], "detalhes": det})
            elif "erro" in low:
                for vn in tree["children"]:
                    det = [c["text"] for c in vn["children"]]
                    res["vigas_com_erros"].append({"viga": vn["text"], "detalhes": det})
            rn = rn.next_item() if hasattr(rn, "next_item") else None

    win32gui.PostMessage(fh, win32con.WM_CLOSE, 0, 0)
    safe_sleep(0.3)
    return res


def extract_beam_deflections_floor(
    drv: EberickDriver,
    floor_name: str,
    out_dxf: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Abre `Vigas-<floor_name>` -> aciona `Deslocamentos (Alt+X)` (`OWL_GlyphBtn id=2061`) ->
    captura os avisos de 'Flechas excessivas' e 'Viga(s) com erro(s)' -> exporta a planta/tabela
    de `Deslocamentos-Vigas-<floor_name>` via `GDWG` para DXF (AutoCAD 2018) e extrai TODOS os
    vãos com deslocamentos imediatos, recalculados, diferidos, totais e variação EI (%).
    """
    check_abort()
    drv.cancel_all()
    _open_tree_element_window(drv, floor_name, "Vigas", f"Vigas-{floor_name}")
    vw = _find_visible_child_by_class(drv.main_hwnd, "VigaWindow")
    if not vw:
        raise RuntimeError(f"Janela 'VigaWindow' não encontrada para '{floor_name}'.")

    # Click 'Deslocamentos (Alt+X)' button (id=2061)
    btn_desl = drv._find_visible_ctrl(vw, 2061)
    if btn_desl:
        if not win32gui.IsWindowEnabled(btn_desl):
            return {
                "pavimento": floor_name,
                "disponivel": False,
                "aviso": "Botão 'Deslocamentos (Alt+X)' desabilitado — execute 'analyze process' com deslocamentos do pórtico ativados.",
                "tabela_dxf": None,
            }
        br = win32gui.GetWindowRect(btn_desl)
        mouse.click(coords=((br[0] + br[2]) // 2, (br[1] + br[3]) // 2))
    else:
        send_keys("%x", pause=0.05)
    safe_sleep(0.9)

    # Check if Eberick showed a modal warning instead of opening Deslocamentos (e.g. displacements not processed!)
    for dh, dt, _ in drv.list_dialogs():
        sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
        txts = [c.get("text") for c in sc.get("controls", []) if c.get("text") and c.get("class") == "Static"]
        drv.close_dialog(dh)
        if txts:
            return {
                "pavimento": floor_name,
                "disponivel": False,
                "aviso": " ".join(txts),
                "tabela_dxf": None,
            }

    # Read & close floating 'Deslocamentos - ...' OWL_Window:F
    floating_tree = _read_floating_deslocamentos_tree(drv)

    # Activate 'Deslocamentos-Vigas-<floor_name>' MDI tab
    want = f"deslocamentos-vigas-{floor_name.strip().lower()}"
    desl_tab = None
    for title, tab in drv.list_croqui_tabs():
        if want in title.strip().lower():
            r = tab.rectangle()
            mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            desl_tab = title
            safe_sleep(0.45)
            break

    # Export to DXF via GDWG
    cleanup_tmp = False
    if out_dxf:
        dxf_target = os.path.abspath(out_dxf)
        os.makedirs(os.path.dirname(dxf_target) or ".", exist_ok=True)
    else:
        fd, dxf_target = tempfile.mkstemp(prefix=f"eberick_desl_{floor_name}_", suffix=".dxf")
        os.close(fd)
        cleanup_tmp = True
    if os.path.exists(dxf_target):
        os.remove(dxf_target)

    drv._refresh_status_bar()
    drv.send_command("GDWG", wait_after=0.9)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError(f"Diálogo 'Exportar arquivo' (GDWG) não abriu em '{desl_tab or floor_name}'.")
    dh = dlgs[0][0]
    d_uia = drv.app_uia.window(handle=dh)

    # Select DXF format in 'Tipo:' ComboBox
    for cb in d_uia.descendants(control_type="ComboBox"):
        if "tipo" in (cb.window_text() or "").strip().lower():
            cr = cb.rectangle()
            mouse.click(coords=(cr.mid_point().x, cr.mid_point().y))
            safe_sleep(0.25)
            for li in d_uia.descendants(control_type="ListItem"):
                if "dxf" in (li.window_text() or "").lower():
                    li.click_input()
                    safe_sleep(0.2)
                    break
            break

    ed = drv._find_visible_ctrl(dh, 1001)
    win32gui.SendMessage(ed, win32con.WM_SETTEXT, 0, dxf_target)
    safe_sleep(0.15)
    btn_save = drv._find_visible_ctrl(dh, 1)
    sr = win32gui.GetWindowRect(btn_save)
    mouse.click(coords=((sr[0] + sr[2]) // 2, (sr[1] + sr[3]) // 2))
    safe_sleep(0.9)

    # Confirm second 'DXF' options dialog (fill Título id=101 if blank, then click OK id=1)
    for dh2, _, _ in drv.list_dialogs():
        ed_title = drv._find_visible_ctrl(dh2, 101)
        if ed_title and not get_win_text(ed_title).strip():
            win32gui.SendMessage(ed_title, win32con.WM_SETTEXT, 0, f"Deslocamentos {floor_name}")
            safe_sleep(0.1)
        ok2 = drv._find_visible_ctrl(dh2, 1)
        if ok2:
            r2 = win32gui.GetWindowRect(ok2)
            mouse.click(coords=((r2[0] + r2[2]) // 2, (r2[1] + r2[3]) // 2))
            safe_sleep(0.9)

    parsed_dxf = parse_deflections_dxf(dxf_target)
    if cleanup_tmp and os.path.exists(dxf_target):
        try:
            os.remove(dxf_target)
        except Exception:
            pass
        parsed_dxf["file"] = "(temporário removido)"

    return {
        "pavimento": floor_name,
        "tab": desl_tab,
        "disponivel": True,
        "avisos_flutuantes": floating_tree,
        "tabela_dxf": parsed_dxf,
    }


# ==============================================================================
# 4. EXTRATOR DE LAJES POR PAVIMENTO ('Lajes-<Pavimento>')
# ==============================================================================

def extract_slabs_floor(
    drv: EberickDriver,
    floor_name: str,
    max_slabs: int = 120,
    docs_dir: Optional[str] = None,
    only_names: Optional[set] = None,
    include_alternatives: bool = False,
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

    els_by_slab: Dict[str, List[Dict[str, Any]]] = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        try:
            diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))
            for fl in diag.get("flechas_els") or []:
                if fl.get("pavimento", "").strip().lower() == floor_name.strip().lower():
                    base_el = fl["elemento"].strip().split()[0].upper()
                    els_by_slab.setdefault(base_el, []).append(fl)
        except Exception:
            pass

    # --- 1) Guia Positiva ---
    _dismiss_popups()
    mouse.click(coords=(ntr[0] + 120, nty))
    safe_sleep(0.22)

    want_set = {n.strip().upper() for n in only_names} if only_names else None
    slabs_pos = []
    for _, sname, sy in _iter_grid_rows(grid, mgr[0] + 80, edit_id=1208, max_items=max_slabs):
        if want_set is not None and sname.strip().upper() not in want_set:
            continue
        st_parsed = parse_laje_status_text(get_win_text(st410) if st410 else "")
        cx = cy = None
        tx = ty = None
        ox = oy = None
        if include_alternatives:
            cx, _, tx, ox = _probe_cell(lw, mgr[0] + 600, sy, expect_id=40204, dismiss_after=True)
            cy, _, ty, oy = _probe_cell(lw, mgr[0] + 870, sy, expect_id=40206, dismiss_after=True)

        pos_x_arm = (st_parsed["positivos"].get("X") or {}).get("armadura")
        pos_y_arm = (st_parsed["positivos"].get("Y") or {}).get("armadura")
        entry: Dict[str, Any] = {
            "laje": sname,
            "erro": st_parsed.get("erro"),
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
        if want_set is not None and len(slabs_pos) >= len(want_set):
            break

    # --- 2) Guia Negativa (só percorre quando não há filtro pontual ou alternativas solicitadas) ---
    negativas = []
    if want_set is None or include_alternatives:
        _dismiss_popups()
        mouse.click(coords=(ntr[0] + 310, nty))
        safe_sleep(0.22)

        seen_neg = set()
        row0_top, pitch, vis_rows = _measure_grid_rows(grid, mgr[0] + 80, edit_id=1260)
        for ni in range(min(max_slabs, vis_rows + 15)):
            check_abort()
            if ni < vis_rows:
                ny = row0_top + pitch // 2 + ni * pitch
            else:
                mouse.scroll(coords=(mgr[0] + 80, mgr[1] + 140), wheel_dist=-3)
                safe_sleep(0.1)
                ny = row0_top + pitch // 2 + (vis_rows - 1) * pitch
            _, cid, apoio, _ = _probe_cell(lw, mgr[0] + 80, ny, expect_id=1260, dismiss_after=False)
            if cid != 1260 or not apoio:
                break
            _dismiss_popups()
            safe_sleep(0.05)
            st_neg = parse_laje_status_text(get_win_text(st410) if st410 else "")
            cn = tn = on = None
            if include_alternatives:
                cn, _, tn, on = _probe_cell(lw, mgr[0] + 800, ny, expect_id=1265, dismiss_after=True)
            sig = (apoio, tn, st_neg["continuidade"].get("Md_kgfm_m"), st_neg.get("erro"))
            if sig in seen_neg and ni > 0:
                break
            seen_neg.add(sig)
            negativas.append({
                "apoio": apoio,
                "erro": st_neg.get("erro"),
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
# 5. EXTRATOR DE ESCADAS POR PAVIMENTO ('Escadas-<Pavimento>')
# ==============================================================================

def extract_stairs_floor(drv: EberickDriver, floor_name: str, max_stairs: int = 40) -> Dict[str, Any]:
    """Abre 'Escadas-<floor_name>' (`EscadaWindow`) e extrai cada escada e seus lances/patamares."""
    tab = _open_tree_element_window(drv, floor_name, "Escadas", f"Escadas-{floor_name}")
    ew = _find_visible_child_by_class(drv.main_hwnd, "EscadaWindow")
    if not ew:
        return {"tipo": "escadas", "pavimento": floor_name, "tab": tab, "count": 0, "escadas": []}

    grid_l = drv._find_visible_ctrl(ew, 901)
    grid_r = drv._find_visible_ctrl(ew, 10012)
    st410 = drv._find_visible_ctrl(ew, 410)
    glr = win32gui.GetWindowRect(grid_l)
    gr = win32gui.GetWindowRect(grid_r)

    stairs_out = []

    def _read_right_lances():
        lances = []
        seen_l = set()
        for li in range(25):
            ly = gr[1] + 53 + li * 21
            if ly > gr[3] - 14:
                break
            _, cid, lname, _ = _probe_cell(grid_r, gr[0] + 75, ly, expect_id=1101, dismiss_after=False)
            if cid != 1101 or not lname or lname in seen_l:
                break
            seen_l.add(lname)
            _dismiss_popups()
            safe_sleep(0.05)
            st_raw = get_win_text(st410).strip() if st410 else ""
            st_p = parse_laje_status_text(st_raw)
            lances.append({
                "elemento": lname,
                "erro": st_p.get("erro"),
                "esforcos": {
                    "positivos": st_p["positivos"],
                    "negativos": st_p["negativos"],
                },
                "situacao_raw": st_raw,
            })
        return lances

    for _, ename, _ in _iter_grid_rows(grid_l, glr[0] + 100, edit_id=40338, max_items=max_stairs):
        stairs_out.append({"escada": ename, "lances": _read_right_lances()})

    # Fallback when left stair list does not spawn inline Edit (e.g. single stair 'E1' already selected)
    if not stairs_out:
        lances = _read_right_lances()
        if lances:
            stairs_out.append({"escada": "E1", "lances": lances})

    _dismiss_popups()
    return {
        "tipo": "escadas",
        "pavimento": floor_name,
        "tab": tab,
        "count": len(stairs_out),
        "escadas": stairs_out,
    }


# ==============================================================================
# 6. EXTRATOR DE FUNDAÇÕES (SAPATAS / BLOCOS)
# ==============================================================================

def extract_foundations_floor(
    drv: EberickDriver,
    floor_name: str,
    kind: str = "Sapatas",
    max_items: int = 120,
    docs_dir: Optional[str] = None,
    only_names: Optional[set] = None,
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

    cargas_map = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Projeto_CargasFundacao.html")):
        for row in parse_cargas_fundacao_html(os.path.join(docs_dir, "Projeto_CargasFundacao.html")):
            cargas_map[row["elemento"].upper()] = row

    want_set = {n.strip().upper() for n in only_names} if only_names else None
    items = []
    for _, ename, _ in _iter_grid_rows(grid, gr[0] + 95, edit_id=edit_id, max_items=max_items):
        if want_set is not None and ename.strip().upper() not in want_set:
            continue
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
        if want_set is not None and len(items) >= len(want_set):
            break

    _dismiss_popups()
    return {"tipo": k_low, "pavimento": floor_name, "tab": tab, "count": len(items), "elementos": items}


# ==============================================================================
# 7. ORQUESTRADOR COMPLETO + RELATÓRIO DETALHADO EM MARKDOWN
# ==============================================================================

def extract_all_elements(
    drv: EberickDriver,
    floors: Optional[List[str]] = None,
    types: Optional[List[str]] = None,
    project_dir: Optional[str] = None,
    include_deflections: bool = False,
) -> Dict[str, Any]:
    """
    Extrai em lote todos os elementos solicitados (`pilares`, `vigas`, `lajes`, `escadas`,
    `sapatas`, `blocos`) e, opcionalmente, a tabela completa de deslocamentos de vigas via
    `Deslocamentos (Alt+X)` + `GDWG` (`include_deflections=True`).
    """
    wanted = [t.strip().lower() for t in (types or ["pilares", "vigas", "lajes", "escadas", "sapatas", "blocos"])]
    docs_dir = find_project_docs_dir(project_dir) if project_dir else None

    if not floors:
        floors = [p["nome"] for p in drv.list_floors().get("pavimentos", [])]

    out: Dict[str, Any] = {
        "project": drv.get_project_name(),
        "floors": floors,
        "docs_dir": docs_dir,
        "pilares": None,
        "vigas": [],
        "deslocamentos_vigas": [],
        "lajes": [],
        "escadas": [],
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
        if include_deflections or "deslocamentos" in wanted:
            try:
                out["deslocamentos_vigas"].append(extract_beam_deflections_floor(drv, fl))
            except Exception as e:
                out["warnings"].append(f"Deslocamentos-Vigas ({fl}): {e}")
        if "lajes" in wanted:
            try:
                out["lajes"].append(extract_slabs_floor(drv, fl, docs_dir=docs_dir))
            except Exception:
                pass  # Pavimentos sem laje (ex: Baldrame/Cobertura)
        if "escadas" in wanted:
            try:
                res_e = extract_stairs_floor(drv, fl)
                if res_e.get("count", 0) > 0:
                    out["escadas"].append(res_e)
            except Exception as e:
                if "não encontrado na árvore" not in str(e).lower():
                    out["warnings"].append(f"Escadas ({fl}): {e}")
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
    """Renderiza em Markdown claro os esforços, taxas de aço, nº barras, bitolas permitidas e deslocamentos."""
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
                if b_opts != "-" and h_opts != "-":
                    opts_str = f"B: [{b_opts}] ; H: [{h_opts}]"
                elif b_opts != "-":
                    opts_str = f"[{b_opts}]"
                else:
                    opts_str = "-"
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
                    md.append(f"  - Trecho {c['trecho_idx']}: **`{e_sel}`** ({ram} ramos; opções: `{r_opts}`) *(permitidas: `{e_opts}`)*")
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

    for dblk in data.get("deslocamentos_vigas") or []:
        md.append(f"\n## 2B. Deslocamentos de Vigas (Alt+X / GDWG) — {dblk['pavimento']}")
        if not dblk.get("disponivel"):
            md.append(f"> {dblk.get('aviso')}")
            continue
        av = dblk.get("avisos_flutuantes") or {}
        if av.get("flechas_excessivas"):
            md.append("- **Flechas excessivas sinalizadas pelo Eberick:**")
            for fe in av["flechas_excessivas"]:
                md.append(f"  - **`{fe['viga']}`:** " + " ; ".join(fe["detalhes"]))
        if av.get("vigas_com_erros"):
            md.append("- **Vigas com erros (ELU):**")
            for ve in av["vigas_com_erros"]:
                md.append(f"  - **`{ve['viga']}`:** " + " ; ".join(ve["detalhes"]))
        tbl = dblk.get("tabela_dxf") or {}
        if tbl.get("linhas"):
            md.append(f"\n### Tabela Completa — {tbl.get('efeito') or ''} ({tbl.get('combinacao') or 'Envoltória'})")
            md.append("| Viga | Vão | Imediato (cm) | Recalc. (cm) | Diferido (cm) | Total (cm) | Var. EI (%) | Situação |")
            md.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |")
            for r in tbl["linhas"]:
                st = "**EXCESSIVA**" if r["excessivo"] else "OK"
                tot = f"**{r['total_cm']}**" if r["excessivo"] else f"{r['total_cm']}"
                md.append(
                    f"| `{r['viga']}` | {r['vao']} | {r['imediato_cm']} | {r['imediato_recalculado_cm']} | "
                    f"{r['diferido_cm']} | {tot} | {r['variacao_EI_imediato_pct']} | {st} |"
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
            md.append("| Apoio | Md / Md,yn (kgf·m/m) | As,calc (cm²/m) | Arm. Negativa (permitidas) / Erro |")
            md.append("| :--- | :--- | ---: | :--- |")
            for n in lblk["negativas"]:
                ct = n.get("continuidade") or {}
                an_opts = ", ".join(n["armadura_negativa"]["permitidas"]) or "-"
                res_txt = f"**{n['erro']}**" if n.get("erro") else f"`{n['armadura_negativa']['selecionada'] or '-'}` [{an_opts}]"
                md.append(
                    f"| `{n['apoio']}` | {ct.get('Md_kgfm_m','-')} / {ct.get('Md_yn_kgfm_m','-')} | "
                    f"{ct.get('As_calc_cm2_m','-')} | {res_txt} |"
                )

    for eblk in data.get("escadas") or []:
        if eblk.get("escadas"):
            md.append(f"\n## 4. Escadas — {eblk['pavimento']}")
            for esc in eblk["escadas"]:
                md.append(f"### Escada `{esc['escada']}`")
                for ln in esc["lances"]:
                    if ln.get("erro"):
                        md.append(f"- **`{ln['elemento']}`:** **{ln['erro']}**")
                    else:
                        md.append(f"- **`{ln['elemento']}`:** " + " ".join((ln.get("situacao_raw") or "").splitlines()))

    for fblk in data.get("fundacoes") or []:
        if fblk.get("elementos"):
            md.append(f"\n## 5. Fundações ({fblk['tipo'].title()}) — {fblk['pavimento']}")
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

    if data.get("warnings"):
        md.append("\n## Avisos da Extração")
        for w in data["warnings"]:
            md.append(f"- {w}")

    return "\n".join(md) + "\n"
