# -*- coding: utf-8 -*-
"""
Controle completo de Níveis (Layers), Isolamento e Perfis de Níveis no ambiente CAD do AltoQi Eberick.

Recursos suportados (guia `DESENHO -> Níveis`):
  - Leitura e troca do **Perfil de níveis** corrente (ex.: `Geral`, `Personalizado`,
    `Croqui`, `Forma`, `Detalhamento`, `Diagramas`, `Locação`) via dropdown da Ribbon.
  - **Isolar nível** (`isonivel`) e **Desligar nível** (`deslnivel`) por nome de elemento
    (ex.: `--name V2` ou `--name P1`) ou coordenadas XY diretas.
  - Listagem e edição individual de níveis no diálogo **`Níveis`** (`DESENHO -> Níveis`),
    incluindo `Visível`, `Ativo`, `Nível atual da janela corrente` e `Gravar perfil...`.
"""

import time
from typing import Any, Dict, List, Optional, Tuple
import win32con
import win32gui
from pywinauto import mouse
from pywinauto.keyboard import send_keys

from eberick_agent.core.driver import (
    EberickDriver,
    check_abort,
    safe_sleep,
)
from eberick_agent.core.cad_editor import (
    _open_croqui_or_sublevel,
    locate_elements_in_croqui,
)


# Coordenadas relativas à janela maximizada do Eberick 2026 (1920x1080):
# Guia DESENHO -> grupo Níveis
DESENHO_TAB_XY = (225, 48)
NIVEIS_BTN_XY = (788, 115)
PERFIL_COMBO_XY = (880, 86)
PERFIL_TEXT_RECT = (816, 70, 922, 102)


def _find_active_tab_title(drv: EberickDriver) -> Optional[str]:
    """Retorna o título da aba MDI atualmente selecionada no Eberick (ou None se nenhuma aberta)."""
    try:
        for nm, ti in drv.list_croqui_tabs():
            try:
                if ti.is_selected():
                    return nm
            except Exception:
                continue
    except Exception:
        pass
    return None


def _has_active_cad_canvas(drv: EberickDriver) -> bool:
    """Verifica se há um canvas CAD ativo (`TCadPlot` visível + barra `Comando` no rodapé)."""
    has_plot = False

    def _cb(h, _):
        nonlocal has_plot
        if not has_plot and win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "TCadPlot":
            r = win32gui.GetWindowRect(h)
            if (r[2] - r[0]) > 150 and (r[3] - r[1]) > 150:
                has_plot = True

    win32gui.EnumChildWindows(drv.main_hwnd, _cb, None)
    if not has_plot:
        return False
    drv._refresh_status_bar()
    return drv.cmd_edit is not None


