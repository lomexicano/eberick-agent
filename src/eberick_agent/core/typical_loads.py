# -*- coding: utf-8 -*-
"""
eberick_agent.core.typical_loads - Gestão e aplicação eficiente de **Cargas Típicas**
(NBR 6120:2019) no AltoQi Eberick.

Descoberta técnica validada em Eberick 2026 Infinity:
  - As configurações ficam em `Estrutura -> Configurações -> Sistema -> Cargas típicas...`
    (abas: `Lajes`, `Patamares`, `Lances de escada`, `Rampas`, `Paredes`).
  - O formato `.crq` **preserva integralmente** o vínculo com o grupo de carga típica via:
      * Lajes (`ElementoLajeContornoComPilar`): `4914 = 1`, `5150 = <Nome>`, `5151 = Acidental`,
        `5152..5163` (Pavimento, Contra-piso, Impermeabilização, Regularização, Reboco, Forro).
      * Paredes (`ElementoParede`): `4914 = 1`, `5150 = <Nome>`, `5151 = Carga kgf/cm²`,
        `5178 = 1`, `5168..5177` (Revestimentos 01..04 + Enchimento).
  - Ao vivo no croqui (para projetos já lançados), o fluxo mais rápido é:
      1. Atribuir o grupo típico em **1 elemento representante** (`Laje` ComboBox `1235` ou
         `Viga -> Botão 510 Editar... -> Parede` ComboBox `120`);
      2. Replicar em lote para todos os demais elementos da mesma categoria via comando nativo
         `cpdados` (`Copiar dados` -> `Grupo de carga` / `Carga de parede`).
"""
import ctypes
import os
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

import win32con
import win32gui
from pywinauto import mouse

from eberick_agent.core.cad_editor import (
    _open_croqui_or_sublevel,
    copy_data,
)
from eberick_agent.core.crq_parser import parse_crq_elements
from eberick_agent.core.driver import (
    EberickDriver,
    check_abort,
    get_combo_items,
    get_win_text,
    safe_sleep,
)
from eberick_agent.core.inclined import _find_cad_plot_rect


CATEGORY_TABS = {
    "lajes": "Lajes",
    "laje": "Lajes",
    "patamares": "Patamares",
    "patamar": "Patamares",
    "lances": "Lances de escada",
    "escadas": "Lances de escada",
    "lances de escada": "Lances de escada",
    "rampas": "Rampas",
    "rampa": "Rampas",
    "paredes": "Paredes",
    "parede": "Paredes",
}


def _read_listbox_items(lb_hwnd: int) -> List[str]:
    n = win32gui.SendMessage(lb_hwnd, win32con.LB_GETCOUNT, 0, 0)
    out: List[str] = []
    for i in range(max(0, n)):
        ln = win32gui.SendMessage(lb_hwnd, win32con.LB_GETTEXTLEN, i, 0)
        if ln < 0:
            continue
        buf = ctypes.create_unicode_buffer(ln + 2)
        ctypes.windll.user32.SendMessageW(lb_hwnd, win32con.LB_GETTEXT, i, buf)
        out.append(buf.value)
    return out


def _select_tab_in_cargas_tipicas(drv: EberickDriver, dh: int, tab_label: str) -> str:
    tw = drv.app_uia.window(handle=dh)
    want = tab_label.strip().lower()
    for ti in tw.descendants(control_type="TabItem"):
        txt = (ti.window_text() or "").strip()
        if txt.lower() == want or want in txt.lower():
            r = ti.rectangle()
            mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            safe_sleep(0.28)
            return txt
    raise ValueError(f"Aba '{tab_label}' não encontrada em 'Cargas típicas'.")


def _read_selected_group_fields(drv: EberickDriver, dh: int, category_tab: str) -> Dict[str, Any]:
    def _f(cid: int) -> Optional[str]:
        h = drv._find_visible_ctrl(dh, cid)
        return get_win_text(h).strip() if h else None

    if category_tab == "Paredes":
        h_cb = drv._find_visible_ctrl(dh, 165)
        from_rev = bool(win32gui.SendMessage(h_cb, win32con.BM_GETCHECK, 0, 0)) if h_cb else None
        return {
            "nome": _f(104),
            "carga_parede_kgf_m2": _f(170),
            "obter_dos_revestimentos": from_rev,
            "revestimento_01": {"esp_cm": _f(155), "gamma_kgf_m3": _f(160)},
            "revestimento_02": {"esp_cm": _f(156), "gamma_kgf_m3": _f(161)},
            "enchimento": {"esp_cm": _f(159), "gamma_kgf_m3": _f(164)},
            "revestimento_03": {"esp_cm": _f(157), "gamma_kgf_m3": _f(162)},
            "revestimento_04": {"esp_cm": _f(158), "gamma_kgf_m3": _f(163)},
        }
    return {
        "nome": _f(104),
        "acidental_kgf_m2": _f(108),
        "revestimento_kgf_m2": _f(109),
        "camadas": {
            "pavimento": {"esp_cm": _f(135), "gamma_kgf_m3": _f(136)},
            "contra_piso": {"esp_cm": _f(137), "gamma_kgf_m3": _f(138)},
            "impermeabilizacao": {"esp_cm": _f(139), "gamma_kgf_m3": _f(140)},
            "regularizacao": {"esp_cm": _f(141), "gamma_kgf_m3": _f(142)},
            "reboco": {"esp_cm": _f(133), "gamma_kgf_m3": _f(134)},
            "forro_suspenso": {"esp_cm": _f(143), "gamma_kgf_m3": _f(144)},
        },
    }


