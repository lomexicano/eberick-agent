# -*- coding: utf-8 -*-
"""
Lançamento de elementos inclinados no AltoQi Eberick 2026:
  - Rampas estruturais (`rampa`): laje inclinada independente (R1, R2...) com suporte aos
    13 tipos de laje do Eberick (Maciça, Nervurada, Pré-moldada, Treliçada 1D/2D, Painéis,
    Vigota protendida, Alveolar) e linhas guia temporárias automáticas.
  - Vigas inclinadas:
      * Concreto armado (`vigaincl`): retangular, T, I, L, L inv., T inv., elevações ini/fim
      * Genérica (`vigagincl`): aço/concreto/madeira, classe, família, grupo, seção, rotação
      * Metálica (`vigamincl`): aço estrutural, classe, família, grupo, seção, rotação
  - Barras inclinadas (`barraincl`): bordos livres (largura=0) ou contornos com deslocamento
    de eixo (largura > 0), conectando nós/pilares entre pavimento superior e inferior.

Todos os comandos de mutação são **dry-run por padrão** (`apply=False`) e aceitam resolução
automática de nós/pilares por nome (`from_node="P1"`, `to_node="P4"`) ou coordenadas XY diretas.
"""

from typing import Any, Dict, List, Optional, Tuple
import win32gui

from eberick_agent.core.driver import (
    BM_CLICK,
    EberickDriver,
    check_abort,
    safe_sleep,
)
from eberick_agent.core.cad_editor import (
    _open_croqui_or_sublevel,
    locate_elements_in_croqui,
)


RAMP_SLAB_TYPES = (
    "Maciça",
    "Nervurada",
    "Pré-moldada",
    "Treliçada 1D",
    "Treliçada 2D",
    "Treliçada com forma metálica 1D",
    "Treliçada com forma metálica 2D",
    "Painel com enchimento 1D",
    "Painel com enchimento 2D",
    "Painel maciço 1D",
    "Painel maciço 2D",
    "Vigota protendida",
    "Alveolar",
)

INCLINED_BEAM_KINDS = {
    "concreto": "vigaincl",
    "generica": "vigagincl",
    "genérica": "vigagincl",
    "metalica": "vigamincl",
    "metálica": "vigamincl",
}


def _resolve_node_coord(
    drv: EberickDriver,
    floor_name: str,
    node_name: Optional[str],
    xy: Optional[Tuple[float, float]],
    sublevel: Optional[str] = None,
    role: str = "origem",
) -> Tuple[Tuple[float, float], Dict[str, Any]]:
    """Resolve um ponto de nó/pilar a partir de coordenada direta ou nome no croqui."""
    if xy is not None:
        pt = (float(xy[0]), float(xy[1]))
        return pt, {"source": "coord", "floor": floor_name, "sublevel": sublevel, "xy": [pt[0], pt[1]]}
    if not node_name:
        raise ValueError(f"Informe o nó/pilar de {role} (por nome ou coordenada X,Y).")
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[node_name])
    elems = loc.get("elementos") or []
    if not elems:
        raise ValueError(
            f"Elemento '{node_name}' ({role}) não encontrado no croqui de '{floor_name}'"
            + (f" ({sublevel})" if sublevel else "")
            + "."
        )
    # Prefer pillar/foundation if multiple elements share the name
    el = next((e for e in elems if e.get("tipo") in ("pilar", "pilar_fundacao")), elems[0])
    pt_list = el.get("pick_xy")
    if not pt_list or len(pt_list) < 2:
        raise ValueError(f"Elemento '{node_name}' em '{floor_name}' não possui coordenada pick_xy válida.")
    pt = (float(pt_list[0]), float(pt_list[1]))
    return pt, {
        "source": "element",
        "floor": floor_name,
        "sublevel": sublevel,
        "nome": el.get("nome"),
        "tipo": el.get("tipo"),
        "xy": [pt[0], pt[1]],
    }


def _read_unexpected_dialog_texts(drv: EberickDriver, dlg_hwnd: int) -> List[str]:
    sc = drv.dump_dialog_schema(dlg_hwnd, crawl_tabs=False)
    return [
        c.get("text")
        for c in sc.get("controls", [])
        if c.get("class", "").lower() == "static" and c.get("text")
    ]


def _maybe_resolve_node_disambiguation(drv: EberickDriver) -> Optional[Dict[str, Any]]:
    """Se o clique/coordenada em um nó abrir 'Seleção (1 de N)', escolhe Pilar/Fundação/Nó."""
    dlgs = drv.list_dialogs()
    for _, dt, _ in dlgs:
        if "sele" in (dt or "").lower() and " de " in (dt or "").lower():
            for pref in ("Pilar", "Fundação", "Nó"):
                res = drv.resolve_selection_disambiguation(pref)
                if res:
                    safe_sleep(0.35)
                    return res
            res = drv.resolve_selection_disambiguation(None)
            safe_sleep(0.35)
            return res
    return None


def _click_clear_if_enabled(drv: EberickDriver, dlg_hwnd: int, ctrl_id: int) -> bool:
    btn = drv._find_visible_ctrl(dlg_hwnd, ctrl_id)
    if btn and win32gui.IsWindowEnabled(btn):
        win32gui.PostMessage(btn, BM_CLICK, 0, 0)
        safe_sleep(0.2)
        return True
    return False


# ==============================================================================
# 1. RAMPA ESTRUTURAL (LAJE INCLINADA — `rampa`)
# ==============================================================================