def _open_floor_cad_window(
    drv: EberickDriver,
    floor_name: str,
    window: str = "croqui",
    sublevel: Optional[str] = None,
) -> str:
    """Abre/ativa `Croqui`, `Desenho` ou `Forma` do pavimento `floor_name` validando que ele existe."""
    win_kind = (window or "croqui").strip().lower()
    if win_kind not in ("croqui", "desenho", "forma"):
        raise ValueError(f"Tipo de janela CAD inválido: '{window}'. Use 'croqui', 'desenho' ou 'forma'.")

    if win_kind == "croqui":
        opened = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
        if not opened:
            avail = []
            try:
                avail = [p["nome"] for p in drv.list_floors().get("pavimentos", [])]
            except Exception:
                pass
            raise ValueError(
                f"Pavimento '{floor_name}' não encontrado no projeto '{drv.get_project_name()}' "
                f"(ou não foi possível abrir seu Croqui). Pavimentos disponíveis: {avail}"
            )
        return opened

    prefix = "desenho" if win_kind == "desenho" else "forma"
    needle_tab = f"{prefix}-{floor_name.strip().lower()}"
    for nm, ti in drv.list_croqui_tabs():
        if needle_tab in nm.strip().lower():
            r = ti.rectangle()
            if r.width() > 20 and r.height() > 5:
                mouse.click(coords=(r.left + min(40, r.width() // 3), r.mid_point().y))
            else:
                ti.select()
            safe_sleep(0.5)
            drv._refresh_status_bar()
            return nm

    if win_kind == "desenho" and hasattr(drv, "open_desenho_window"):
        res_open = drv.open_desenho_window(floor_name)
        drv._refresh_status_bar()
        return (res_open.get("tab") if isinstance(res_open, dict) else res_open) or f"Desenho-{floor_name}"

    if not drv.tree_hwnd:
        raise RuntimeError("Árvore 'Edificação' não encontrada para abrir a janela solicitada.")
    tv_w32 = drv.app_w32.window(handle=drv.tree_hwnd).wrapper_object()
    fl_low = floor_name.strip().lower()

    def _find_fl(node):
        if (node.text() or "").strip().lower() == fl_low:
            return node
        if (node.text() or "").strip().lower() == "pavimentos":
            try:
                node.expand()
                safe_sleep(0.15)
            except Exception:
                pass
        for ch in node.children():
            r = _find_fl(ch)
            if r is not None:
                return r
        return None

    rt = tv_w32.tree_root()
    fl_node = None
    while rt is not None and fl_node is None:
        fl_node = _find_fl(rt)
        rt = rt.next_item() if hasattr(rt, "next_item") else None
    if fl_node is None:
        avail = []
        try:
            avail = [p["nome"] for p in drv.list_floors().get("pavimentos", [])]
        except Exception:
            pass
        raise ValueError(
            f"Pavimento '{floor_name}' não encontrado no projeto '{drv.get_project_name()}'. "
            f"Pavimentos disponíveis: {avail}"
        )
    fl_node.expand()
    safe_sleep(0.2)
    child_lbl = "forma" if win_kind == "forma" else "desenho"
    target_node = next((ch for ch in fl_node.children() if (ch.text() or "").strip().lower() == child_lbl), None)
    if target_node is None:
        raise ValueError(f"Nó '{child_lbl.capitalize()}' não encontrado sob '{floor_name}' na árvore Edificação.")
    target_node.ensure_visible()
    target_node.select()
    safe_sleep(0.15)
    send_keys("{ENTER}", pause=0.05)
    safe_sleep(0.8)
    drv._refresh_status_bar()
    return _find_active_tab_title(drv) or f"{child_lbl.capitalize()}-{floor_name}"


def _ensure_cad_window_active(
    drv: EberickDriver,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    window: str = "croqui",
) -> str:
    """
    Garante que exista uma janela CAD (Croqui, Desenho ou Forma — única situação em que a
    guia `DESENHO -> Níveis` e a barra `Comando` existem!) ativa antes de manipular níveis.
    """
    if floor_name:
        tab_title = _open_floor_cad_window(drv, floor_name, window=window, sublevel=sublevel)
    else:
        tab_title = _find_active_tab_title(drv)

    if not _has_active_cad_canvas(drv):
        cur_desc = f"'{tab_title}'" if tab_title else "nenhuma janela aberta"
        raise RuntimeError(
            f"Nenhuma janela CAD (Croqui, Desenho ou Forma) está ativa no Eberick (aba atual: {cur_desc}). "
            f"A guia 'DESENHO -> Níveis' só fica disponível quando há uma janela CAD ativa (não aparece "
            f"com o projeto vazio nem em painéis como Vigas/Pilares/Pórtico 3D). "
            f"Abra um Croqui/Desenho/Forma ou informe `--floor <pavimento> [--window croqui|desenho|forma]`."
        )
    return _find_active_tab_title(drv) or tab_title or "(janela CAD ativa)"


def _select_desenho_tab(drv: EberickDriver) -> None:
    drv._bring_to_front_maximized()
    mouse.click(coords=DESENHO_TAB_XY)
    safe_sleep(0.35)


def _open_profile_popup(drv: EberickDriver) -> Tuple[Optional[int], List[Dict[str, Any]]]:
    """Abre o dropdown de Perfis de níveis na guia DESENHO e lista itens + seleção atual via UIA."""
    _select_desenho_tab(drv)
    mouse.click(coords=PERFIL_COMBO_XY)
    safe_sleep(0.4)
    items: List[Dict[str, Any]] = []
    popup_hwnd = None
    for ph in drv._find_qt_popups():
        try:
            pw = drv.app_uia.window(handle=ph)
            found = []
            for it in pw.descendants(control_type="ListItem"):
                txt = (it.window_text() or "").strip()
                if txt:
                    r = it.rectangle()
                    try:
                        sel = bool(it.is_selected())
                    except Exception:
                        sel = False
                    found.append({
                        "name": txt,
                        "selected": sel,
                        "rect": [r.left, r.top, r.right, r.bottom],
                    })
            if found:
                popup_hwnd = ph
                items = found
                break
        except Exception:
            continue
    return popup_hwnd, items


def get_layer_profile(
    drv: EberickDriver,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    window: str = "croqui",
) -> Dict[str, Any]:
    """
    Lê o perfil de níveis ativo (ex.: 'Geral', 'Personalizado', 'Croqui') e lista todos os
    perfis disponíveis no dropdown da guia `DESENHO -> Níveis` via UIA `is_selected()`.
    Valida que existe uma janela CAD (Croqui, Desenho ou Forma) ativa antes de acessar a guia DESENHO.
    """
    check_abort()
    drv.ensure_project_open()
    active_tab = _ensure_cad_window_active(drv, floor_name=floor_name, sublevel=sublevel, window=window)
    drv.cancel_all()

    popup_hwnd, items = _open_profile_popup(drv)
    profiles = [it["name"] for it in items]
    current = next((it["name"] for it in items if it.get("selected")), None)
    if popup_hwnd is not None:
        send_keys("{ESC}", pause=0.05)
        safe_sleep(0.2)

    return {
        "action": "get_layer_profile",
        "active_tab": active_tab,
        "current_profile": current,
        "available_profiles": profiles,
    }


def set_layer_profile(
    drv: EberickDriver,
    profile_name: str,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    window: str = "croqui",
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Altera o perfil de níveis da janela CAD ativa (guia `DESENHO -> Níveis`).
    Use `profile_name="Geral"` para restaurar todos os níveis após `isonivel` ou `deslnivel`.
    Valida que existe uma janela CAD (Croqui, Desenho ou Forma) ativa. Dry-run por padrão (`apply=False`).
    """
    check_abort()
    drv.ensure_project_open()
    active_tab = _ensure_cad_window_active(drv, floor_name=floor_name, sublevel=sublevel, window=window)
    drv.cancel_all()

    popup_hwnd, items = _open_profile_popup(drv)
    profiles = [it["name"] for it in items]
    before_profile = next((it["name"] for it in items if it.get("selected")), None)

    target = None
    needle = profile_name.strip().lower()
    for exact in (True, False):
        for it in items:
            t = it["name"].lower()
            if (t == needle) if exact else (needle in t):
                target = it
                break
        if target:
            break

    if target is None:
        if popup_hwnd is not None:
            send_keys("{ESC}", pause=0.05)
        raise ValueError(
            f"Perfil de níveis '{profile_name}' não encontrado no dropdown. Disponíveis: {profiles}"
        )

    if not apply:
        if popup_hwnd is not None:
            send_keys("{ESC}", pause=0.05)
            safe_sleep(0.2)
        return {
            "action": "set_layer_profile",
            "applied": False,
            "active_tab": active_tab,
            "current_profile": before_profile,
            "target_profile": target["name"],
            "available_profiles": profiles,
            "note": "Dry-run: passe --apply (ou apply=True) para aplicar o perfil de níveis.",
        }

    # Seleciona via Windows UIA SelectionItemPattern.Select() + Enter (fallback setas + Enter; zero mouse na lista!)
    pw = drv.app_uia.window(handle=popup_hwnd)
    sel_res = drv.select_qt_list_item(pw, target["name"], send_enter=True)
    safe_sleep(0.25)

    return {
        "action": "set_layer_profile",
        "applied": True,
        "active_tab": active_tab,
        "previous_profile": before_profile,
        "selected_profile": target["name"],
        "selection_method": (sel_res or {}).get("mode"),
        "available_profiles": profiles,
    }


def _run_layer_pick_cmd(
    drv: EberickDriver,
    native_cmd: str,
    action_label: str,
    floor_name: str,
    names: Optional[List[str]] = None,
    coords: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Executa `isonivel` (Isolar nível) ou `deslnivel` (Desligar nível) por nomes ou coords."""
    check_abort()
    drv.ensure_project_open()

    picks: List[Dict[str, Any]] = []
    if names:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names)
        for el in loc.get("elementos") or []:
            if el.get("pick_xy"):
                picks.append({
                    "source": "element",
                    "nome": el["nome"],
                    "tipo": el["tipo"],
                    "xy": el["pick_xy"],
                })
        found_names = {p["nome"].upper() for p in picks}
        missing = [n for n in names if n.strip().upper() not in found_names]
        if missing:
            raise ValueError(f"Elemento(s) não encontrado(s) em '{floor_name}': {missing}")
    if coords:
        for pt in coords:
            picks.append({"source": "coord", "xy": [float(pt[0]), float(pt[1])]})
    if not picks:
        raise ValueError("Informe ao menos um elemento (`names`) ou coordenada (`coords`).")

    plan = {
        "action": action_label,
        "command": native_cmd,
        "applied": bool(apply),
        "floor": floor_name,
        "sublevel": sublevel,
        "targets": picks,
    }
    if not apply:
        plan["note"] = (
            f"Dry-run: passe --apply para executar '{native_cmd}' nos elementos acima "
            f"(para restaurar todos os níveis depois, use `layers profile Geral --apply`)."
        )
        return plan

    active_tab = _ensure_cad_window_active(drv, floor_name=floor_name, sublevel=sublevel, window="croqui")
    drv.cancel_all()

    drv.send_command(native_cmd, wait_after=0.45)
    trace = [{"step": "start", "prompt": drv.get_prompt()}]
    for p in picks:
        x, y = p["xy"]
        pb = drv.get_prompt()
        drv.send_coord(x, y, wait_after=0.4)
        trace.append({"step": "pick", "target": p, "prompt_before": pb, "prompt_after": drv.get_prompt()})

    # Confirm selection with <Enter>
    drv.send_command("", wait_after=0.45)
    pa_end = drv.get_prompt()
    trace.append({"step": "confirm_enter", "prompt_after": pa_end})
    drv.cancel_all()

    return {
        **plan,
        "active_tab": active_tab,
        "final_prompt": drv.get_prompt(),
        "hint_restore": "Use `eberick-cli cad layers profile Geral --apply` para voltar ao perfil Geral.",
        "trace": trace,
    }


def isolate_element_layers(
    drv: EberickDriver,
    floor_name: str,
    names: Optional[List[str]] = None,
    coords: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Isola (`isonivel`) apenas os níveis dos elementos informados (muda perfil para Personalizado)."""
    return _run_layer_pick_cmd(
        drv,
        native_cmd="isonivel",
        action_label="isolate_element_layers",
        floor_name=floor_name,
        names=names,
        coords=coords,
        sublevel=sublevel,
        apply=apply,
    )


def hide_element_layers(
    drv: EberickDriver,
    floor_name: str,
    names: Optional[List[str]] = None,
    coords: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Desliga (`deslnivel`) os níveis dos elementos informados."""
    return _run_layer_pick_cmd(
        drv,
        native_cmd="deslnivel",
        action_label="hide_element_layers",
        floor_name=floor_name,
        names=names,
        coords=coords,
        sublevel=sublevel,
        apply=apply,
    )


def _open_niveis_dialog(drv: EberickDriver) -> int:
    _select_desenho_tab(drv)
    before = {h for h, _, _ in drv.list_dialogs()}
    mouse.click(coords=NIVEIS_BTN_XY)
    safe_sleep(0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    if not new_dlgs:
        raise RuntimeError("Diálogo 'Níveis' não abriu a partir da guia DESENHO -> Níveis.")
    return new_dlgs[0][0]


def _inspect_listbox_layer_via_props(drv: EberickDriver, dlg_hwnd: int, lb_hwnd: int, idx: int) -> Dict[str, Any]:
    """Seleciona exclusivamente o item `idx` no ListBox id=101, abre 'Propriedades...' e lê Nome/Visível/Ativo."""
    cnt = win32gui.SendMessage(lb_hwnd, win32con.LB_GETCOUNT, 0, 0)
    # Deselect all then select only idx
    win32gui.SendMessage(lb_hwnd, win32con.LB_SETSEL, 0, -1)
    win32gui.SendMessage(lb_hwnd, win32con.LB_SETSEL, 1, idx)
    safe_sleep(0.08)

    before = {h for h, _, _ in drv.list_dialogs()}
    drv.click_button(dlg_hwnd, 106)  # Propriedades...
    end = time.time() + 3.0
    p_dlg = None
    while time.time() < end:
        nd = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
        if nd:
            p_dlg = nd[0][0]
            break
        safe_sleep(0.08)
    if not p_dlg:
        raise RuntimeError(f"Subdiálogo 'Propriedades do nível' não abriu para índice {idx}/{cnt}.")

    try:
        sc = drv.dump_dialog_schema(p_dlg, crawl_tabs=False)
        ctrls = {c["id"]: c for c in sc.get("controls", [])}
        nome = (ctrls.get(102) or {}).get("value") or ""
        visivel = bool((ctrls.get(109) or {}).get("checked"))
        ativo = bool((ctrls.get(110) or {}).get("checked"))
        return {"index": idx, "nome": nome, "visivel": visivel, "ativo": ativo}
    finally:
        drv.close_dialog(p_dlg)
        safe_sleep(0.1)


def list_layers(
    drv: EberickDriver,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    window: str = "croqui",
    in_use_only: bool = True,
) -> Dict[str, Any]:
    """
    Lista os níveis de desenho da janela CAD ativa (`DESENHO -> Níveis`).
      - `in_use_only=True` (padrão): retorna cada nível em uso na janela com `nome`, `visivel` e `ativo`.
      - `in_use_only=False`: retorna o catálogo completo de níveis do projeto (ComboBox `id=107`).
    """
    check_abort()
    drv.ensure_project_open()
    active_tab = _ensure_cad_window_active(drv, floor_name=floor_name, sublevel=sublevel, window=window)
    drv.cancel_all()

    dh = _open_niveis_dialog(drv)
    try:
        sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
        cb_ctrl = next((c for c in sc.get("controls", []) if c["id"] == 107), None)
        cb_hwnd = drv._find_visible_ctrl(dh, 107)
        cur_layer = ""
        if cb_hwnd:
            sel = win32gui.SendMessage(cb_hwnd, win32con.CB_GETCURSEL, 0, 0)
            items_107 = (cb_ctrl or {}).get("items") or []
            if 0 <= sel < len(items_107):
                cur_layer = items_107[sel]

        if not in_use_only:
            all_names = (cb_ctrl or {}).get("items") or []
            return {
                "action": "list_layers",
                "active_tab": active_tab,
                "mode": "todos",
                "current_layer": cur_layer,
                "count": len(all_names),
                "layers": all_names,
            }

        drv.click_button(dh, 110)  # Em uso na janela
        safe_sleep(0.25)
        lb_hwnd = drv._find_visible_ctrl(dh, 101)
        cnt = win32gui.SendMessage(lb_hwnd, win32con.LB_GETCOUNT, 0, 0) if lb_hwnd else 0
        layers = []
        for idx in range(cnt):
            check_abort()
            layers.append(_inspect_listbox_layer_via_props(drv, dh, lb_hwnd, idx))
        return {
            "action": "list_layers",
            "active_tab": active_tab,
            "mode": "em_uso_na_janela",
            "current_layer": cur_layer,
            "count": len(layers),
            "layers": layers,
        }
    finally:
        drv.close_dialog(dh)
        safe_sleep(0.15)


def set_layers(
    drv: EberickDriver,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    window: str = "croqui",
    show: Optional[List[str]] = None,
    hide: Optional[List[str]] = None,
    activate: Optional[List[str]] = None,
    deactivate: Optional[List[str]] = None,
    current_layer: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Altera propriedades (`Visível`, `Ativo`, `Nível atual`) de níveis específicos na janela
    `DESENHO -> Níveis` da janela CAD ativa (Croqui, Desenho ou Forma). Dry-run por padrão (`apply=False`).
    """
    check_abort()
    drv.ensure_project_open()

    show_set = {s.strip().lower() for s in (show or []) if s.strip()}
    hide_set = {s.strip().lower() for s in (hide or []) if s.strip()}
    act_set = {s.strip().lower() for s in (activate or []) if s.strip()}
    deact_set = {s.strip().lower() for s in (deactivate or []) if s.strip()}
    all_targets = show_set | hide_set | act_set | deact_set

    if not all_targets and not current_layer:
        raise ValueError("Informe ao menos uma alteração (`show`, `hide`, `activate`, `deactivate` ou `current_layer`).")

    plan = {
        "action": "set_layers",
        "applied": bool(apply),
        "floor": floor_name,
        "sublevel": sublevel,
        "window": window,
        "show": sorted(show_set),
        "hide": sorted(hide_set),
        "activate": sorted(act_set),
        "deactivate": sorted(deact_set),
        "current_layer": current_layer,
    }
    if not apply:
        plan["note"] = "Dry-run: passe --apply (ou apply=True) para aplicar as alterações de níveis."
        return plan

    active_tab = _ensure_cad_window_active(drv, floor_name=floor_name, sublevel=sublevel, window=window)
    drv.cancel_all()

    dh = _open_niveis_dialog(drv)
    changes = []
    try:
        if all_targets:
            # Start with 'Em uso na janela' (fast!), fallback to 'Todos' only if any target not found
            drv.click_button(dh, 110)
            safe_sleep(0.25)
            lb_hwnd = drv._find_visible_ctrl(dh, 101)
            cnt = win32gui.SendMessage(lb_hwnd, win32con.LB_GETCOUNT, 0, 0) if lb_hwnd else 0
            remaining = set(all_targets)

            for idx in range(cnt):
                check_abort()
                if not remaining:
                    break
                win32gui.SendMessage(lb_hwnd, win32con.LB_SETSEL, 0, -1)
                win32gui.SendMessage(lb_hwnd, win32con.LB_SETSEL, 1, idx)
                safe_sleep(0.08)
                before = {h for h, _, _ in drv.list_dialogs()}
                drv.click_button(dh, 106)
                p_dlg = None
                end = time.time() + 3.0
                while time.time() < end:
                    nd = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
                    if nd:
                        p_dlg = nd[0][0]
                        break
                    safe_sleep(0.08)
                if not p_dlg:
                    continue

                sc = drv.dump_dialog_schema(p_dlg, crawl_tabs=False)
                ctrls = {c["id"]: c for c in sc.get("controls", [])}
                nome = ((ctrls.get(102) or {}).get("value") or "").strip()
                nl = nome.lower()
                matched_keys = [k for k in remaining if k == nl or k in nl]
                if matched_keys:
                    new_vis = True if any(k in show_set for k in matched_keys) else (False if any(k in hide_set for k in matched_keys) else None)
                    new_act = True if any(k in act_set for k in matched_keys) else (False if any(k in deact_set for k in matched_keys) else None)
                    if new_vis is not None:
                        drv.set_checkbox(p_dlg, 109, new_vis)
                    if new_act is not None:
                        drv.set_checkbox(p_dlg, 110, new_act)
                    drv.click_button(p_dlg, 1)  # OK on Propriedades do nível
                    safe_sleep(0.15)
                    changes.append({"nome": nome, "visivel": new_vis, "ativo": new_act})
                    for k in matched_keys:
                        remaining.discard(k)
                else:
                    drv.close_dialog(p_dlg)
                    safe_sleep(0.08)

        if current_layer:
            drv.select_combo_item(dh, 107, current_layer)
            safe_sleep(0.15)

        drv.click_button(dh, 1)  # OK on Níveis
        safe_sleep(0.35)
    except Exception:
        drv.close_dialog(dh)
        raise

    return {
        **plan,
        "active_tab": active_tab,
        "changes": changes,
    }