def list_typical_loads(
    drv: EberickDriver,
    category: str = "Lajes",
    search: Optional[str] = None,
    with_details: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    """
    Lê os grupos cadastrados em `Sistema -> Cargas típicas...` via Win32 `LB_GETTEXT` (instantâneo!).
    Se `with_details=True`, lê as cargas e camadas de cada grupo correspondente via
    `LB_SETCURSEL + LBN_SELCHANGE` (sem cliques de mouse).
    """
    check_abort()
    tab_name = CATEGORY_TABS.get(category.strip().lower(), category)
    dh, _, _ = drv.open_config_dialog("Sistema", "Cargas típicas...")
    try:
        actual_tab = _select_tab_in_cargas_tipicas(drv, dh, tab_name)
        lb = drv._find_visible_ctrl(dh, 102)
        if not lb:
            raise RuntimeError("ListBox de grupos (id=102) não encontrado em 'Cargas típicas'.")
        all_items = _read_listbox_items(lb)
        needle = (search or "").strip().lower()
        matched: List[Tuple[int, str]] = [
            (i, nm) for i, nm in enumerate(all_items) if (not needle or needle in nm.lower())
        ]
        sliced = matched[: max(1, int(limit))]
        out_items: List[Any] = []
        if with_details:
            for idx, nm in sliced:
                win32gui.SendMessage(lb, win32con.LB_SETCURSEL, idx, 0)
                win32gui.SendMessage(dh, win32con.WM_COMMAND, (1 << 16) | 102, lb)
                safe_sleep(0.05)
                det = _read_selected_group_fields(drv, dh, actual_tab)
                det["index"] = idx
                out_items.append(det)
        else:
            out_items = [{"index": idx, "nome": nm} for idx, nm in sliced]
        return {
            "categoria": actual_tab,
            "total_cadastrados": len(all_items),
            "total_filtrados": len(matched),
            "retornados": len(out_items),
            "grupos": out_items,
        }
    finally:
        drv.close_dialog(dh)


def create_typical_load(
    drv: EberickDriver,
    category: str,
    name: str,
    acidental: Optional[float] = None,
    revestimento_layers: Optional[Dict[str, Tuple[float, float]]] = None,
    parede_kgf_m2: Optional[float] = None,
    parede_layers: Optional[Dict[str, Tuple[float, float]]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Cria um novo grupo em `Sistema -> Cargas típicas...` (botão `+` id=106).
    Sem `apply=True`, executa em modo dry-run (cancela sem salvar).
    """
    check_abort()
    tab_name = CATEGORY_TABS.get(category.strip().lower(), category)
    if not apply:
        return {
            "mode": "dry_run",
            "categoria": tab_name,
            "nome": name,
            "acidental": acidental,
            "revestimento_layers": revestimento_layers,
            "parede_kgf_m2": parede_kgf_m2,
            "parede_layers": parede_layers,
            "note": "Dry-run: passe --apply (ou apply=True) para gravar o novo grupo em 'Cargas típicas'.",
        }

    dh, _, _ = drv.open_config_dialog("Sistema", "Cargas típicas...")
    try:
        actual_tab = _select_tab_in_cargas_tipicas(drv, dh, tab_name)
        drv.click_button(dh, 106)  # botão '+'
        safe_sleep(0.25)
        drv.set_edit_text(dh, 104, name)
        if actual_tab == "Paredes":
            if parede_kgf_m2 is not None and not parede_layers:
                drv.set_checkbox(dh, 165, False)
                safe_sleep(0.1)
                drv.set_edit_text(dh, 170, str(parede_kgf_m2))
            elif parede_layers:
                drv.set_checkbox(dh, 165, True)
                safe_sleep(0.1)
                pmap = {
                    "revestimento_01": (155, 160),
                    "revestimento_02": (156, 161),
                    "enchimento": (159, 164),
                    "revestimento_03": (157, 162),
                    "revestimento_04": (158, 163),
                }
                for k, (cid_e, cid_g) in pmap.items():
                    if k in parede_layers:
                        esp, gam = parede_layers[k]
                        drv.set_edit_text(dh, cid_e, str(esp))
                        drv.set_edit_text(dh, cid_g, str(gam))
        else:
            if acidental is not None:
                drv.set_edit_text(dh, 108, str(acidental))
            if revestimento_layers:
                lmap = {
                    "pavimento": (135, 136),
                    "contra_piso": (137, 138),
                    "impermeabilizacao": (139, 140),
                    "regularizacao": (141, 142),
                    "reboco": (133, 134),
                    "forro_suspenso": (143, 144),
                }
                for k, (cid_e, cid_g) in lmap.items():
                    if k in revestimento_layers:
                        esp, gam = revestimento_layers[k]
                        drv.set_edit_text(dh, cid_e, str(esp))
                        drv.set_edit_text(dh, cid_g, str(gam))
        safe_sleep(0.2)
        summary = _read_selected_group_fields(drv, dh, actual_tab)
        drv.click_button(dh, 1)  # OK
        safe_sleep(0.4)
        return {"mode": "applied", "categoria": actual_tab, "grupo_criado": summary}
    except Exception:
        try:
            drv.close_dialog(dh)
        except Exception:
            pass
        raise


def _double_click_world_point(
    drv: EberickDriver,
    px: float,
    py: float,
    prefer_type: str,
    hy: float = 35.0,
) -> Optional[Tuple[int, str]]:
    drv.cancel_all()
    rect = _find_cad_plot_rect(drv)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    hx = hy * (w / float(h))
    drv.send_command("zoom", wait_after=0.25)
    drv.send_coord(round(px - hx, 2), round(py - hy, 2), wait_after=0.2)
    drv.send_coord(round(px + hx, 2), round(py + hy, 2), wait_after=0.3)
    drv.cancel_all()
    before = {hd for hd, _, _ in drv.list_dialogs()}
    mouse.double_click(coords=(cx, cy))
    safe_sleep(0.55)
    nd = [(hd, t, c) for hd, t, c in drv.list_dialogs() if hd not in before]
    if nd and "sele" in (nd[0][1] or "").lower():
        drv.resolve_selection_disambiguation(prefer_type)
        safe_sleep(0.45)
        nd = [(hd, t, c) for hd, t, c in drv.list_dialogs() if hd not in before]
    if nd:
        return nd[0][0], nd[0][1]
    return None


def _find_element_point(elements: List[Dict[str, Any]], name: str, elem_type: str) -> Optional[Tuple[float, float]]:
    nl = name.strip().lower()
    for el in elements:
        if (el.get("nome") or "").strip().lower() == nl and el.get("tipo") == elem_type:
            g = el.get("geometria") or {}
            if elem_type == "laje" and g.get("centroide_cm"):
                return float(g["centroide_cm"][0]), float(g["centroide_cm"][1])
            if elem_type == "viga" and g.get("trechos"):
                tr = g["trechos"][0]
                x1, y1 = tr["inicio_cm"]
                x2, y2 = tr["fim_cm"]
                return (x1 + x2) / 2.0, (y1 + y2) / 2.0
    return None


def _match_combo_label(items: Sequence[str], query: str) -> str:
    q = query.strip().lower()
    for it in items:
        if it.strip().lower() == q:
            return it
    for it in items:
        if q in it.lower():
            return it
    raise ValueError(f"Grupo típico '{query}' não encontrado no ComboBox ({len(items)} opções).")


def apply_typical_load(
    drv: EberickDriver,
    floor_name: str,
    elem_type: str,
    group_name: str,
    targets: Sequence[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Aplica um grupo de Carga Típica de forma otimizada a um ou mais elementos (`laje` ou `viga` parede):
      1. Abre apenas o 1º elemento (`targets[0]`), seleciona `group_name` no ComboBox
         (`1235` em `Laje`, ou `Botão 510 -> ComboBox 120` em `Viga -> Parede`) e confirma com `OK`.
      2. Se houver múltiplos alvos (`targets[1:]`), replica em lote usando `cpdados`
         (`Grupo de carga` para lajes / `Carga de parede` para vigas) em uma única operação CAD!
    """
    check_abort()
    et = elem_type.strip().lower()
    if et not in ("laje", "lajes", "viga", "vigas", "parede", "paredes"):
        raise ValueError("`elem_type` deve ser 'laje' ou 'viga' (parede sobre viga).")
    is_slab = et in ("laje", "lajes")
    tgt_list = [t.strip() for t in targets if t and t.strip()]
    if not tgt_list:
        raise ValueError("Informe ao menos um elemento alvo em `targets` (ex.: ['L202', 'L203']).")

    if not apply:
        return {
            "mode": "dry_run",
            "pavimento": floor_name,
            "subnivel": sublevel,
            "tipo": "laje" if is_slab else "viga_parede",
            "grupo": group_name,
            "elemento_referencia": tgt_list[0],
            "replicar_via_cpdados": tgt_list[1:],
            "note": "Dry-run: passe --apply (ou apply=True) para aplicar o grupo típico e replicar via cpdados.",
        }

    _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    # Locate reference element coordinates via fast CRQ export
    fd, tmp_crq = tempfile.mkstemp(prefix="eberick_tl_", suffix=".crq")
    os.close(fd)
    try:
        drv.export_croqui(floor_name, tmp_crq, sublevel=sublevel, apply=True)
        parsed = parse_crq_elements(tmp_crq, floor_name=floor_name, sublevel=sublevel)
    finally:
        if os.path.exists(tmp_crq):
            try:
                os.remove(tmp_crq)
            except Exception:
                pass

    ref_name = tgt_list[0]
    ref_pt = _find_element_point(parsed["elements"], ref_name, "laje" if is_slab else "viga")
    if ref_pt is None:
        raise ValueError(f"Elemento referência '{ref_name}' não encontrado no croqui de '{floor_name}'.")

    px, py = ref_pt
    chosen_group = None
    if is_slab:
        # On Eberick slabs, the clickable symbol text sits ~8 cm above centroid (y + 8)
        dlg = None
        for dy in (8.0, 0.0, -8.0, 14.0):
            cand = _double_click_world_point(drv, px, py + dy, prefer_type="Laje", hy=35.0)
            if cand and "laje" in cand[1].lower():
                dlg = cand
                break
            if cand:
                drv.close_dialog(cand[0])
        if not dlg:
            raise RuntimeError(f"Não foi possível abrir o diálogo 'Laje' para '{ref_name}' em ({px}, {py}).")
        dh = dlg[0]
        try:
            cb_h = drv._find_visible_ctrl(dh, 1235)
            items = get_combo_items(cb_h)
            chosen_group = _match_combo_label(items, group_name)
            drv.select_combo_item(dh, 1235, chosen_group)
            safe_sleep(0.25)
            drv.click_button(dh, 1)
            safe_sleep(0.5)
        except Exception:
            drv.close_dialog(dh)
            raise
    else:
        dlg = _double_click_world_point(drv, px, py, prefer_type="Viga", hy=35.0)
        if not dlg or "viga" not in dlg[1].lower():
            if dlg:
                drv.close_dialog(dlg[0])
            raise RuntimeError(f"Não foi possível abrir o diálogo 'Viga' para '{ref_name}' em ({px}, {py}).")
        dh = dlg[0]
        try:
            drv.click_button(dh, 510)  # Editar... (Carga de parede)
            safe_sleep(0.55)
            sub = [d for d in drv.list_dialogs() if d[0] != dh]
            if not sub:
                raise RuntimeError("Subdiálogo 'Parede' não abriu a partir da viga (botão 510).")
            dh_p = sub[0][0]
            try:
                cb_h = drv._find_visible_ctrl(dh_p, 120)
                items = get_combo_items(cb_h)
                chosen_group = _match_combo_label(items, group_name)
                drv.select_combo_item(dh_p, 120, chosen_group)
                safe_sleep(0.25)
                drv.click_button(dh_p, 1)
                safe_sleep(0.45)
            except Exception:
                drv.close_dialog(dh_p)
                raise
            drv.click_button(dh, 1)
            safe_sleep(0.5)
        except Exception:
            drv.close_dialog(dh)
            raise

    cp_res = None
    if len(tgt_list) > 1:
        props = ["grupo de carga"] if is_slab else ["carga de parede"]
        cp_res = copy_data(
            drv,
            floor_name=floor_name,
            source_name=ref_name,
            target_names=tgt_list[1:],
            properties=props,
            sublevel=sublevel,
            apply=True,
        )

    return {
        "mode": "applied",
        "pavimento": floor_name,
        "subnivel": sublevel,
        "tipo": "laje" if is_slab else "viga_parede",
        "grupo_aplicado": chosen_group,
        "elemento_referencia": ref_name,
        "alvos_replicados": tgt_list[1:],
        "cpdados_result": cp_res,
    }