def launch_ramp(
    drv: EberickDriver,
    floor_top: str,
    pt_apoio: Tuple[float, float],
    pt_base: Tuple[float, float],
    floor_base: Optional[str] = None,
    sublevel_top: Optional[str] = None,
    pt_lat1: Optional[Tuple[float, float]] = None,
    pt_lat2: Optional[Tuple[float, float]] = None,
    guide_lat1: Optional[Tuple[Tuple[float, float], Tuple[float, float]]] = None,
    guide_lat2: Optional[Tuple[Tuple[float, float], Tuple[float, float]]] = None,
    cleanup_guides: bool = True,
    name: Optional[str] = None,
    tipo: str = "Maciça",
    ambiente: Optional[str] = None,
    grupo: Optional[str] = None,
    acidental: Optional[float] = None,
    revestimento: Optional[float] = None,
    espessura: Optional[float] = None,
    ec: Optional[float] = None,
    ee: Optional[float] = None,
    enx: Optional[float] = None,
    eny: Optional[float] = None,
    enchimento_tipo: Optional[str] = None,
    enchimento_dim: Optional[str] = None,
    vigota_tipo: Optional[str] = None,
    vigota_arranjo: Optional[str] = None,
    vigota_altura: Optional[str] = None,
    clear_extra: bool = False,
    clear_temp: bool = False,
    lateral_width: float = 0.0,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lança uma rampa estrutural (`rampa` — laje inclinada independente R1, R2...) do
    `floor_top` até `floor_base` puramente por coordenadas:
      0. Desenha linhas guia estendidas temporárias (`guide_lat1`/`guide_lat2`) se não
         houver vigas/linhas laterais no croqui superior.
      1. Abre `floor_top` e executa `rampa` (diálogo 'Rampa').
      2. Aplica `Tipo` primeiro (id=563) para habilitar/desabilitar campos de seção/enchimento,
         depois aplica demais parâmetros (Nome, Ambiente, Grupo, Acidental, Revestimento,
         Espessura, ec/ee/enx/eny, Enchimento, Vigota protendida) e confirma OK.
      3. Envia coordenadas das 3 linhas superiores (`apoio`, `lateral_1`, `lateral_2`) com
         validação estrita de avanço do prompt a cada passo.
      4. Confirma o diálogo intermediário `'Barra'` (id=803 Largura, id=806 Nível inferior).
      5. Envia `pt_base` no croqui do pavimento inferior (não abre `'Ajustar degraus'`).
      6. Apaga automaticamente as linhas guia temporárias (se `cleanup_guides=True`).
    """
    check_abort()
    drv.ensure_project_open()

    if pt_lat1 is None and guide_lat1 is None:
        raise ValueError("Informe `pt_lat1` ou `guide_lat1` para a 1ª lateral da rampa.")
    if pt_lat2 is None and guide_lat2 is None:
        raise ValueError("Informe `pt_lat2` ou `guide_lat2` para a 2ª lateral da rampa.")

    # Build ordered field list (Tipo MUST be applied before dependent fields; Grupo before custom loads!)
    ordered_fields: List[Tuple[str, str]] = []
    if tipo is not None:
        ordered_fields.append(("563", str(tipo)))
    if name is not None:
        ordered_fields.append(("801", str(name)))
    if ambiente is not None:
        ordered_fields.append(("828", str(ambiente)))
    if grupo is not None:
        ordered_fields.append(("1235", str(grupo)))
    elif acidental is not None or revestimento is not None:
        # Setting custom loads requires Grupo = 'Nenhum' so Edit boxes 562/561 are editable
        ordered_fields.append(("1235", "Nenhum"))
    if acidental is not None:
        ordered_fields.append(("562", drv._fmt_num(acidental)))
    if revestimento is not None:
        ordered_fields.append(("561", drv._fmt_num(revestimento)))
    if enchimento_tipo is not None:
        ordered_fields.append(("647", str(enchimento_tipo)))
    if enchimento_dim is not None:
        ordered_fields.append(("648", str(enchimento_dim)))
    if espessura is not None:
        ordered_fields.append(("558", drv._fmt_num(espessura)))
    if ec is not None:
        ordered_fields.append(("557", drv._fmt_num(ec)))
    if ee is not None:
        ordered_fields.append(("556", drv._fmt_num(ee)))
    if enx is not None:
        ordered_fields.append(("555", drv._fmt_num(enx)))
    if eny is not None:
        ordered_fields.append(("554", drv._fmt_num(eny)))
    if vigota_tipo is not None:
        ordered_fields.append(("886", str(vigota_tipo)))
    if vigota_arranjo is not None:
        ordered_fields.append(("888", str(vigota_arranjo)))
    if vigota_altura is not None:
        ordered_fields.append(("889", str(vigota_altura)))

    plan = {
        "action": "launch_ramp",
        "command": "rampa",
        "applied": bool(apply),
        "floor_top": floor_top,
        "sublevel_top": sublevel_top,
        "floor_base": floor_base,
        "tipo": tipo,
        "pt_apoio": [float(pt_apoio[0]), float(pt_apoio[1])],
        "pt_lat1": [float(pt_lat1[0]), float(pt_lat1[1])] if pt_lat1 else None,
        "pt_lat2": [float(pt_lat2[0]), float(pt_lat2[1])] if pt_lat2 else None,
        "guide_lat1": [list(guide_lat1[0]), list(guide_lat1[1])] if guide_lat1 else None,
        "guide_lat2": [list(guide_lat2[0]), list(guide_lat2[1])] if guide_lat2 else None,
        "pt_base": [float(pt_base[0]), float(pt_base[1])],
        "lateral_width": float(lateral_width),
        "fields": dict(ordered_fields),
        "clear_extra": bool(clear_extra),
        "clear_temp": bool(clear_temp),
        "cleanup_guides": bool(cleanup_guides),
    }

    if not apply:
        plan["note"] = "Dry-run: passe --apply (ou apply=True) para lançar a rampa ao vivo no Eberick."
        return plan

    drv.cancel_all()
    active_tab = _open_croqui_or_sublevel(drv, floor_top, sublevel=sublevel_top)

    # Step 0: Draw extended temporary guide lines if requested
    guides_drawn = []
    cleanup_pts = []
    eff_lat1 = pt_lat1
    eff_lat2 = pt_lat2
    if guide_lat1 is not None:
        g1_s, g1_e, g1_mid, g1_clean = drv._extend_guide_segment(guide_lat1[0], guide_lat1[1])
        guides_drawn.append(drv.draw_line(g1_s, g1_e))
        cleanup_pts.append(g1_clean)
        if eff_lat1 is None:
            eff_lat1 = g1_mid
    if guide_lat2 is not None:
        g2_s, g2_e, g2_mid, g2_clean = drv._extend_guide_segment(guide_lat2[0], guide_lat2[1])
        guides_drawn.append(drv.draw_line(g2_s, g2_e))
        cleanup_pts.append(g2_clean)
        if eff_lat2 is None:
            eff_lat2 = g2_mid

    # Step 1: Open 'Rampa' dialog
    before = {h for h, _, _ in drv.list_dialogs()}
    drv.send_command("rampa", wait_after=0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    if not new_dlgs:
        raise RuntimeError(f"Diálogo 'Rampa' não abriu em '{floor_top}'. Prompt='{drv.get_prompt()}'")
    dh, _, _ = new_dlgs[0]

    # Step 2: Optional clear buttons + apply ordered fields
    if clear_extra:
        _click_clear_if_enabled(drv, dh, 651)
    if clear_temp:
        _click_clear_if_enabled(drv, dh, 1281)

    # Apply Tipo first so Eberick refreshes enabled/visible fields cleanly
    applied_fields: Dict[str, Any] = {}
    first_pass = [kv for kv in ordered_fields if kv[0] in ("563", "1235")]
    second_pass = [kv for kv in ordered_fields if kv[0] not in ("563", "1235")]
    if first_pass:
        r1 = drv.fill_dialog(dh, dict(first_pass), confirm=False)
        applied_fields.update(r1.get("applied", r1) if isinstance(r1, dict) else {"step1": r1})
        safe_sleep(0.2)
    r2 = drv.fill_dialog(dh, dict(second_pass), confirm=True)
    applied_fields.update(r2.get("applied", r2) if isinstance(r2, dict) else {"step2": r2})
    safe_sleep(0.45)

    # Verify dialog actually closed (catch validation alerts!)
    rem_dlgs = drv.list_dialogs()
    if rem_dlgs:
        ah, at, _ = rem_dlgs[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        for h, _, _ in drv.list_dialogs():
            drv.close_dialog(h)
        drv.cancel_all()
        raise RuntimeError(f"Erro ao confirmar diálogo 'Rampa': '{at}' -> {txts}")

    # Step 3: Feed the 3 upper-floor lines (apoio, lateral_1, lateral_2)
    prompts_trace: List[Dict[str, Any]] = []
    for idx_pt, (tag, pt) in enumerate([("apoio", pt_apoio), ("lateral_1", eff_lat1), ("lateral_2", eff_lat2)]):
        pb = drv.get_prompt()
        drv.send_coord(pt[0], pt[1], wait_after=0.55)
        pa = drv.get_prompt()
        dlgs_now = drv.list_dialogs()
        prompts_trace.append({
            "step": tag,
            "coord": [float(pt[0]), float(pt[1])],
            "prompt_before": pb,
            "prompt_after": pa,
            "dialogs": [t for _, t, _ in dlgs_now],
        })
        if idx_pt < 2 and dlgs_now:
            ah, at, _ = dlgs_now[0]
            txts = _read_unexpected_dialog_texts(drv, ah)
            drv.close_dialog(ah)
            drv.cancel_all()
            raise RuntimeError(f"Erro no passo '{tag}' coord={pt}: '{at}' -> {txts}")
        if idx_pt < 2 and pa == pb:
            drv.cancel_all()
            raise RuntimeError(
                f"Coordenada {pt} no passo '{tag}' não selecionou nenhuma viga/barra/linha "
                f"(prompt permaneceu em '{pb}')."
            )
        if idx_pt == 2 and not dlgs_now and pa == pb:
            drv.cancel_all()
            raise RuntimeError(
                f"Coordenada {pt} no passo 'lateral_2' não selecionou a 3ª linha e o diálogo "
                f"'Barra' não abriu (prompt='{pb}')."
            )

    # Step 4: Handle mid-dialog 'Barra' (Largura id=803, Nível inferior id=806)
    barra_applied = None
    mid_dlgs = drv.list_dialogs()
    if mid_dlgs:
        mh, mt, _ = mid_dlgs[0]
        if "barra" not in (mt or "").lower():
            txts = _read_unexpected_dialog_texts(drv, mh)
            drv.close_dialog(mh)
            drv.cancel_all()
            raise RuntimeError(f"Diálogo inesperado após lateral_2: '{mt}' -> {txts}")
        bfields = {"803": drv._fmt_num(lateral_width)}
        if floor_base:
            bfields["806"] = str(floor_base)
        barra_applied = drv.fill_dialog(mh, bfields, confirm=True)
        safe_sleep(0.55)

    # Step 5: Feed base support coordinate on lower floor croqui
    pb_base = drv.get_prompt()
    drv.send_coord(pt_base[0], pt_base[1], wait_after=0.65)
    pa_base = drv.get_prompt()
    post_dlgs = drv.list_dialogs()
    prompts_trace.append({
        "step": "base",
        "coord": [float(pt_base[0]), float(pt_base[1])],
        "prompt_before": pb_base,
        "prompt_after": pa_base,
        "dialogs": [t for _, t, _ in post_dlgs],
    })
    if post_dlgs:
        ah, at, _ = post_dlgs[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        drv.cancel_all()
        raise RuntimeError(f"Diálogo inesperado após selecionar base da rampa: '{at}' -> {txts}")

    drv.cancel_all()

    # Step 6: Clean up temporary guide lines on floor_top
    guides_cleaned = None
    if cleanup_pts and cleanup_guides:
        _open_croqui_or_sublevel(drv, floor_top, sublevel=sublevel_top)
        guides_cleaned = drv.delete_at_points(cleanup_pts)

    return {
        **plan,
        "active_tab": active_tab,
        "guides_drawn": guides_drawn,
        "guides_cleaned": guides_cleaned,
        "rampa_applied": applied_fields,
        "barra_applied": barra_applied,
        "final_prompt": drv.get_prompt(),
        "trace": prompts_trace,
    }


# ==============================================================================
# 2. VIGA INCLINADA (`vigaincl` / `vigagincl` / `vigamincl`)
# ==============================================================================

def launch_inclined_beam(
    drv: EberickDriver,
    floor_top: str,
    floor_base: str,
    from_node: Optional[str] = None,
    from_xy: Optional[Tuple[float, float]] = None,
    to_node: Optional[str] = None,
    to_xy: Optional[Tuple[float, float]] = None,
    sublevel_top: Optional[str] = None,
    sublevel_base: Optional[str] = None,
    kind: str = "concreto",
    name: Optional[str] = None,
    ambiente: Optional[str] = None,
    # Concreto armado (`vigaincl`)
    secao_tipo: Optional[str] = None,
    bw: Optional[float] = None,
    h: Optional[float] = None,
    bf: Optional[float] = None,
    hf: Optional[float] = None,
    # Genérica / Metálica (`vigagincl` / `vigamincl`)
    material: Optional[str] = None,
    classe: Optional[str] = None,
    familia: Optional[str] = None,
    grupo_perfil: Optional[str] = None,
    secao_perfil: Optional[str] = None,
    rotacao: Optional[float] = None,
    # Comum
    elev_ini: Optional[float] = None,
    elev_fim: Optional[float] = None,
    carga_extra: Optional[float] = None,
    clear_extra: bool = False,
    clear_temp: bool = False,
    side_xy: Optional[Tuple[float, float]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lança uma viga inclinada (`vigaincl` concreto | `vigagincl` genérica | `vigamincl` metálica)
    conectando um nó/pilar existente em `floor_top` a um nó/pilar existente em `floor_base`.

    Fluxo nativo validado no Eberick:
      1. Abre croqui superior (`floor_top`), envia `vigaincl`/`vigagincl`/`vigamincl`, preenche o
         diálogo `'Viga'` (incluindo `Nível inferior` id=104) e confirma OK.
      2. Prompt 1: `'Viga inclinada-Nó no pavimento <floor_top>'` -> envia `from_xy`.
      3. Prompt 2: `'Viga inclinada-Nó no pavimento <floor_base>'` -> envia `to_xy`.
      4. Prompt 3: `'Viga inclinada-Informe o lado da seção'` -> envia `side_xy` (para fixar face)
         ou `<Enter>` (viga centralizada no eixo).
    """
    check_abort()
    drv.ensure_project_open()

    kind_norm = (kind or "concreto").strip().lower()
    if kind_norm not in INCLINED_BEAM_KINDS:
        raise ValueError(
            f"Tipo de viga inclinada inválido: '{kind}'. Use 'concreto', 'generica' ou 'metalica'."
        )
    native_cmd = INCLINED_BEAM_KINDS[kind_norm]

    # Resolve upper & lower node coordinates (supports element names like 'P1' -> 'P4' OR raw XY!)
    pt_from, from_meta = _resolve_node_coord(
        drv, floor_top, from_node, from_xy, sublevel=sublevel_top, role="pavimento superior"
    )
    pt_to, to_meta = _resolve_node_coord(
        drv, floor_base, to_node, to_xy, sublevel=sublevel_base, role="pavimento inferior"
    )

    ordered_fields: List[Tuple[str, str]] = [("104", str(floor_base))]
    if name is not None:
        ordered_fields.append(("801", str(name)))

    if native_cmd == "vigaincl":
        if ambiente is not None:
            ordered_fields.append(("828", str(ambiente)))
        if secao_tipo is not None:
            ordered_fields.append(("809", str(secao_tipo)))
        if bw is not None:
            ordered_fields.append(("810", drv._fmt_num(bw)))
        if h is not None:
            ordered_fields.append(("811", drv._fmt_num(h)))
        if bf is not None:
            ordered_fields.append(("565", drv._fmt_num(bf)))
        if hf is not None:
            ordered_fields.append(("566", drv._fmt_num(hf)))
        if elev_ini is not None:
            ordered_fields.append(("641", drv._fmt_num(elev_ini)))
        if elev_fim is not None:
            ordered_fields.append(("507", drv._fmt_num(elev_fim)))
    else:
        # vigagincl / vigamincl
        if material is not None:
            ordered_fields.append(("1017", str(material)))
        if classe is not None:
            ordered_fields.append(("1016", str(classe)))
        if familia is not None:
            ordered_fields.append(("1015", str(familia)))
        if grupo_perfil is not None:
            ordered_fields.append(("1014", str(grupo_perfil)))
        if secao_perfil is not None:
            ordered_fields.append(("1013", str(secao_perfil)))
        if rotacao is not None:
            ordered_fields.append(("1018", drv._fmt_num(rotacao)))
        if elev_ini is not None:
            ordered_fields.append(("1019", drv._fmt_num(elev_ini)))
        if elev_fim is not None:
            ordered_fields.append(("1020", drv._fmt_num(elev_fim)))

    if carga_extra is not None:
        ordered_fields.append(("564", drv._fmt_num(carga_extra)))

    plan = {
        "action": "launch_inclined_beam",
        "command": native_cmd,
        "kind": kind_norm,
        "applied": bool(apply),
        "floor_top": floor_top,
        "sublevel_top": sublevel_top,
        "floor_base": floor_base,
        "sublevel_base": sublevel_base,
        "from": from_meta,
        "to": to_meta,
        "side_xy": [float(side_xy[0]), float(side_xy[1])] if side_xy else None,
        "alignment": "face" if side_xy else "centralizado (Enter)",
        "fields": dict(ordered_fields),
        "clear_extra": bool(clear_extra),
        "clear_temp": bool(clear_temp),
    }

    if not apply:
        plan["note"] = "Dry-run: passe --apply (ou apply=True) para lançar a viga inclinada ao vivo no Eberick."
        return plan

    drv.cancel_all()
    active_tab = _open_croqui_or_sublevel(drv, floor_top, sublevel=sublevel_top)

    before = {h for h, _, _ in drv.list_dialogs()}
    drv.send_command(native_cmd, wait_after=0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    if not new_dlgs:
        raise RuntimeError(f"Diálogo 'Viga' ({native_cmd}) não abriu em '{floor_top}'. Prompt='{drv.get_prompt()}'")
    dh, _, _ = new_dlgs[0]

    if clear_extra:
        _click_clear_if_enabled(drv, dh, 651)
    if clear_temp:
        _click_clear_if_enabled(drv, dh, 1281)

    # Apply cascading dropdowns in order (Tipo/Material/Família/Grupo before Seção/bw/h)
    applied_fields: Dict[str, Any] = {}
    cascade_ids = {"809", "1017", "1015", "1014"}
    for cid, val in ordered_fields:
        if cid in cascade_ids:
            r = drv.fill_dialog(dh, {cid: val}, confirm=False)
            applied_fields[cid] = r
            safe_sleep(0.2)
    rest = {cid: val for cid, val in ordered_fields if cid not in cascade_ids}
    r_rest = drv.fill_dialog(dh, rest, confirm=True)
    applied_fields["main"] = r_rest
    safe_sleep(0.5)

    rem_dlgs = drv.list_dialogs()
    if rem_dlgs:
        ah, at, _ = rem_dlgs[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        for h, _, _ in drv.list_dialogs():
            drv.close_dialog(h)
        drv.cancel_all()
        raise RuntimeError(f"Erro ao confirmar diálogo '{native_cmd}': '{at}' -> {txts}")

    trace: List[Dict[str, Any]] = []

    # Step 1: Upper node
    pb1 = drv.get_prompt()
    drv.send_coord(pt_from[0], pt_from[1], wait_after=0.6)
    dis1 = _maybe_resolve_node_disambiguation(drv)
    pa1 = drv.get_prompt()
    dlgs1 = drv.list_dialogs()
    trace.append({
        "step": "node_top",
        "coord": [pt_from[0], pt_from[1]],
        "prompt_before": pb1,
        "prompt_after": pa1,
        "disambiguation": dis1,
        "dialogs": [t for _, t, _ in dlgs1],
    })
    if dlgs1:
        ah, at, _ = dlgs1[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        drv.cancel_all()
        raise RuntimeError(f"Erro no nó superior {pt_from}: '{at}' -> {txts}")
    if pa1 == pb1:
        drv.cancel_all()
        raise RuntimeError(
            f"Coordenada superior {pt_from} não capturou nenhum nó/pilar em '{floor_top}' (prompt='{pb1}'). "
            f"Vigas inclinadas exigem um pilar ou nó previamente existente."
        )

    # Step 2: Lower node
    pb2 = drv.get_prompt()
    drv.send_coord(pt_to[0], pt_to[1], wait_after=0.6)
    dis2 = _maybe_resolve_node_disambiguation(drv)
    pa2 = drv.get_prompt()
    dlgs2 = drv.list_dialogs()
    trace.append({
        "step": "node_base",
        "coord": [pt_to[0], pt_to[1]],
        "prompt_before": pb2,
        "prompt_after": pa2,
        "disambiguation": dis2,
        "dialogs": [t for _, t, _ in dlgs2],
    })
    if dlgs2:
        ah, at, _ = dlgs2[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        drv.cancel_all()
        raise RuntimeError(f"Erro no nó inferior {pt_to}: '{at}' -> {txts}")
    if pa2 == pb2:
        drv.cancel_all()
        raise RuntimeError(
            f"Coordenada inferior {pt_to} não capturou nenhum nó/pilar em '{floor_base}' (prompt='{pb2}')."
        )

    # Step 3: Side / Center ('Viga inclinada-Informe o lado da seção')
    if pa2 and pa2.strip().lower() != "comando":
        pb3 = pa2
        if side_xy is not None:
            drv.send_coord(side_xy[0], side_xy[1], wait_after=0.55)
            sent_side: Any = [float(side_xy[0]), float(side_xy[1])]
        else:
            drv.send_command("", wait_after=0.55)
            sent_side = "<ENTER>"
        pa3 = drv.get_prompt()
        dlgs3 = drv.list_dialogs()
        trace.append({
            "step": "section_side",
            "input": sent_side,
            "prompt_before": pb3,
            "prompt_after": pa3,
            "dialogs": [t for _, t, _ in dlgs3],
        })
        if dlgs3:
            ah, at, _ = dlgs3[0]
            txts = _read_unexpected_dialog_texts(drv, ah)
            drv.close_dialog(ah)
            drv.cancel_all()
            raise RuntimeError(f"Erro ao definir lado da seção da viga inclinada: '{at}' -> {txts}")

    drv.cancel_all()
    return {
        **plan,
        "active_tab": active_tab,
        "dialog_applied": applied_fields,
        "final_prompt": drv.get_prompt(),
        "trace": trace,
    }


# ==============================================================================
# 3. BARRA INCLINADA (`barraincl`)
# ==============================================================================

def launch_inclined_bar(
    drv: EberickDriver,
    floor_top: str,
    floor_base: str,
    from_node: Optional[str] = None,
    from_xy: Optional[Tuple[float, float]] = None,
    to_node: Optional[str] = None,
    to_xy: Optional[Tuple[float, float]] = None,
    sublevel_top: Optional[str] = None,
    sublevel_base: Optional[str] = None,
    width: float = 0.0,
    side_xy: Optional[Tuple[float, float]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lança uma barra inclinada (`barraincl`) entre um nó/pilar de `floor_top` e um nó/pilar
    de `floor_base`. Usada para modelar bordos livres (`width=0`) ou contornos inclinados
    de escadas, rampas e coberturas.

    Fluxo nativo validado no Eberick:
      1. Diálogo `'Barra'`: `Largura` (id=803) e `Nível inferior` (id=806) -> OK.
      2. Prompt 1: `'Barra inclinada-Nó no pavimento <floor_top>'` -> envia `from_xy`.
      3. Prompt 2: `'Barra inclinada-Nó no pavimento <floor_base>'` -> envia `to_xy`.
      4. Se `width != 0`, Prompt 3: `'Barra inclinada-Informe o lado do eixo'` -> envia `side_xy`
         ou `<Enter>` (centralizada). Se `width == 0`, encerra automaticamente após o 2º nó!
    """
    check_abort()
    drv.ensure_project_open()

    pt_from, from_meta = _resolve_node_coord(
        drv, floor_top, from_node, from_xy, sublevel=sublevel_top, role="pavimento superior"
    )
    pt_to, to_meta = _resolve_node_coord(
        drv, floor_base, to_node, to_xy, sublevel=sublevel_base, role="pavimento inferior"
    )

    fields = {
        "803": drv._fmt_num(width),
        "806": str(floor_base),
    }

    plan = {
        "action": "launch_inclined_bar",
        "command": "barraincl",
        "applied": bool(apply),
        "floor_top": floor_top,
        "sublevel_top": sublevel_top,
        "floor_base": floor_base,
        "sublevel_base": sublevel_base,
        "width_cm": float(width),
        "from": from_meta,
        "to": to_meta,
        "side_xy": [float(side_xy[0]), float(side_xy[1])] if side_xy else None,
        "fields": fields,
    }

    if not apply:
        plan["note"] = "Dry-run: passe --apply (ou apply=True) para lançar a barra inclinada ao vivo no Eberick."
        return plan

    drv.cancel_all()
    active_tab = _open_croqui_or_sublevel(drv, floor_top, sublevel=sublevel_top)

    before = {h for h, _, _ in drv.list_dialogs()}
    drv.send_command("barraincl", wait_after=0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    if not new_dlgs:
        raise RuntimeError(f"Diálogo 'Barra' (barraincl) não abriu em '{floor_top}'. Prompt='{drv.get_prompt()}'")
    dh, _, _ = new_dlgs[0]

    applied = drv.fill_dialog(dh, fields, confirm=True)
    safe_sleep(0.5)

    trace: List[Dict[str, Any]] = []

    # Step 1: Upper node
    pb1 = drv.get_prompt()
    drv.send_coord(pt_from[0], pt_from[1], wait_after=0.6)
    dis1 = _maybe_resolve_node_disambiguation(drv)
    pa1 = drv.get_prompt()
    dlgs1 = drv.list_dialogs()
    trace.append({
        "step": "node_top",
        "coord": [pt_from[0], pt_from[1]],
        "prompt_before": pb1,
        "prompt_after": pa1,
        "disambiguation": dis1,
        "dialogs": [t for _, t, _ in dlgs1],
    })
    if dlgs1:
        ah, at, _ = dlgs1[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        drv.cancel_all()
        raise RuntimeError(f"Erro no nó superior {pt_from}: '{at}' -> {txts}")
    if pa1 == pb1:
        drv.cancel_all()
        raise RuntimeError(
            f"Coordenada superior {pt_from} não capturou nenhum nó/pilar em '{floor_top}' (prompt='{pb1}')."
        )

    # Step 2: Lower node
    pb2 = drv.get_prompt()
    drv.send_coord(pt_to[0], pt_to[1], wait_after=0.6)
    dis2 = _maybe_resolve_node_disambiguation(drv)
    pa2 = drv.get_prompt()
    dlgs2 = drv.list_dialogs()
    trace.append({
        "step": "node_base",
        "coord": [pt_to[0], pt_to[1]],
        "prompt_before": pb2,
        "prompt_after": pa2,
        "disambiguation": dis2,
        "dialogs": [t for _, t, _ in dlgs2],
    })
    if dlgs2:
        ah, at, _ = dlgs2[0]
        txts = _read_unexpected_dialog_texts(drv, ah)
        drv.close_dialog(ah)
        drv.cancel_all()
        raise RuntimeError(f"Erro no nó inferior {pt_to}: '{at}' -> {txts}")
    if pa2 == pb2:
        drv.cancel_all()
        raise RuntimeError(
            f"Coordenada inferior {pt_to} não capturou nenhum nó/pilar em '{floor_base}' (prompt='{pb2}')."
        )

    # Step 3: Axis side (only prompted when width != 0!)
    if pa2 and pa2.strip().lower() != "comando":
        pb3 = pa2
        if side_xy is not None:
            drv.send_coord(side_xy[0], side_xy[1], wait_after=0.5)
            sent_side: Any = [float(side_xy[0]), float(side_xy[1])]
        else:
            drv.send_command("", wait_after=0.5)
            sent_side = "<ENTER>"
        pa3 = drv.get_prompt()
        trace.append({
            "step": "axis_side",
            "input": sent_side,
            "prompt_before": pb3,
            "prompt_after": pa3,
        })

    drv.cancel_all()
    return {
        **plan,
        "active_tab": active_tab,
        "dialog_applied": applied,
        "final_prompt": drv.get_prompt(),
        "trace": trace,
    }


# ==============================================================================
# 4. PILARES — VERTICALIDADE ('Automático' | 'Vertical' | 'Inclinado') & `alincl`
# ==============================================================================

VERTICALITY_ALIASES = {
    "automatico": "Automático",
    "automático": "Automático",
    "auto": "Automático",
    "0": "Automático",
    "inclinado": "Inclinado",
    "incl": "Inclinado",
    "1": "Inclinado",
    "vertical": "Vertical",
    "vert": "Vertical",
    "2": "Vertical",
}


def _find_cad_plot_rect(drv: EberickDriver) -> Tuple[int, int, int, int]:
    """Localiza o retângulo exato da área gráfica `TCadPlot` no croqui ativo."""
    found: List[Tuple[int, int, int, int]] = []

    def _cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "TCadPlot":
            r = win32gui.GetWindowRect(h)
            if (r[2] - r[0]) > 200 and (r[3] - r[1]) > 200:
                found.append(r)

    win32gui.EnumChildWindows(drv.main_hwnd, _cb, None)
    if not found:
        raise RuntimeError("Área gráfica 'TCadPlot' do croqui não encontrada.")
    return found[0]


def _open_pillar_dialog_by_zoom(
    drv: EberickDriver,
    floor_name: str,
    px: float,
    py: float,
    sublevel: Optional[str] = None,
) -> int:
    """
    Centraliza `(px, py)` no centro geométrico exato de `TCadPlot` usando `zoom` com a
    mesma proporção `W/H` do viewport e dá duplo-clique para abrir o diálogo `'Pilar'`.
    Resolve automaticamente `'Seleção (1 de N)'` se vigas/elementos se sobrepuserem.
    """
    from pywinauto import mouse

    _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()
    rect = _find_cad_plot_rect(drv)
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    cx = (rect[0] + rect[2]) // 2
    cy = (rect[1] + rect[3]) // 2

    half_y = 35.0
    half_x = half_y * (w / float(h))
    drv.send_command("zoom", wait_after=0.3)
    drv.send_coord(round(px - half_x, 2), round(py - half_y, 2), wait_after=0.25)
    drv.send_coord(round(px + half_x, 2), round(py + half_y, 2), wait_after=0.35)
    drv.cancel_all()

    before = {h_d for h_d, _, _ in drv.list_dialogs()}
    mouse.double_click(coords=(cx, cy))
    safe_sleep(0.55)
    nd = [(h_d, t, c) for h_d, t, c in drv.list_dialogs() if h_d not in before]
    if nd and "sele" in (nd[0][1] or "").lower():
        drv.resolve_selection_disambiguation("Pilar")
        safe_sleep(0.45)
        nd = [(h_d, t, c) for h_d, t, c in drv.list_dialogs() if h_d not in before]
    if nd and "pilar" in (nd[0][1] or "").lower():
        return nd[0][0]
    for h_d, _, _ in nd:
        drv.close_dialog(h_d)
    raise RuntimeError(
        f"Não foi possível abrir o diálogo 'Pilar' em ({px}, {py}) no pavimento '{floor_name}'. "
        f"Verifique se o nível 'CR-Pilares' está visível e ativo."
    )


def set_pillar_verticality(
    drv: EberickDriver,
    floor_name: str,
    names: List[str],
    verticality: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lê ou altera a propriedade **`Verticalidade`** (`id=1009`: `'Automático'`, `'Vertical'`
    ou `'Inclinado'`) de um ou mais pilares existentes em `floor_name`.

    Quando usar:
      - **`Vertical`** (CRQ tag `527=2`): quando o pilar tem redução/mudança de seção em planta
        (ex.: `80x20` no pavimento abaixo → `50x20` acima, com centro geométrico deslocado),
        devendo permanecer vertical em vez de ser modelado como barra inclinada.
      - **`Inclinado`** (CRQ tag `527=1`): quando o pilar realmente inclina entre pavimentos.
      - **`Automático`** (CRQ tag `527=0`): padrão do Eberick (decide automaticamente pela
        sobreposição das seções em planta).

    Se `verticality=None`, faz apenas leitura (`read-only`). Para alterar, exige `apply=True`.
    """
    check_abort()
    drv.ensure_project_open()

    if not names:
        raise ValueError("Informe ao menos um nome de pilar (ex.: ['P1']).")

    target_vert = None
    if verticality is not None:
        key = str(verticality).strip().lower()
        if key not in VERTICALITY_ALIASES:
            raise ValueError(
                f"Verticalidade inválida '{verticality}'. Use 'Automático', 'Vertical' ou 'Inclinado'."
            )
        target_vert = VERTICALITY_ALIASES[key]

    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names)
    pilares = [e for e in (loc.get("elementos") or []) if e.get("tipo") in ("pilar", "pilar_fundacao")]
    found_map = {p["nome"].upper(): p for p in pilares}
    missing = [n for n in names if n.strip().upper() not in found_map]
    if missing:
        raise ValueError(f"Pilar(es) não encontrado(s) em '{floor_name}': {missing}")

    targets = [found_map[n.strip().upper()] for n in names]

    # Dry-run or read-only using CRQ tag 527 + live check!
    if target_vert is None or not apply:
        # Read tag 527 from exported CRQ for fast zero-UI read!
        items_info = []
        for t in targets:
            items_info.append({
                "nome": t["nome"],
                "tipo": t["tipo"],
                "pick_xy": t["pick_xy"],
                "secao_cm": t.get("secao_cm"),
                "target_verticality": target_vert,
            })
        # Also inspect live dialog if read-only mode requested (`verticality is None`)
        if target_vert is None:
            for item in items_info:
                if item["tipo"] == "pilar_fundacao":
                    item["current_verticality"] = "N/A (Pilar de fundação)"
                    continue
                dh = _open_pillar_dialog_by_zoom(drv, floor_name, item["pick_xy"][0], item["pick_xy"][1], sublevel=sublevel)
                try:
                    cb = drv._find_visible_ctrl(dh, 1009)
                    if cb:
                        import win32con
                        sel = win32gui.SendMessage(cb, win32con.CB_GETCURSEL, 0, 0)
                        from eberick_agent.core.driver import get_combo_items
                        c_items = get_combo_items(cb)
                        item["current_verticality"] = c_items[sel] if 0 <= sel < len(c_items) else None
                finally:
                    drv.close_dialog(dh)
                    safe_sleep(0.15)
        return {
            "action": "pillar_verticality",
            "applied": False,
            "floor": floor_name,
            "sublevel": sublevel,
            "target_verticality": target_vert,
            "pillars": items_info,
            "note": (
                "Leitura concluída." if target_vert is None
                else "Dry-run: passe --apply (ou apply=True) para alterar a Verticalidade ao vivo."
            ),
        }

    # Live apply!
    results = []
    for t in targets:
        if t["tipo"] == "pilar_fundacao":
            raise ValueError(
                f"'{t['nome']}' é um Pilar de fundação em '{floor_name}'; o campo 'Verticalidade' "
                f"aplica-se a pilares superiores (ElPilar) que nascem/passam sobre o pavimento inferior."
            )
        px, py = t["pick_xy"]
        dh = _open_pillar_dialog_by_zoom(drv, floor_name, px, py, sublevel=sublevel)
        try:
            cb = drv._find_visible_ctrl(dh, 1009)
            if not cb:
                raise RuntimeError(f"ComboBox 'Verticalidade' (id=1009) não encontrado no diálogo de '{t['nome']}'.")
            import win32con
            from eberick_agent.core.driver import get_combo_items
            c_items = get_combo_items(cb)
            sel_before = win32gui.SendMessage(cb, win32con.CB_GETCURSEL, 0, 0)
            prev_val = c_items[sel_before] if 0 <= sel_before < len(c_items) else None

            drv.select_combo_item(dh, 1009, target_vert)
            drv.click_button(dh, 1)  # OK
            safe_sleep(0.4)
            results.append({
                "nome": t["nome"],
                "pick_xy": [px, py],
                "previous_verticality": prev_val,
                "new_verticality": target_vert,
            })
        except Exception:
            drv.close_dialog(dh)
            raise

    drv.cancel_all()
    return {
        "action": "pillar_verticality",
        "applied": True,
        "floor": floor_name,
        "sublevel": sublevel,
        "target_verticality": target_vert,
        "pillars": results,
    }


def align_inclined_pillar(
    drv: EberickDriver,
    floor_name: str,
    pillar_name: str,
    target_floor: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Executa o comando nativo **`alincl`** (`Alinhar pilar inclinado`), selecionando o pilar
    (que deve estar com `Verticalidade='Inclinado'`) e escolhendo o pavimento `Destino` para
    alinhar automaticamente as seções nos pavimentos intermediários da prumada.
    Dry-run por padrão (`apply=False`).
    """
    check_abort()
    drv.ensure_project_open()

    pt, meta = _resolve_node_coord(drv, floor_name, pillar_name, None, sublevel=sublevel, role="pilar inclinado")
    plan = {
        "action": "align_inclined_pillar",
        "command": "alincl",
        "applied": bool(apply),
        "floor": floor_name,
        "sublevel": sublevel,
        "pillar": meta,
        "target_floor": target_floor,
    }
    if not apply:
        plan["note"] = (
            "Dry-run: passe --apply (ou apply=True) para executar 'alincl' (o pilar precisa estar "
            "com Verticalidade='Inclinado' e haver pavimentos intermediários abaixo)."
        )
        return plan

    drv.cancel_all()
    active_tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)

    before = {h for h, _, _ in drv.list_dialogs()}
    drv.send_command("alincl", wait_after=0.45)
    pb = drv.get_prompt()
    drv.send_coord(pt[0], pt[1], wait_after=0.55)
    dis = _maybe_resolve_node_disambiguation(drv)
    pa = drv.get_prompt()
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]

    dlg_info = None
    if new_dlgs:
        dh, dt, _ = new_dlgs[0]
        sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
        dlg_info = {"title": dt, "controls": [(c["id"], c["class"], c.get("label"), c.get("items")) for c in sc.get("controls", [])]}
        if target_floor:
            # Select target floor in first ComboBox/ListBox
            cb = next((c for c in sc.get("controls", []) if c["class"] == "ComboBox"), None)
            if cb:
                drv.select_combo_item(dh, cb["id"], target_floor)
        drv.click_button(dh, 1)
        safe_sleep(0.45)
    drv.cancel_all()

    return {
        **plan,
        "active_tab": active_tab,
        "prompt_before": pb,
        "prompt_after": pa,
        "disambiguation": dis,
        "dialog": dlg_info,
        "final_prompt": drv.get_prompt(),
    }


