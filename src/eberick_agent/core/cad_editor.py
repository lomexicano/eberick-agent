# -*- coding: utf-8 -*-
"""
eberick_agent.core.cad_editor - Controle interativo da barra de comandos CAD do AltoQi Eberick,
localização geométrica exata de elementos no croqui e operações básicas de edição estrutural!

Recursos principais:
  1. Barra de comandos interativa com leitura do prompt ao lado do campo `Comando`:
       - `read_cad_prompt(drv, floor_name=None)`: lê o texto atual do prompt (ex.: 'Comando',
         'Linha-Primeiro ponto', 'Linha-Segundo ponto') + aba ativa + diálogos abertos.
       - `send_cad_input(drv, text, ...)`: envia QUALQUER comando, coordenada ('100,200') ou
         resposta sem cancelar o comando ativo, devolvendo `prompt_before`, `prompt_after`,
         `matched_expect` e diálogos eventualmente abertos.
       - `run_cad_interactive(drv, command, steps, ...)`: executa uma sequência passo a passo
         registrando a transição exata do prompt em cada etapa.
  2. Localizador de elementos no croqui (`locate_elements_in_croqui`):
       - Retorna coordenadas seguras (`pick_xy`) para seleção via linha de comando CAD:
         * Pilares / Pilares de fundação -> centro exato `(x, y)`
         * Vigas (por trecho) -> ponto médio do eixo real (já com excentricidades 644..647),
           longe de cruzamentos com pilares/vigas!
         * Lajes -> centroide interno `(cx, cy)` calculado pelos bordos do contorno
         * Barras -> ponto médio `(mx, my)`
  3. Comandos de edição CAD estrutural (todos em dry-run por padrão; exigem `apply=True`!):
       - `delete_elements`        (`apagar`)   — deleta elementos por nome, regex, tipo ou coordenada
       - `beams_to_bars`          (`convvb`)   — transforma viga(s) em barra(s)
       - `pillars_to_nodes`       (`convpn`)   — transforma pilar(es) em nó(s)
       - `pillars_to_foundations` (`convpf` / `convpff` / `convfp`) — converte pilar <-> fundação / pilar de fundação
       - `remove_pillar_stack`    (`elimprum`) — remove prumada inteira de pilar(es)
       - `add_beam_span`          (`aditrecho`)— adiciona trecho a uma viga até outro nó/pilar ou coordenada
       - `divide_beam`            (`div`)      — divide viga em um ponto `(x, y)`
       - `set_structural_fixity`  (`rotviga`/`engviga`/`rotpilar`/`engpilar`/`liblaje`/`englaje`)
"""
import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eberick_agent.core.crq_parser import parse_crq_elements
from eberick_agent.core.driver import EberickDriver, check_abort, safe_sleep
from eberick_agent.core.element_query import _name_matches, _normalize_types


def _fmt_xy(x: float, y: float) -> str:
    return f"{float(x):.2f},{float(y):.2f}"


def _open_croqui_or_sublevel(drv: EberickDriver, floor_name: Optional[str], sublevel: Optional[str] = None) -> Optional[str]:
    """Abre/ativa o croqui principal de `floor_name` (ou o subnível intermediário se informado)."""
    if not floor_name:
        return None
    drv.close_floating_owl_windows()
    if not sublevel:
        return drv.open_pavimento_croqui(floor_name)

    # Open intermediate sub-level (e.g. 'Croqui (altura 158.8)')
    from pywinauto import mouse
    from pywinauto.keyboard import send_keys

    check_abort()
    drv.ensure_project_open()
    drv._bring_to_front_maximized()

    sub_low = sublevel.strip().lower()
    fl_low = floor_name.strip().lower()
    for title, tab in drv.list_croqui_tabs():
        tl = title.strip().lower()
        if fl_low in tl and sub_low in tl:
            r = tab.rectangle()
            if r.left > 5 and r.top > 5:
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            else:
                tab.select()
            safe_sleep(0.4)
            drv._refresh_status_bar()
            return title

    tv_w32 = drv.app_w32.window(handle=drv.tree_hwnd).wrapper_object()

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
        raise ValueError(f"Pavimento '{floor_name}' não encontrado na árvore Edificação.")
    fl_node.expand()
    safe_sleep(0.2)

    sub_node = None
    for ch in fl_node.children():
        if sub_low in (ch.text() or "").strip().lower():
            sub_node = ch
            break
    if sub_node is None:
        raise ValueError(f"Subnível '{sublevel}' não encontrado sob '{floor_name}'.")
    sub_node.ensure_visible()
    sub_node.select()
    safe_sleep(0.15)
    send_keys("{ENTER}", pause=0.05)
    safe_sleep(0.85)
    drv._refresh_status_bar()
    return f"Croqui-{floor_name} ({sublevel})"


# ==============================================================================
# 1. BARRA DE COMANDOS CAD INTERATIVA + LEITURA DO PROMPT
# ==============================================================================

def read_cad_prompt(drv: EberickDriver, floor_name: Optional[str] = None, sublevel: Optional[str] = None) -> Dict[str, Any]:
    """Lê o texto atual exibido ao lado da caixa `Comando` no rodapé do Eberick."""
    check_abort()
    drv.ensure_project_open()
    active_tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel) if floor_name else None
    drv._refresh_status_bar()
    dlgs = [{"hwnd": h, "title": t, "class": c} for h, t, c in drv.list_dialogs()]
    return {
        "project": drv.get_project_name(),
        "active_tab": active_tab,
        "prompt": drv.get_prompt(),
        "open_dialogs": dlgs,
    }


def send_cad_input(
    drv: EberickDriver,
    text: str = "",
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    cancel_before: bool = False,
    expect_prompt: Optional[str] = None,
    end_esc: bool = False,
    wait_after: float = 0.35,
    inspect_dialog: bool = True,
) -> Dict[str, Any]:
    """
    Envia QUALQUER comando, coordenada ('100,200') ou Enter vazio ('') para a barra de comandos
    CAD do Eberick SEM cancelar o comando em andamento (a menos que `cancel_before=True`), e
    devolve o texto exato do prompt ANTES e DEPOIS para validação passo a passo!
    """
    check_abort()
    drv.ensure_project_open()
    active_tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel) if floor_name else None
    if cancel_before:
        drv.cancel_all()

    drv._refresh_status_bar()
    prompt_before = drv.get_prompt()
    before_dlgs = {h for h, _, _ in drv.list_dialogs()}

    drv.send_command(text, wait_after=wait_after)

    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_dlgs]
    opened_dialog = None
    if new_dlgs and inspect_dialog:
        dh, dt, dc = new_dlgs[0]
        try:
            sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
            sc.pop("_subdialog_btn_hwnds", None)
            opened_dialog = {"hwnd": dh, "title": dt, "class": dc, "controls_count": len(sc["controls"]), "controls": sc["controls"]}
        except Exception:
            opened_dialog = {"hwnd": dh, "title": dt, "class": dc}
    elif new_dlgs:
        dh, dt, dc = new_dlgs[0]
        opened_dialog = {"hwnd": dh, "title": dt, "class": dc}

    prompt_after = drv.get_prompt()
    matched = None
    if expect_prompt is not None:
        matched = expect_prompt.strip().lower() in (prompt_after or "").strip().lower()

    if end_esc:
        drv.cancel_all()

    return {
        "active_tab": active_tab,
        "sent": text,
        "prompt_before": prompt_before,
        "prompt_after": prompt_after,
        "prompt_changed": (prompt_before != prompt_after),
        "expect_prompt": expect_prompt,
        "matched_expect": matched,
        "opened_dialog": opened_dialog,
        "ended_with_esc": end_esc,
    }


def run_cad_interactive(
    drv: EberickDriver,
    command: str,
    steps: Optional[List[str]] = None,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    cancel_before: bool = True,
    confirm_enter: bool = False,
    end_esc: bool = False,
    wait_after: float = 0.35,
) -> Dict[str, Any]:
    """
    Executa um comando CAD seguido de uma lista de respostas/coordenadas (`steps`),
    retornando o log completo das transições do prompt a cada passo!
    """
    check_abort()
    drv.ensure_project_open()
    active_tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel) if floor_name else None
    if cancel_before:
        drv.cancel_all()

    transcript = []
    first = send_cad_input(drv, command, cancel_before=False, wait_after=wait_after)
    transcript.append({"step": 0, "sent": command, "prompt_before": first["prompt_before"], "prompt_after": first["prompt_after"], "opened_dialog": first["opened_dialog"]})

    for idx, val in enumerate(steps or [], 1):
        r = send_cad_input(drv, val, cancel_before=False, wait_after=wait_after)
        transcript.append({"step": idx, "sent": val, "prompt_before": r["prompt_before"], "prompt_after": r["prompt_after"], "opened_dialog": r["opened_dialog"]})

    if confirm_enter:
        r = send_cad_input(drv, "", cancel_before=False, wait_after=wait_after)
        transcript.append({"step": len(transcript), "sent": "<ENTER>", "prompt_before": r["prompt_before"], "prompt_after": r["prompt_after"], "opened_dialog": r["opened_dialog"]})

    if end_esc:
        drv.cancel_all()

    return {
        "active_tab": active_tab,
        "command": command,
        "final_prompt": drv.get_prompt(),
        "steps": transcript,
    }


# ==============================================================================
# 2. LOCALIZADOR GEOMÉTRICO DE ELEMENTOS NO CROQUI (PICK COORDS EXATAS!)
# ==============================================================================

def locate_elements_in_croqui(
    drv: Optional[EberickDriver] = None,
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    names: Optional[List[str]] = None,
    regex: Optional[str] = None,
    elem_types: Optional[List[str]] = None,
    crq_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Localiza elementos no croqui de `floor_name` (ou subnível, ou `.crq` offline) e retorna
    coordenadas seguras (`pick_xy`) prontas para enviar à linha de comando CAD do Eberick:
      - Pilares / Pilares de fundação: centro exato `[x, y]`
      - Vigas: ponto médio de cada trecho no eixo real (com excentricidades 644..647)
      - Lajes: centroide interior `[cx, cy]`
      - Barras: ponto médio `[mx, my]`
    """
    want_types = _normalize_types(elem_types)
    pat = re.compile(regex, re.I) if regex else None
    exact_names = {n.strip().upper() for n in names} if names else None

    tmp_crq = None
    try:
        if crq_path:
            use_crq = os.path.abspath(crq_path)
            fl_lbl = floor_name or os.path.splitext(os.path.basename(use_crq))[0]
        else:
            if drv is None or not floor_name:
                raise ValueError("Informe `drv` + `floor_name` (ou `crq_path` para modo offline).")
            fd, tmp_crq = tempfile.mkstemp(prefix="eberick_loc_", suffix=".crq")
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

    located = []
    for el in parsed["elements"]:
        if want_types is not None and el["tipo"] not in want_types:
            continue
        if exact_names is not None:
            if el["nome"].strip().upper() not in exact_names:
                continue
        elif pat is not None:
            if not _name_matches(el["nome"], None, pat):
                continue

        t = el["tipo"]
        g = el["geometria"]
        rec: Dict[str, Any] = {
            "pavimento": el["pavimento"],
            "subnivel": el["subnivel"],
            "nome": el["nome"],
            "tipo": t,
            "pick_xy": None,
            "pick_points": [],
        }

        if t in ("pilar", "pilar_fundacao"):
            pt = [g["x_cm"], g["y_cm"]]
            rec["pick_xy"] = pt
            rec["pick_points"] = [pt]
            rec["secao_cm"] = f"{g.get('b_cm')}x{g.get('h_cm')}"
            rec["angulo_graus"] = g.get("angulo_graus")
        elif t == "viga":
            pts = []
            spans_info = []
            for tr in g.get("trechos") or []:
                x1, y1 = tr["inicio_cm"]
                x2, y2 = tr["fim_cm"]
                mid = [round((x1 + x2) / 2.0, 2), round((y1 + y2) / 2.0, 2)]
                pts.append(mid)
                spans_info.append({
                    "trecho_id": tr["trecho_id"],
                    "de": tr["de"],
                    "para": tr["para"],
                    "inicio_cm": [x1, y1],
                    "fim_cm": [x2, y2],
                    "pick_xy": mid,
                    "comprimento_cm": tr["comprimento_cm"],
                })
            rec["pick_xy"] = pts[0] if pts else None
            rec["pick_points"] = pts
            rec["trechos"] = spans_info
            rec["secao_cm"] = f"{g.get('bw_cm')}x{g.get('h_cm')}"
        elif t == "laje":
            c = g.get("centroide_cm")
            rec["pick_xy"] = c
            rec["pick_points"] = [c] if c else []
            rec["bbox_cm"] = g.get("bbox_cm")
            rec["espessura_cm"] = g.get("espessura_cm")
        elif t == "barra":
            x1, y1 = g["inicio_cm"]
            x2, y2 = g["fim_cm"]
            mid = [round((x1 + x2) / 2.0, 2), round((y1 + y2) / 2.0, 2)]
            rec["pick_xy"] = mid
            rec["pick_points"] = [mid]
            rec["inicio_cm"] = [x1, y1]
            rec["fim_cm"] = [x2, y2]

        located.append(rec)

    return {
        "pavimento": fl_lbl,
        "subnivel": sublevel,
        "count": len(located),
        "elementos": located,
    }


# ==============================================================================
# 3. OPERAÇÕES DE EDIÇÃO ESTRUTURAL CAD (DRY-RUN POR PADRÃO!)
# ==============================================================================

def _execute_selection_cad_command(
    drv: EberickDriver,
    floor_name: str,
    native_cmd: str,
    action_label: str,
    pick_targets: List[Dict[str, Any]],
    sublevel: Optional[str] = None,
    confirm_enter: bool = True,
    accept_popups: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Motor genérico seguro para comandos CAD do tipo '<cmd>-Selecione' -> coords -> Enter:
      - `apagar` (deletar)
      - `convvb` (viga -> barra)
      - `convpn` (pilar -> nó)
      - `convpf` (pilar -> pilar de fundação)
      - `convpff` (pilar -> fundação)
      - `convfp` (fundação -> pilar)
      - `elimprum` (remover prumada)
      - `rotviga` / `engviga` / `rotpilar` / `engpilar` / `liblaje` / `englaje`
    """
    if not pick_targets:
        raise ValueError(f"Nenhum elemento/coordenada localizado para executar '{action_label}' em '{floor_name}'.")

    coords_to_send = [t["pick_xy"] for t in pick_targets if t.get("pick_xy")]
    if not coords_to_send:
        raise ValueError(f"Os elementos localizados para '{action_label}' não possuem coordenadas válidas.")

    if not apply:
        return {
            "action": action_label,
            "native_command": native_cmd,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "alvos": pick_targets,
            "note": f"Dry-run: {len(coords_to_send)} ponto(s) mapeado(s) para '{native_cmd}'. Passe --apply para executar no Eberick.",
        }

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()
    transcript = []

    r0 = send_cad_input(drv, native_cmd, cancel_before=False, wait_after=0.4)
    transcript.append({"step": 0, "sent": native_cmd, "prompt_before": r0["prompt_before"], "prompt_after": r0["prompt_after"]})

    for idx, pt in enumerate(coords_to_send, 1):
        coord_s = _fmt_xy(pt[0], pt[1])
        ri = send_cad_input(drv, coord_s, cancel_before=False, wait_after=0.32)
        transcript.append({"step": idx, "sent": coord_s, "prompt_before": ri["prompt_before"], "prompt_after": ri["prompt_after"]})

    if confirm_enter:
        re_end = send_cad_input(drv, "", cancel_before=False, wait_after=0.45)
        transcript.append({"step": len(transcript), "sent": "<ENTER>", "prompt_before": re_end["prompt_before"], "prompt_after": re_end["prompt_after"]})

    popups = drv._confirm_followup_popups(0, accept_yes=accept_popups) if accept_popups else []
    drv.cancel_all()

    return {
        "action": action_label,
        "native_command": native_cmd,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "subnivel": sublevel,
        "active_tab": tab,
        "alvos": pick_targets,
        "confirmations": popups,
        "transcript": transcript,
        "final_prompt": drv.get_prompt(),
    }


def delete_elements(
    drv: EberickDriver,
    floor_name: str,
    names: Optional[List[str]] = None,
    regex: Optional[str] = None,
    elem_types: Optional[List[str]] = None,
    coords: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Deleta elementos no croqui usando o comando nativo `apagar` (por nome, regex, tipo ou coordenada)."""
    targets: List[Dict[str, Any]] = []
    if coords:
        for x, y in coords:
            targets.append({"nome": f"({x},{y})", "tipo": "coordenada", "pick_xy": [float(x), float(y)]})
    if names or regex or elem_types:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names, regex=regex, elem_types=elem_types)
        for el in loc["elementos"]:
            # For beams, send every span midpoint (or first span if beam is selected as a unit; in Eberick 'apagar' selects per element/trecho)
            if el["tipo"] == "viga" and el.get("pick_points"):
                for sp_idx, pt in enumerate(el["pick_points"], 1):
                    targets.append({"nome": f"{el['nome']} (trecho {sp_idx})", "tipo": "viga", "pick_xy": pt})
            elif el.get("pick_xy"):
                targets.append({"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]})
    return _execute_selection_cad_command(
        drv, floor_name, "apagar", "delete_elements", targets, sublevel=sublevel, confirm_enter=True, apply=apply
    )


def beams_to_bars(
    drv: EberickDriver,
    floor_name: str,
    beam_names: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Transforma uma ou mais vigas em barras de contorno (`convvb` — 'Converter vigas em barras')."""
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=beam_names, elem_types=["viga"])
    targets = []
    for el in loc["elementos"]:
        for sp_idx, pt in enumerate(el.get("pick_points") or [], 1):
            targets.append({"nome": f"{el['nome']} (trecho {sp_idx})", "tipo": "viga", "pick_xy": pt})
    return _execute_selection_cad_command(
        drv, floor_name, "convvb", "beams_to_bars", targets, sublevel=sublevel, confirm_enter=True, apply=apply
    )


def pillars_to_nodes(
    drv: EberickDriver,
    floor_name: str,
    pillar_names: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Transforma um ou mais pilares em nós (`convpn` — 'Converter em nós')."""
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=pillar_names, elem_types=["pilar", "pilar_fundacao"])
    targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
    return _execute_selection_cad_command(
        drv, floor_name, "convpn", "pillars_to_nodes", targets, sublevel=sublevel, confirm_enter=True, apply=apply
    )


def pillars_to_foundations(
    drv: EberickDriver,
    floor_name: str,
    pillar_names: List[str],
    mode: str = "pilar_fundacao",
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Converte pilares <-> fundações no croqui:
      - `mode='pilar_fundacao'` -> `convpf`  ('Converter em pilares de fundação')
      - `mode='fundacao'`       -> `convpff` ('Converter em fundações')
      - `mode='pilar'`          -> `convfp`  ('Converter em pilares')
    """
    cmd_map = {
        "pilar_fundacao": ("convpf", "pillars_to_foundation_pillars"),
        "fundacao": ("convpff", "pillars_to_foundations"),
        "pilar": ("convfp", "foundations_to_pillars"),
    }
    k = mode.strip().lower().replace("ç", "c").replace("ã", "a")
    if k not in cmd_map:
        raise ValueError(f"mode inválido: '{mode}'. Use 'pilar_fundacao' | 'fundacao' | 'pilar'.")
    native_cmd, label = cmd_map[k]
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, names=pillar_names, elem_types=["pilar", "pilar_fundacao"])
    targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
    return _execute_selection_cad_command(
        drv, floor_name, native_cmd, label, targets, confirm_enter=True, apply=apply
    )


def remove_pillar_stack(
    drv: EberickDriver,
    floor_name: str,
    pillar_names: List[str],
    apply: bool = False,
) -> Dict[str, Any]:
    """Remove a prumada inteira de um ou mais pilares em todos os pavimentos (`elimprum`)."""
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, names=pillar_names, elem_types=["pilar", "pilar_fundacao"])
    targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
    return _execute_selection_cad_command(
        drv, floor_name, "elimprum", "remove_pillar_stack", targets, confirm_enter=True, apply=apply
    )


def add_beam_span(
    drv: EberickDriver,
    floor_name: str,
    beam_name: str,
    to_xy: Optional[Tuple[float, float]] = None,
    to_node_name: Optional[str] = None,
    via_points: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Adiciona um novo trecho a uma viga existente usando o comando nativo `aditrecho`
    ('Adicionar trechos-Selecione a viga').
    Informe `to_xy=(x, y)` OU `to_node_name='P5'` (localizado automaticamente no croqui!).
    """
    loc_v = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[beam_name], elem_types=["viga"])
    if not loc_v["elementos"] or not loc_v["elementos"][0].get("pick_xy"):
        raise ValueError(f"Viga '{beam_name}' não localizada em '{floor_name}'.")
    v_pick = loc_v["elementos"][0]["pick_xy"]

    pts: List[List[float]] = []
    for vp in via_points or []:
        pts.append([float(vp[0]), float(vp[1])])

    if to_node_name:
        loc_n = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[to_node_name], elem_types=["pilar", "pilar_fundacao"])
        if not loc_n["elementos"] or not loc_n["elementos"][0].get("pick_xy"):
            raise ValueError(f"Nó/Pilar destino '{to_node_name}' não localizado em '{floor_name}'.")
        pts.append(loc_n["elementos"][0]["pick_xy"])
    elif to_xy is not None:
        pts.append([float(to_xy[0]), float(to_xy[1])])

    if not pts:
        raise ValueError("Informe `to_xy` ou `to_node_name` como ponto final do novo trecho de viga.")

    if not apply:
        return {
            "action": "add_beam_span",
            "native_command": "aditrecho",
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "viga": beam_name,
            "viga_pick_xy": v_pick,
            "pontos_destino": pts,
            "note": "Dry-run: viga e ponto(s) destino localizados. Passe --apply para executar 'aditrecho'.",
        }

    steps = [_fmt_xy(v_pick[0], v_pick[1])] + [_fmt_xy(p[0], p[1]) for p in pts]
    res = run_cad_interactive(
        drv,
        "aditrecho",
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=True,
        end_esc=True,
    )
    popups = drv._confirm_followup_popups(0, accept_yes=True)
    return {
        "action": "add_beam_span",
        "native_command": "aditrecho",
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "viga": beam_name,
        "viga_pick_xy": v_pick,
        "pontos_destino": pts,
        "confirmations": popups,
        **res,
    }


def divide_beam(
    drv: EberickDriver,
    floor_name: str,
    beam_name: str,
    point_xy: Optional[Tuple[float, float]] = None,
    node_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Divide uma viga existente em um de seus nós (`div`).
    Informe `node_name='P5'` (ou `point_xy=(x, y)` de um nó existente na viga).
    Obs.: Para dividir no meio de um trecho sem nó, crie o nó antes com `manage_nodes(action='criar')`.
    """
    loc_v = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[beam_name], elem_types=["viga"])
    if not loc_v["elementos"] or not loc_v["elementos"][0].get("pick_xy"):
        raise ValueError(f"Viga '{beam_name}' não localizada em '{floor_name}'.")
    v_pick = loc_v["elementos"][0]["pick_xy"]

    if node_name:
        loc_n = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[node_name], elem_types=["pilar", "pilar_fundacao"])
        if not loc_n["elementos"] or not loc_n["elementos"][0].get("pick_xy"):
            raise ValueError(f"Nó/Pilar '{node_name}' não localizado em '{floor_name}'.")
        pt = loc_n["elementos"][0]["pick_xy"]
    elif point_xy is not None:
        pt = [float(point_xy[0]), float(point_xy[1])]
    else:
        raise ValueError("Informe `node_name` ou `point_xy` para dividir a viga.")

    if not apply:
        return {
            "action": "divide_beam",
            "native_command": "div",
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "viga": beam_name,
            "viga_pick_xy": v_pick,
            "ponto_divisao": pt,
        }

    res = run_cad_interactive(
        drv,
        "div",
        steps=[_fmt_xy(v_pick[0], v_pick[1]), _fmt_xy(pt[0], pt[1])],
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=False,
        end_esc=True,
    )
    return {"action": "divide_beam", "applied": True, "viga": beam_name, "ponto_divisao": pt, **res}


def _resolve_beam_node_xy(
    drv: EberickDriver,
    floor_name: str,
    beam_el: Dict[str, Any],
    node_name: Optional[str] = None,
    node_xy: Optional[Tuple[float, float]] = None,
    end: Optional[str] = None,
    sublevel: Optional[str] = None,
) -> Tuple[List[float], List[float]]:
    """Retorna `(beam_span_pick_xy, node_xy)` para `rotviga` / `semirrigido` / `engviga`."""
    trechos = beam_el.get("trechos") or []
    if not trechos:
        raise ValueError(f"Viga '{beam_el['nome']}' sem trechos válidos.")

    if node_xy is not None:
        nxy = [float(node_xy[0]), float(node_xy[1])]
        # Choose span closest to node_xy
        best_tr = min(
            trechos,
            key=lambda tr: min(
                (tr["inicio_cm"][0] - nxy[0]) ** 2 + (tr["inicio_cm"][1] - nxy[1]) ** 2,
                (tr["fim_cm"][0] - nxy[0]) ** 2 + (tr["fim_cm"][1] - nxy[1]) ** 2,
            ),
        )
        return best_tr["pick_xy"], nxy

    if node_name:
        nn = node_name.strip().upper()
        for tr in trechos:
            if (tr.get("de") or "").strip().upper() == nn:
                return tr["pick_xy"], tr["inicio_cm"]
            if (tr.get("para") or "").strip().upper() == nn:
                return tr["pick_xy"], tr["fim_cm"]
        # Fallback: locate pillar/node by name
        loc_n = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[node_name], elem_types=["pilar", "pilar_fundacao"])
        if loc_n["elementos"] and loc_n["elementos"][0].get("pick_xy"):
            nxy = loc_n["elementos"][0]["pick_xy"]
            return _resolve_beam_node_xy(drv, floor_name, beam_el, node_xy=(nxy[0], nxy[1]), sublevel=sublevel)
        raise ValueError(f"Nó/apoio '{node_name}' não encontrado na viga '{beam_el['nome']}'.")

    e_l = (end or "inicio").strip().lower()
    if e_l in ("fim", "end", "final"):
        return trechos[-1]["pick_xy"], trechos[-1]["fim_cm"]
    return trechos[0]["pick_xy"], trechos[0]["inicio_cm"]


def set_structural_fixity(
    drv: EberickDriver,
    floor_name: str,
    elem_type: str,
    names: List[str],
    fixity: str = "rotular",
    node_name: Optional[str] = None,
    node_xy: Optional[Tuple[float, float]] = None,
    end: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Aplica vinculação a vigas ou pilares no croqui:
      - `elem_type='viga'` + `fixity='rotular'`     -> `rotviga` (viga + extremidade/nó!)
      - `elem_type='viga'` + `fixity='semirrigido'` -> `semirrigido` (viga + nó!)
      - `elem_type='viga'` + `fixity='engastar'`    -> `engviga` (viga [+ extremidade/nó opcional])
      - `elem_type='pilar'` + `fixity='rotular'`    -> `rotpilar` (pilares selecionados + Enter)
      - `elem_type='pilar'` + `fixity='engastar'`   -> `engpilar` (pilares selecionados + Enter)
    """
    et = elem_type.strip().lower()
    fx = fixity.strip().lower().replace("í", "i")
    norm_et = "viga" if et.startswith("viga") else "pilar" if et.startswith("pilar") else et
    if fx.startswith("rot"):
        norm_fx = "rotular"
    elif fx.startswith("eng"):
        norm_fx = "engastar"
    elif fx.startswith("semi"):
        norm_fx = "semirrigido"
    else:
        norm_fx = fx

    cmd_tbl = {
        ("viga", "rotular"): "rotviga",
        ("viga", "semirrigido"): "semirrigido",
        ("viga", "engastar"): "engviga",
        ("pilar", "rotular"): "rotpilar",
        ("pilar", "engastar"): "engpilar",
    }
    key = (norm_et, norm_fx)
    if key not in cmd_tbl:
        raise ValueError(f"Combinação inválida ({elem_type}, {fixity}). Use viga (rotular|semirrigido|engastar) ou pilar (rotular|engastar).")

    native_cmd = cmd_tbl[key]

    # Pilares: selection command (pilar coords -> Enter)
    if norm_et == "pilar":
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names, elem_types=["pilar", "pilar_fundacao"])
        targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
        return _execute_selection_cad_command(
            drv, floor_name, native_cmd, f"set_fixity_pilar_{norm_fx}", targets, sublevel=sublevel, confirm_enter=True, apply=apply
        )

    # Vigas: `rotviga` and `semirrigido` require (beam_span_pick_xy, node_xy) per beam!
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names, elem_types=["viga"])
    if not loc["elementos"]:
        raise ValueError(f"Nenhuma viga localizada em '{floor_name}' para {names}.")

    pairs = []
    for el in loc["elementos"]:
        if norm_fx in ("rotular", "semirrigido") or node_name or node_xy or end:
            b_xy, n_xy = _resolve_beam_node_xy(drv, floor_name, el, node_name=node_name, node_xy=node_xy, end=end, sublevel=sublevel)
            pairs.append({"viga": el["nome"], "viga_pick_xy": b_xy, "no_xy": n_xy})
        else:
            pairs.append({"viga": el["nome"], "viga_pick_xy": el["pick_xy"], "no_xy": None})

    if not apply:
        return {
            "action": f"set_fixity_viga_{norm_fx}",
            "native_command": native_cmd,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "alvos": pairs,
            "note": f"Dry-run: {len(pairs)} vínculo(s) mapeado(s) para '{native_cmd}'. Passe --apply para executar.",
        }

    steps: List[str] = []
    for p in pairs:
        steps.append(_fmt_xy(*p["viga_pick_xy"]))
        if p["no_xy"] is not None:
            steps.append(_fmt_xy(*p["no_xy"]))

    res = run_cad_interactive(
        drv,
        native_cmd,
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=(norm_fx == "engastar" and all(p["no_xy"] is None for p in pairs)),
        end_esc=True,
    )
    return {
        "action": f"set_fixity_viga_{norm_fx}",
        "native_command": native_cmd,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "alvos": pairs,
        **res,
    }


# ==============================================================================
# 4. VÍNCULOS EM LOTE (VIGAS, FUNDAÇÕES E LAJES)
# ==============================================================================

def apply_beam_links(
    drv: EberickDriver,
    floor_name: str,
    mode: str = "dialog",
    extremo_viga: str = "Não alterar",
    extremo_pilar: str = "Não alterar",
    interno_pilar: str = "Não alterar",
    extremo_parede: str = "Não alterar",
    interno_parede: str = "Não alterar",
    beam_names: Optional[List[str]] = None,
    floors: Optional[List[str]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Aplica vínculos em lote em vigas:
      - `mode='engastar_todas'` -> `engtodasvigas` (engasta todas as vigas do pavimento)
      - `mode='rotular_todas'`  -> `rottodasvigas` (rotula todas as vigas do pavimento)
      - `mode='dialog'`         -> `vinculos` ('Aplicar vínculos em vigas'):
          * `extremo_viga`   (`102`): 'Rotular' | 'Engastar' | 'Semirrígido' | 'Não alterar'
          * `extremo_pilar`  (`103`): 'Rotular' | 'Engastar' | 'Semirrígido' | 'Não alterar'
          * `interno_pilar`  (`104`): 'Engastar' | 'Semirrígido' | 'Não alterar'
          * `extremo_parede` (`105`): 'Rotular' | 'Engastar' | 'Semirrígido' | 'Não alterar'
          * `interno_parede` (`106`): 'Engastar' | 'Semirrígido' | 'Não alterar'
          * Se `beam_names` informado -> 'Selecionando elementos' (`111`) + coordenadas + Enter
          * Se `floors` informado (ou sem `beam_names`) -> 'Pavimento Inteiro' (`112`) + ListBox (`113`)
    """
    md = mode.strip().lower()
    if md in ("engastar_todas", "rotular_todas"):
        ncmd = "engtodasvigas" if md == "engastar_todas" else "rottodasvigas"
        if not apply:
            return {"action": f"beam_links_{md}", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name}
        tab = _open_croqui_or_sublevel(drv, floor_name)
        drv.cancel_all()
        r0 = send_cad_input(drv, ncmd, cancel_before=False, wait_after=0.45)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": f"beam_links_{md}", "native_command": ncmd, "mode": "applied", "applied": True, "pavimento": floor_name, "active_tab": tab, "confirmations": popups, "prompt": r0["prompt_after"]}

    targets = []
    if beam_names:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, names=beam_names, elem_types=["viga"])
        for el in loc["elementos"]:
            if el.get("pick_xy"):
                targets.append({"nome": el["nome"], "pick_xy": el["pick_xy"]})

    target_floors = floors or ([floor_name] if not beam_names else [])
    cfg = {
        "extremo_viga": extremo_viga,
        "extremo_pilar": extremo_pilar,
        "interno_pilar": interno_pilar,
        "extremo_parede": extremo_parede,
        "interno_parede": interno_parede,
        "escopo": "selecao" if beam_names else "pavimentos",
        "vigas": targets,
        "pavimentos": target_floors,
    }
    if not apply:
        return {"action": "apply_beam_links", "native_command": "vinculos", "mode": "dry-run", "applied": False, "pavimento": floor_name, **cfg}

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name)
    drv.cancel_all()
    send_cad_input(drv, "vinculos", cancel_before=False, wait_after=0.5, inspect_dialog=False)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError("Diálogo 'Aplicar vínculos em vigas' não abriu.")
    dh = dlgs[0][0]
    drv.select_combo_item(dh, 102, extremo_viga)
    drv.select_combo_item(dh, 103, extremo_pilar)
    drv.select_combo_item(dh, 104, interno_pilar)
    drv.select_combo_item(dh, 105, extremo_parede)
    drv.select_combo_item(dh, 106, interno_parede)

    lb_res = None
    if beam_names:
        drv.click_button(dh, 111)  # Selecionando elementos
    else:
        drv.click_button(dh, 112)  # Pavimento Inteiro
        safe_sleep(0.15)
        lb_res = drv.select_listbox_items(dh, 113, target_floors)

    drv.click_button(dh, 1)  # OK
    safe_sleep(0.45)

    transcript = []
    if beam_names and targets:
        for t in targets:
            r = send_cad_input(drv, _fmt_xy(*t["pick_xy"]), cancel_before=False, wait_after=0.35)
            transcript.append({"viga": t["nome"], "prompt": r["prompt_after"]})
        send_cad_input(drv, "", cancel_before=False, wait_after=0.45)

    popups = drv._confirm_followup_popups(0, accept_yes=True)
    drv.cancel_all()
    return {
        "action": "apply_beam_links",
        "native_command": "vinculos",
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "active_tab": tab,
        "listbox": lb_res,
        "transcript": transcript,
        "confirmations": popups,
        **cfg,
    }


def set_foundation_links(
    drv: EberickDriver,
    floor_name: str,
    link_type: str = "Rotulado",
    foundation_names: Optional[List[str]] = None,
    all_foundations: bool = False,
    dof_settings: Optional[Dict[str, Tuple[str, Optional[float]]]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Altera vínculos das fundações:
      - Se `all_foundations=True` e `link_type` é 'Engastado' ou 'Rotulado':
          usa `engfund` (*Engastar todas as fundações*) ou `libfund` (*Rotular todas as fundações*)!
      - Caso contrário: usa `atribvinc` (*Aplicar vínculos em fundações*):
          seleciona as fundações -> Enter -> diálogo 'Vínculos' (`102` ComboBox:
          'Rotulado' | 'Engastado' | 'Deslizante' | 'Elástico padrão' | 'Personalizado').
          Para 'Personalizado', informe `dof_settings` com chaves em
          `{'dx','dy','dz','rx','ry','rz'}` -> `('Livre'|'Fixo'|'Elástico', k_opcional)`.
    """
    lt_map = {
        "rotulado": "Rotulado",
        "rotular": "Rotulado",
        "engastado": "Engastado",
        "engastar": "Engastado",
        "deslizante": "Deslizante",
        "elastico": "Elástico padrão",
        "elastico padrao": "Elástico padrão",
        "elástico padrão": "Elástico padrão",
        "personalizado": "Personalizado",
    }
    lt = lt_map.get(link_type.strip().lower().replace("á", "a").replace("ã", "a"), link_type)

    if all_foundations and lt in ("Engastado", "Rotulado"):
        ncmd = "engfund" if lt == "Engastado" else "libfund"
        if not apply:
            return {"action": "set_foundation_links_all", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name, "tipo": lt}
        tab = _open_croqui_or_sublevel(drv, floor_name)
        drv.cancel_all()
        r0 = send_cad_input(drv, ncmd, cancel_before=False, wait_after=0.45)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": "set_foundation_links_all", "native_command": ncmd, "mode": "applied", "applied": True, "pavimento": floor_name, "tipo": lt, "active_tab": tab, "confirmations": popups, "prompt": r0["prompt_after"]}

    if not foundation_names:
        raise ValueError("Informe `foundation_names` (ex.: ['P1','P2']) ou `all_foundations=True`.")

    loc = locate_elements_in_croqui(drv, floor_name=floor_name, names=foundation_names, elem_types=["pilar_fundacao", "pilar"])
    targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
    if not targets:
        raise ValueError(f"Nenhuma fundação localizada em '{floor_name}' para {foundation_names}.")

    if not apply:
        return {
            "action": "set_foundation_links",
            "native_command": "atribvinc",
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "tipo": lt,
            "dof_settings": dof_settings,
            "fundacoes": targets,
            "note": f"Dry-run: {len(targets)} fundação(ões) pronta(s) para vínculo '{lt}'. Passe --apply para aplicar.",
        }

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name)
    drv.cancel_all()
    send_cad_input(drv, "atribvinc", cancel_before=False, wait_after=0.4)
    for t in targets:
        send_cad_input(drv, _fmt_xy(*t["pick_xy"]), cancel_before=False, wait_after=0.35)
        drv.resolve_selection_disambiguation("fund")
    send_cad_input(drv, "", cancel_before=False, wait_after=0.55, inspect_dialog=False)

    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError("Diálogo 'Vínculos' das fundações não abriu após Enter.")
    dh = dlgs[0][0]
    drv.select_combo_item(dh, 102, lt)
    safe_sleep(0.2)

    if lt == "Personalizado" and dof_settings:
        dof_ids = {
            "dx": (103, 109), "dy": (104, 110), "dz": (105, 111),
            "rx": (106, 112), "ry": (107, 113), "rz": (108, 114),
        }
        for k, (mode_dof, kval) in dof_settings.items():
            kl = k.strip().lower()
            if kl in dof_ids:
                cb_id, ed_id = dof_ids[kl]
                drv.select_combo_item(dh, cb_id, mode_dof)
                safe_sleep(0.1)
                if kval is not None and "el" in mode_dof.lower():
                    drv.set_edit_value(dh, ed_id, f"{float(kval):g}")

    drv.click_button(dh, 1)  # OK
    safe_sleep(0.4)
    popups = drv._confirm_followup_popups(0, accept_yes=True)
    drv.cancel_all()
    return {
        "action": "set_foundation_links",
        "native_command": "atribvinc",
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "active_tab": tab,
        "tipo": lt,
        "fundacoes": targets,
        "confirmations": popups,
    }


def set_slab_fixity(
    drv: EberickDriver,
    floor_name: str,
    mode: str = "engastar",
    bar_names: Optional[List[str]] = None,
    bar_points: Optional[List[Tuple[float, float]]] = None,
    slab_name: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Controla vínculos de lajes no croqui:
      - `mode='engastar'`        -> `englaje`       (seleciona vigas/barras de fronteira + Enter)
      - `mode='rotular'`         -> `liblaje`       (rotula lajes nas vigas/barras + Enter)
      - `mode='redistribuicao'`  -> `engasteredist` (engasta lajes com redistribuição + Enter)
      - `mode='engastar_viga'`   -> `englajeviga`   (seleciona `slab_name` -> seleciona vigas de bordo + Enter)
      - `mode='engastar_lance'`  -> `englajecima`   (engasta laje em lance superior nas barras + Enter)
      - `mode='engastar_todas'`  -> `todasleng`     (engasta todas as lajes do pavimento)
      - `mode='rotular_todas'`   -> `todasllib`     (rotula todas as lajes do pavimento)
    """
    md = mode.strip().lower().replace("ç", "c").replace("ã", "a")
    if md in ("engastar_todas", "rotular_todas"):
        ncmd = "todasleng" if md == "engastar_todas" else "todasllib"
        if not apply:
            return {"action": f"slab_fixity_{md}", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name}
        tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
        drv.cancel_all()
        r0 = send_cad_input(drv, ncmd, cancel_before=False, wait_after=0.45)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": f"slab_fixity_{md}", "native_command": ncmd, "mode": "applied", "applied": True, "pavimento": floor_name, "active_tab": tab, "confirmations": popups, "prompt": r0["prompt_after"]}

    cmd_map = {
        "engastar": "englaje",
        "rotular": "liblaje",
        "redistribuicao": "engasteredist",
        "engastar_viga": "englajeviga",
        "engastar_lance": "englajecima",
    }
    if md not in cmd_map:
        raise ValueError(f"mode inválido: '{mode}'. Use engastar|rotular|redistribuicao|engastar_viga|engastar_lance|engastar_todas|rotular_todas.")
    ncmd = cmd_map[md]

    targets: List[Dict[str, Any]] = []
    for pt in bar_points or []:
        targets.append({"nome": f"({pt[0]},{pt[1]})", "tipo": "coordenada", "pick_xy": [float(pt[0]), float(pt[1])]})
    if bar_names:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=bar_names, elem_types=["viga", "barra"])
        for el in loc["elementos"]:
            for idx, pt in enumerate(el.get("pick_points") or ([el["pick_xy"]] if el.get("pick_xy") else []), 1):
                targets.append({"nome": f"{el['nome']} (t{idx})", "tipo": el["tipo"], "pick_xy": pt})

    if md == "engastar_viga":
        if not slab_name or not targets:
            raise ValueError("'engastar_viga' exige `slab_name` (ex.: 'L1') e `bar_names`/`bar_points` das vigas de bordo.")
        loc_l = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[slab_name], elem_types=["laje"])
        if not loc_l["elementos"] or not loc_l["elementos"][0].get("pick_xy"):
            raise ValueError(f"Laje '{slab_name}' não localizada em '{floor_name}'.")
        laje_xy = loc_l["elementos"][0]["pick_xy"]
        if not apply:
            return {"action": "slab_fixity_engastar_viga", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name, "laje": slab_name, "laje_xy": laje_xy, "vigas": targets}
        steps = [_fmt_xy(*laje_xy)] + [_fmt_xy(*t["pick_xy"]) for t in targets]
        res = run_cad_interactive(drv, ncmd, steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=True, end_esc=True)
        return {"action": "slab_fixity_engastar_viga", "native_command": ncmd, "mode": "applied", "applied": True, "laje": slab_name, "vigas": targets, **res}

    return _execute_selection_cad_command(
        drv, floor_name, ncmd, f"slab_fixity_{md}", targets, sublevel=sublevel, confirm_enter=True, apply=apply
    )


# ==============================================================================
# 5. COPIAR DADOS (`cpdados` - PAINEL DINÂMICO PARA QUALQUER ELEMENTO!)
# ==============================================================================

def _norm_txt(s: str) -> str:
    rep = str.maketrans("áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ", "aaaaeeioooucAAAAEEIOOOUC")
    return (s or "").translate(rep).strip().lower()


def copy_data(
    drv: EberickDriver,
    floor_name: str,
    source_name: Optional[str] = None,
    source_xy: Optional[Tuple[float, float]] = None,
    properties: Optional[List[str]] = None,
    target_names: Optional[List[str]] = None,
    target_coords: Optional[List[Tuple[float, float]]] = None,
    target_floors: Optional[List[str]] = None,
    scope: Optional[str] = None,
    elem_type: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Executa o comando nativo `cpdados` (*Copiar dados*) para copiar propriedades de um elemento
    de referência (ex.: laje L1, viga V1, pilar P1, fundação P1) para outros elementos do mesmo tipo
    ou para pavimentos inteiros!

    Parâmetros:
      - `source_name` / `source_xy`: elemento de origem (ex.: 'L1') ou coordenada `(x, y)`
      - `properties`: lista de rótulos (match parcial sem acento) das caixas a marcar no painel
        'Copiar dados (...)', ex.: `['geometria', 'grupo de carga', 'carga extra']`, ou `['todos']`!
        Se omitido ou `apply=False`, em dry-run lista exatamente a origem/destinos mapeados.
      - `target_names` / `target_coords`: elementos de destino no pavimento corrente (ex.: `['L2','L3','L4']`)
      - `target_floors`: se informado (e sem `target_names`/`target_coords`), envia `<Enter>` para abrir
        'Aplicar para' e aplica a TODOS os elementos do mesmo tipo nesses pavimentos!
      - `scope`: opcional para vigas/pilares: `'selecao'` ou `'inteira'` (`Viga inteira`/`Prumada inteira`).
    """
    src_xy = None
    src_type = elem_type
    if source_name:
        loc_s = locate_elements_in_croqui(
            drv, floor_name=floor_name, sublevel=sublevel, names=[source_name],
            elem_types=[elem_type] if elem_type else None,
        )
        if not loc_s["elementos"] or not loc_s["elementos"][0].get("pick_xy"):
            raise ValueError(f"Elemento referência '{source_name}' não localizado em '{floor_name}'.")
        src_xy = loc_s["elementos"][0]["pick_xy"]
        src_type = loc_s["elementos"][0]["tipo"]
    elif source_xy is not None:
        src_xy = [float(source_xy[0]), float(source_xy[1])]
    else:
        raise ValueError("Informe `source_name` ou `source_xy`.")

    targets: List[Dict[str, Any]] = []
    for pt in target_coords or []:
        targets.append({"nome": f"({pt[0]},{pt[1]})", "pick_xy": [float(pt[0]), float(pt[1])]})
    if target_names:
        loc_t = locate_elements_in_croqui(
            drv, floor_name=floor_name, sublevel=sublevel, names=target_names,
            elem_types=[src_type] if src_type else None,
        )
        for el in loc_t["elementos"]:
            if el.get("pick_xy"):
                targets.append({"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]})

    if not targets and not target_floors:
        raise ValueError("Informe `target_names`/`target_coords` OU `target_floors` (para aplicar a pavimentos inteiros).")

    props_want = properties or ["todos"]
    if not apply:
        return {
            "action": "copy_data",
            "native_command": "cpdados",
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "origem": {"nome": source_name, "tipo": src_type, "pick_xy": src_xy},
            "propriedades": props_want,
            "escopo": scope,
            "destinos": targets,
            "pavimentos_destino": target_floors,
            "note": "Dry-run: origem e destinos mapeados para 'cpdados'. Passe --apply para executar.",
        }

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()

    r0 = send_cad_input(drv, "cpdados", cancel_before=False, wait_after=0.4)
    r1 = send_cad_input(drv, _fmt_xy(*src_xy), cancel_before=False, wait_after=0.55, inspect_dialog=False)
    # Auto-resolve overlapping element disambiguation if needed
    type_hint = {"pilar_fundacao": "fund", "pilar": "pilar", "viga": "viga", "laje": "laje", "barra": "barra"}.get(src_type or "", None)
    if drv.resolve_selection_disambiguation(type_hint):
        safe_sleep(0.45)

    # Find modeless 'Copiar dados (...)' dialog
    cp_dlg = None
    for dh, dt, dc in drv.list_dialogs():
        if "copiar dados" in (dt or "").lower():
            cp_dlg = (dh, dt)
            break
    if not cp_dlg:
        drv.cancel_all()
        raise RuntimeError(f"Painel 'Copiar dados (...)' não abriu após selecionar origem (prompt={drv.get_prompt()!r}).")

    dh, dt = cp_dlg
    sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
    want_all = any(_norm_txt(p) in ("todos", "tudo", "all", "*") for p in props_want)
    wants_norm = [_norm_txt(p) for p in props_want]

    available_props = []
    checked_props = []
    for c in sc.get("controls", []):
        if c.get("class") == "Button" and c.get("subtype") == "AutoCheckBox" and c.get("enabled"):
            cid = c["id"]
            lbl = c.get("text") or ""
            lbl_n = _norm_txt(lbl)
            available_props.append({"id": cid, "label": lbl})
            should_check = want_all or any(w in lbl_n for w in wants_norm)
            drv.set_checkbox(dh, cid, should_check)
            if should_check:
                checked_props.append(lbl)
        elif scope and c.get("class") == "Button" and c.get("subtype") == "AutoRadioButton" and c.get("enabled"):
            lbl_n = _norm_txt(c.get("text") or "")
            sc_n = _norm_txt(scope)
            if (sc_n.startswith("int") and "inteir" in lbl_n) or (sc_n.startswith("sel") and "sele" in lbl_n):
                drv.click_button(dh, c["id"])
                safe_sleep(0.1)

    safe_sleep(0.15)
    applied_floors = None
    dest_transcript = []

    if targets:
        for t in targets:
            rt = send_cad_input(drv, _fmt_xy(*t["pick_xy"]), cancel_before=False, wait_after=0.35, inspect_dialog=False)
            drv.resolve_selection_disambiguation(type_hint)
            dest_transcript.append({"destino": t["nome"], "prompt": rt["prompt_after"]})
        # Confirm selection with <Enter>
        send_cad_input(drv, "", cancel_before=False, wait_after=0.45, inspect_dialog=False)
    else:
        # Press <Enter> directly to open 'Aplicar para' floor list dialog
        send_cad_input(drv, "", cancel_before=False, wait_after=0.55, inspect_dialog=False)
        ap_dlg = None
        for d2h, d2t, _ in drv.list_dialogs():
            if "aplicar" in (d2t or "").lower():
                ap_dlg = d2h
                break
        if not ap_dlg:
            drv.cancel_all()
            raise RuntimeError("Diálogo 'Aplicar para' não abriu após <Enter> em cpdados.")
        applied_floors = drv.select_listbox_items(ap_dlg, 101, target_floors)
        drv.click_button(ap_dlg, 1)  # OK
        safe_sleep(0.45)

    popups = drv._confirm_followup_popups(0, accept_yes=True)
    drv.cancel_all()
    return {
        "action": "copy_data",
        "native_command": "cpdados",
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "active_tab": tab,
        "panel_title": dt,
        "origem": {"nome": source_name, "tipo": src_type, "pick_xy": src_xy},
        "propriedades_disponiveis": available_props,
        "propriedades_marcadas": checked_props,
        "destinos": dest_transcript,
        "pavimentos_aplicados": applied_floors,
        "confirmations": popups,
        "final_prompt": drv.get_prompt(),
    }


# ==============================================================================
# 6. UNIFICAR VIGAS, GIRAR PILAR, NÓS E FIXAÇÃO DE SEÇÕES
# ==============================================================================

def unify_beams(
    drv: EberickDriver,
    floor_name: str,
    beam_names: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Unifica 2 ou mais vigas em uma única viga (`unif` — mantém o nome da primeira)."""
    if not beam_names or len(beam_names) < 2:
        raise ValueError("Informe pelo menos 2 nomes de vigas para unificar (ex.: ['V1', 'V2']).")
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=beam_names, elem_types=["viga"])
    by_name = {el["nome"].upper(): el for el in loc["elementos"]}
    ordered = []
    for bn in beam_names:
        el = by_name.get(bn.strip().upper())
        if not el or not el.get("pick_xy"):
            raise ValueError(f"Viga '{bn}' não localizada em '{floor_name}'.")
        ordered.append({"nome": el["nome"], "pick_xy": el["pick_xy"]})

    if not apply:
        return {"action": "unify_beams", "native_command": "unif", "mode": "dry-run", "applied": False, "pavimento": floor_name, "vigas": ordered}

    steps = [_fmt_xy(*o["pick_xy"]) for o in ordered]
    res = run_cad_interactive(drv, "unif", steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=True, end_esc=True)
    popups = drv._confirm_followup_popups(0, accept_yes=True)
    return {"action": "unify_beams", "native_command": "unif", "mode": "applied", "applied": True, "vigas": ordered, "confirmations": popups, **res}


def rotate_pillar(
    drv: EberickDriver,
    floor_name: str,
    pillar_name: str,
    angle: float,
    ref_xy: Optional[Tuple[float, float]] = None,
    fix_vertex_xy: Optional[Tuple[float, float]] = None,
    fix_point_xy: Optional[Tuple[float, float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Rotaciona um pilar sem deslocar as vigas (`girar`):
      Pilar -> Ponto de referência (<Enter> para ponto fixo atual, ou `ref_xy`) ->
      Ângulo (`angle` graus) -> Fixar seção (<Enter> para centro, ou `fix_vertex_xy` + `fix_point_xy`).
    """
    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[pillar_name], elem_types=["pilar", "pilar_fundacao"])
    if not loc["elementos"] or not loc["elementos"][0].get("pick_xy"):
        raise ValueError(f"Pilar '{pillar_name}' não localizado em '{floor_name}'.")
    p_xy = loc["elementos"][0]["pick_xy"]

    steps = [
        _fmt_xy(*p_xy),
        _fmt_xy(*ref_xy) if ref_xy is not None else "",
        f"{float(angle):g}",
    ]
    if fix_vertex_xy is not None and fix_point_xy is not None:
        steps += [_fmt_xy(*fix_vertex_xy), _fmt_xy(*fix_point_xy)]
    else:
        steps.append("")  # <Enter> para centrar seção

    if not apply:
        return {"action": "rotate_pillar", "native_command": "girar", "mode": "dry-run", "applied": False, "pavimento": floor_name, "pilar": pillar_name, "angulo": angle, "steps": steps}

    res = run_cad_interactive(drv, "girar", steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
    return {"action": "rotate_pillar", "native_command": "girar", "mode": "applied", "applied": True, "pilar": pillar_name, "angulo": angle, **res}


def manage_nodes(
    drv: EberickDriver,
    floor_name: str,
    action: str,
    points: List[Tuple[float, float]],
    bar_name: Optional[str] = None,
    bar_xy: Optional[Tuple[float, float]] = None,
    new_xy: Optional[Tuple[float, float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Operações sobre nós no croqui:
      - `action='criar'`       (`no`)           : cria nó(s) nos pontos `points` (sobre barra/viga divide o trecho!)
      - `action='remover'`     (`elimno`)       : remove nó(s) adicionais nos pontos `points`
      - `action='unir'`        (`unirno`)       : une nós próximos nos pontos `points`
      - `action='reposicionar'`(`reposicionar`) : move extremidade `points[0]` da barra/viga (`bar_name` ou `bar_xy`) para `new_xy`
    """
    act = action.strip().lower()
    if act not in ("criar", "remover", "unir", "reposicionar"):
        raise ValueError(f"action inválida: '{action}'. Use criar|remover|unir|reposicionar.")
    if not points:
        raise ValueError("Informe `points` com pelo menos 1 coordenada `(x, y)`.")

    if act == "criar":
        steps = [_fmt_xy(*pt) for pt in points]
        if not apply:
            return {"action": "node_create", "native_command": "no", "mode": "dry-run", "applied": False, "pavimento": floor_name, "pontos": points}
        res = run_cad_interactive(drv, "no", steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
        return {"action": "node_create", "native_command": "no", "mode": "applied", "applied": True, "pontos": points, **res}

    if act in ("remover", "unir"):
        ncmd = "elimno" if act == "remover" else "unirno"
        targets = [{"nome": f"nó({x},{y})", "tipo": "no", "pick_xy": [float(x), float(y)]} for x, y in points]
        return _execute_selection_cad_command(drv, floor_name, ncmd, f"node_{act}", targets, sublevel=sublevel, confirm_enter=True, apply=apply)

    # reposicionar
    if new_xy is None:
        raise ValueError("'reposicionar' exige `new_xy` (nova posição do nó).")
    if bar_name:
        loc_b = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[bar_name], elem_types=["viga", "barra"])
        if not loc_b["elementos"] or not loc_b["elementos"][0].get("pick_xy"):
            raise ValueError(f"Viga/barra '{bar_name}' não localizada em '{floor_name}'.")
        b_xy = loc_b["elementos"][0]["pick_xy"]
    elif bar_xy is not None:
        b_xy = [float(bar_xy[0]), float(bar_xy[1])]
    else:
        raise ValueError("'reposicionar' exige `bar_name` ou `bar_xy`.")

    steps = [_fmt_xy(*b_xy), _fmt_xy(*points[0]), _fmt_xy(*new_xy)]
    if not apply:
        return {"action": "node_reposition", "native_command": "reposicionar", "mode": "dry-run", "applied": False, "pavimento": floor_name, "steps": steps}
    res = run_cad_interactive(drv, "reposicionar", steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
    return {"action": "node_reposition", "native_command": "reposicionar", "mode": "applied", "applied": True, "steps": steps, **res}


def fix_section(
    drv: EberickDriver,
    floor_name: str,
    elem_type: str,
    name: str,
    center: bool = True,
    face_or_vertex_xy: Optional[Tuple[float, float]] = None,
    fix_point_or_dist: Optional[str] = None,
    span_index: int = 0,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Fixa seção de pilar ou viga:
      - `elem_type='pilar'`        -> `fixarsec`  (Pilar -> <Enter> Centro OU vértice + ponto fixo)
      - `elem_type='viga'`         -> `fixviga`   (Viga -> <Enter> Centro OU face + ponto fixação)
      - `elem_type='viga_trecho'`  -> `fixtrecho` (Trecho da viga -> <Enter> Centro OU face + ponto/distância)
    """
    et = elem_type.strip().lower()
    cmd_map = {"pilar": "fixarsec", "viga": "fixviga", "viga_trecho": "fixtrecho", "trecho": "fixtrecho"}
    if et not in cmd_map:
        raise ValueError(f"elem_type inválido: '{elem_type}'. Use pilar|viga|viga_trecho.")
    ncmd = cmd_map[et]
    q_types = ["pilar", "pilar_fundacao"] if et == "pilar" else ["viga"]

    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[name], elem_types=q_types)
    if not loc["elementos"]:
        raise ValueError(f"Elemento '{name}' não localizado em '{floor_name}'.")
    el = loc["elementos"][0]
    pick_pts = el.get("pick_points") or ([el["pick_xy"]] if el.get("pick_xy") else [])
    if not pick_pts:
        raise ValueError(f"Elemento '{name}' sem coordenadas.")
    pick_xy = pick_pts[min(max(0, int(span_index)), len(pick_pts) - 1)]

    steps = [_fmt_xy(*pick_xy)]
    if center or face_or_vertex_xy is None:
        steps.append("")  # <Enter> para centrar seção
    else:
        steps.append(_fmt_xy(*face_or_vertex_xy))
        if fix_point_or_dist is not None:
            steps.append(str(fix_point_or_dist))

    if not apply:
        return {"action": f"fix_section_{et}", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name, "elemento": name, "steps": steps}

    res = run_cad_interactive(drv, ncmd, steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
    return {"action": f"fix_section_{et}", "native_command": ncmd, "mode": "applied", "applied": True, "elemento": name, "steps": steps, **res}


# ==============================================================================
# 7. VAZIOS, FUROS (LAJE / VIGA), CONTRAFLECHA E CARGAS
# ==============================================================================

def manage_openings(
    drv: EberickDriver,
    floor_name: str,
    kind: str,
    point_xy: Optional[Tuple[float, float]] = None,
    p2_xy: Optional[Tuple[float, float]] = None,
    radius: Optional[float] = None,
    slab_name: Optional[str] = None,
    beam_name: Optional[str] = None,
    hole_orientation: str = "Horizontal",
    hole_shape: str = "Circular",
    width_b: float = 10.0,
    height_h: float = 10.0,
    dist_top: float = 10.0,
    dist_face: float = 10.0,
    remove_elements: str = "Vigas e lajes",
    remove_floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Gerencia vazios e furos em lajes e vigas:
      - `kind='vazio'`       (`vazio`)       : define região como vazio no ponto `point_xy` (ou centroide de `slab_name`)
      - `kind='furo_ret'`    (`furoretlaje`) : furo retangular em laje entre `point_xy` e `p2_xy`
      - `kind='furo_circ'`   (`furocirlaje`) : furo circular em laje com centro `point_xy` e `radius` (ou `p2_xy`)
      - `kind='furo_viga'`   (`furoviga`)    : furo em viga (diálogo 'Furo': `927` Tipo, `920` Formato, `921` B, `922` H, `923` d, `935` f) no ponto `point_xy` (ou meio de `beam_name`)
      - `kind='remover'`     (`remfuros`)    : remove furos (diálogo 'Remover furos': `101` Vigas, `102` Lajes, `103` Vigas e lajes, `105` Pavimento inteiro + `106` ListBox)
    """
    k = kind.strip().lower()
    if k == "vazio":
        if point_xy is None and slab_name:
            loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[slab_name], elem_types=["laje"])
            if loc["elementos"] and loc["elementos"][0].get("pick_xy"):
                point_xy = tuple(loc["elementos"][0]["pick_xy"])
        if point_xy is None:
            raise ValueError("'vazio' exige `point_xy` ou `slab_name`.")
        if not apply:
            return {"action": "add_void", "native_command": "vazio", "mode": "dry-run", "applied": False, "pavimento": floor_name, "ponto": list(point_xy)}
        res = run_cad_interactive(drv, "vazio", steps=[_fmt_xy(*point_xy)], floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
        return {"action": "add_void", "native_command": "vazio", "mode": "applied", "applied": True, "ponto": list(point_xy), **res}

    if k == "furo_ret":
        if point_xy is None or p2_xy is None:
            raise ValueError("'furo_ret' exige `point_xy` e `p2_xy` (cantos opostos dentro da laje).")
        if not apply:
            return {"action": "add_slab_rect_opening", "native_command": "furoretlaje", "mode": "dry-run", "applied": False, "pavimento": floor_name, "p1": list(point_xy), "p2": list(p2_xy)}
        res = run_cad_interactive(drv, "furoretlaje", steps=[_fmt_xy(*point_xy), _fmt_xy(*p2_xy)], floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
        return {"action": "add_slab_rect_opening", "native_command": "furoretlaje", "mode": "applied", "applied": True, **res}

    if k == "furo_circ":
        if point_xy is None:
            raise ValueError("'furo_circ' exige `point_xy` (centro) e `radius` (ou `p2_xy` tangente).")
        tang = p2_xy if p2_xy is not None else ((point_xy[0] + float(radius), point_xy[1]) if radius is not None else None)
        if tang is None:
            raise ValueError("'furo_circ' exige `radius` ou `p2_xy`.")
        if not apply:
            return {"action": "add_slab_circ_opening", "native_command": "furocirlaje", "mode": "dry-run", "applied": False, "pavimento": floor_name, "centro": list(point_xy), "tangente": list(tang)}
        res = run_cad_interactive(drv, "furocirlaje", steps=[_fmt_xy(*point_xy), _fmt_xy(*tang)], floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
        return {"action": "add_slab_circ_opening", "native_command": "furocirlaje", "mode": "applied", "applied": True, **res}

    if k == "furo_viga":
        if point_xy is None and beam_name:
            loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[beam_name], elem_types=["viga"])
            if loc["elementos"] and loc["elementos"][0].get("pick_xy"):
                point_xy = tuple(loc["elementos"][0]["pick_xy"])
        if point_xy is None:
            raise ValueError("'furo_viga' exige `point_xy` sobre o eixo da viga ou `beam_name`.")
        ori = "Vertical" if hole_orientation.strip().lower().startswith("v") else "Horizontal"
        shp = "Circular" if hole_shape.strip().lower().startswith("c") else "Retangular"
        cfg = {"tipo": ori, "formato": shp, "B_cm": width_b, "H_cm": height_h, "dist_topo_cm": dist_top, "dist_face_cm": dist_face, "centro": list(point_xy)}
        if not apply:
            return {"action": "add_beam_opening", "native_command": "furoviga", "mode": "dry-run", "applied": False, "pavimento": floor_name, **cfg}

        check_abort()
        tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
        drv.cancel_all()
        send_cad_input(drv, "furoviga", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dlgs = drv.list_dialogs()
        if not dlgs:
            raise RuntimeError("Diálogo 'Furo' não abriu.")
        dh = dlgs[0][0]
        drv.select_combo_item(dh, 927, ori)
        drv.select_combo_item(dh, 920, shp)
        drv.set_edit_value(dh, 921, f"{float(width_b):g}")
        if shp == "Retangular":
            drv.set_edit_value(dh, 922, f"{float(height_h):g}")
        if ori == "Horizontal":
            drv.set_edit_value(dh, 923, f"{float(dist_top):g}")
        else:
            drv.set_edit_value(dh, 935, f"{float(dist_face):g}")
        drv.click_button(dh, 1)  # OK
        safe_sleep(0.45)
        r_pos = send_cad_input(drv, _fmt_xy(*point_xy), cancel_before=False, wait_after=0.4)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": "add_beam_opening", "native_command": "furoviga", "mode": "applied", "applied": True, "active_tab": tab, "prompt_after": r_pos["prompt_after"], "confirmations": popups, **cfg}

    if k == "remover":
        el_l = remove_elements.strip().lower()
        radio_id = 101 if el_l == "vigas" else (102 if el_l == "lajes" else 103)
        fls = remove_floors or [floor_name]
        if not apply:
            return {"action": "remove_openings", "native_command": "remfuros", "mode": "dry-run", "applied": False, "elementos": remove_elements, "pavimentos": fls}
        check_abort()
        tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
        drv.cancel_all()
        send_cad_input(drv, "remfuros", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dlgs = drv.list_dialogs()
        if not dlgs:
            raise RuntimeError("Diálogo 'Remover furos' não abriu.")
        dh = dlgs[0][0]
        drv.click_button(dh, radio_id)
        drv.click_button(dh, 105)  # Pavimento inteiro
        safe_sleep(0.15)
        lb_res = drv.select_listbox_items(dh, 106, fls)
        drv.click_button(dh, 1)  # OK
        safe_sleep(0.45)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": "remove_openings", "native_command": "remfuros", "mode": "applied", "applied": True, "active_tab": tab, "listbox": lb_res, "confirmations": popups}

    raise ValueError(f"kind inválido: '{kind}'. Use vazio|furo_ret|furo_circ|furo_viga|remover.")


def add_camber(
    drv: EberickDriver,
    floor_name: str,
    value_cm: float,
    beam_name: Optional[str] = None,
    point_xy: Optional[Tuple[float, float]] = None,
    label: str = "C.F.",
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Insere contraflecha (`cf`) em uma viga (valor em cm, ponto no eixo da viga)."""
    if point_xy is None and beam_name:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[beam_name], elem_types=["viga"])
        if loc["elementos"] and loc["elementos"][0].get("pick_xy"):
            point_xy = tuple(loc["elementos"][0]["pick_xy"])
    if point_xy is None:
        raise ValueError("Informe `beam_name` ou `point_xy` sobre o eixo da viga.")

    if not apply:
        return {"action": "add_camber", "native_command": "cf", "mode": "dry-run", "applied": False, "pavimento": floor_name, "indicacao": label, "valor_cm": value_cm, "centro": list(point_xy)}

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()
    send_cad_input(drv, "cf", cancel_before=False, wait_after=0.5, inspect_dialog=False)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError("Diálogo 'Contraflecha' não abriu.")
    dh = dlgs[0][0]
    drv.set_edit_value(dh, 101, label)
    drv.set_edit_value(dh, 102, f"{float(value_cm):g}")
    drv.click_button(dh, 1)
    safe_sleep(0.45)
    r1 = send_cad_input(drv, _fmt_xy(*point_xy), cancel_before=False, wait_after=0.4)
    drv.cancel_all()
    return {"action": "add_camber", "native_command": "cf", "mode": "applied", "applied": True, "active_tab": tab, "valor_cm": value_cm, "centro": list(point_xy), "prompt_after": r1["prompt_after"]}


def manage_loads(
    drv: EberickDriver,
    floor_name: str,
    kind: str,
    action_type: str = "Adicional",
    value: float = 0.0,
    points: Optional[List[Tuple[float, float]]] = None,
    target_names: Optional[List[str]] = None,
    fx_tf: float = 0.0,
    fy_tf: float = 0.0,
    fz_tf: float = 0.0,
    mx_kgfm: float = 0.0,
    my_kgfm: float = 0.0,
    mz_kgfm: float = 0.0,
    replace_existing: bool = False,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lança ou remove cargas no croqui:
      - `kind='linear'`      (`linear`)    : carga linear extra (kgf/m) entre 2 pontos (`points`) OU em vigas (`target_names`)
      - `kind='concentrada'` (`cargaconc`) : carga concentrada (Fx/Fy/Fz em tf, Mx/My/Mz em kgf.m) no ponto `points[0]` ou elemento `target_names[0]`
      - `kind='area'`        (`cargaarea`) : carga por área (kgf/m²) definindo polígono (`points`) OU selecionando lajes (`target_names`)
      - `kind='remover'`     (`remcarga`)  : remove cargas nos pontos `points` / `target_names`
    """
    k = kind.strip().lower()
    if k == "remover":
        targets = [{"nome": f"({x},{y})", "tipo": "coordenada", "pick_xy": [float(x), float(y)]} for x, y in (points or [])]
        if target_names:
            loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=target_names)
            for el in loc["elementos"]:
                if el.get("pick_xy"):
                    targets.append({"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]})
        return _execute_selection_cad_command(drv, floor_name, "remcarga", "remove_loads", targets, sublevel=sublevel, confirm_enter=True, apply=apply)

    pts = [[float(x), float(y)] for x, y in (points or [])]
    if target_names:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=target_names)
        for el in loc["elementos"]:
            if el.get("pick_xy"):
                pts.append(el["pick_xy"])
    if not pts:
        raise ValueError(f"Informe `points` ou `target_names` para carga '{kind}'.")

    if not apply:
        return {"action": f"load_{k}", "mode": "dry-run", "applied": False, "pavimento": floor_name, "acao": action_type, "valor": value, "pontos": pts}

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()

    if k == "linear":
        send_cad_input(drv, "linear", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dh = drv.list_dialogs()[0][0]
        drv.click_button(dh, 157)  # Outra carga (não Parede)
        safe_sleep(0.1)
        drv.select_combo_item(dh, 158, action_type)
        drv.set_edit_value(dh, 154, f"{float(value):g}")
        drv.click_button(dh, 102 if target_names else 103)  # selecionando barras vs dois pontos
        drv.click_button(dh, 1)
        safe_sleep(0.45)
        for p in pts:
            send_cad_input(drv, _fmt_xy(*p), cancel_before=False, wait_after=0.35)
        if target_names:
            send_cad_input(drv, "", cancel_before=False, wait_after=0.4)
        drv.cancel_all()
        return {"action": "load_linear", "native_command": "linear", "mode": "applied", "applied": True, "active_tab": tab, "acao": action_type, "valor_kgf_m": value, "pontos": pts}

    if k == "concentrada":
        send_cad_input(drv, "cargaconc", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dh = drv.list_dialogs()[0][0]
        drv.select_combo_item(dh, 115, action_type)
        drv.set_edit_value(dh, 112, f"{float(fx_tf):g}")
        drv.set_edit_value(dh, 110, f"{float(fy_tf):g}")
        drv.set_edit_value(dh, 108, f"{float(fz_tf):g}")
        drv.set_edit_value(dh, 106, f"{float(mx_kgfm):g}")
        drv.set_edit_value(dh, 104, f"{float(my_kgfm):g}")
        drv.set_edit_value(dh, 102, f"{float(mz_kgfm):g}")
        drv.click_button(dh, 149 if replace_existing else 148)
        drv.click_button(dh, 1)
        safe_sleep(0.45)
        for p in pts:
            send_cad_input(drv, _fmt_xy(*p), cancel_before=False, wait_after=0.35)
        drv.cancel_all()
        return {"action": "load_concentrada", "native_command": "cargaconc", "mode": "applied", "applied": True, "active_tab": tab, "acao": action_type, "pontos": pts}

    if k == "area":
        send_cad_input(drv, "cargaarea", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dh = drv.list_dialogs()[0][0]
        drv.select_combo_item(dh, 158, action_type)
        drv.set_edit_value(dh, 154, f"{float(value):g}")
        drv.click_button(dh, 102 if target_names else 103)
        drv.click_button(dh, 1)
        safe_sleep(0.45)
        for p in pts:
            send_cad_input(drv, _fmt_xy(*p), cancel_before=False, wait_after=0.35)
        send_cad_input(drv, "", cancel_before=False, wait_after=0.4)
        drv.cancel_all()
        return {"action": "load_area", "native_command": "cargaarea", "mode": "applied", "applied": True, "active_tab": tab, "acao": action_type, "valor_kgf_m2": value, "pontos": pts}

    raise ValueError(f"kind inválido: '{kind}'. Use linear|concentrada|area|remover.")


# ==============================================================================
# 8. CORTES (PROJETO E FORMA), RENUMERAÇÃO, TEXTOS DE ELEMENTOS, VERIFICAÇÕES E UNDO
# ==============================================================================

def manage_cuts(
    drv: EberickDriver,
    floor_name: str,
    kind: str = "projeto",
    label: str = "A",
    scale: str = "1:50",
    planified: bool = False,
    projection: str = "corrente",
    projection_floors: Optional[List[str]] = None,
    p1_xy: Optional[Tuple[float, float]] = None,
    p2_xy: Optional[Tuple[float, float]] = None,
    limit_xy: Optional[Tuple[float, float]] = None,
    beam_names: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Lança/remove/renumera cortes:
      - `kind='projeto'`       (`corte`)         : corte no projeto (diálogo 'Corte': `202` Indicação, `206` Escala, `301` Planificado, `401/402/403` Projeção) -> `p1_xy` -> `p2_xy` -> `limit_xy`
      - `kind='forma'`         (`corteforma`)    : insere corte transversal na forma sobre `beam_names`
      - `kind='remover_forma'` (`remcorteforma`) : remove corte na forma sobre `beam_names`
      - `kind='renumerar'`     (`rencorte`)      : renumera todos os cortes do projeto
    """
    k = kind.strip().lower()
    if k in ("forma", "remover_forma"):
        ncmd = "corteforma" if k == "forma" else "remcorteforma"
        if not beam_names:
            raise ValueError(f"'{k}' exige `beam_names` (ex.: ['V1','V2']).")
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=beam_names, elem_types=["viga"])
        targets = []
        for el in loc["elementos"]:
            for idx, pt in enumerate(el.get("pick_points") or [], 1):
                targets.append({"nome": f"{el['nome']} (t{idx})", "tipo": "viga", "pick_xy": pt})
        return _execute_selection_cad_command(drv, floor_name, ncmd, f"cut_{k}", targets, sublevel=sublevel, confirm_enter=True, apply=apply)

    if k == "renumerar":
        if not apply:
            return {"action": "renumber_cuts", "native_command": "rencorte", "mode": "dry-run", "applied": False}
        tab = _open_croqui_or_sublevel(drv, floor_name)
        drv.cancel_all()
        send_cad_input(drv, "rencorte", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        msgs = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": "renumber_cuts", "native_command": "rencorte", "mode": "applied", "applied": True, "active_tab": tab, "messages": msgs}

    if k == "projeto":
        if p1_xy is None or p2_xy is None or limit_xy is None:
            raise ValueError("'projeto' exige `p1_xy`, `p2_xy` (linha do corte) e `limit_xy` (ponto limite/lado de vista).")
        proj_l = projection.strip().lower()
        proj_id = 402 if proj_l.startswith("tod") else (403 if proj_l.startswith("sel") else 401)
        cfg = {"indicacao": label, "escala": scale, "planificado": planified, "projecao": projection, "p1": list(p1_xy), "p2": list(p2_xy), "limite": list(limit_xy)}
        if not apply:
            return {"action": "add_project_cut", "native_command": "corte", "mode": "dry-run", "applied": False, "pavimento": floor_name, **cfg}

        check_abort()
        tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
        drv.cancel_all()
        send_cad_input(drv, "corte", cancel_before=False, wait_after=0.5, inspect_dialog=False)
        dlgs = drv.list_dialogs()
        if not dlgs:
            raise RuntimeError("Diálogo 'Corte' não abriu.")
        dh = dlgs[0][0]
        drv.set_edit_value(dh, 202, label)
        drv.select_combo_item(dh, 206, scale)
        drv.set_checkbox(dh, 301, bool(planified))
        drv.click_button(dh, proj_id)
        if proj_id == 403 and projection_floors:
            safe_sleep(0.15)
            drv.select_listbox_items(dh, 404, projection_floors)
        drv.click_button(dh, 1)  # OK
        safe_sleep(0.45)

        r1 = send_cad_input(drv, _fmt_xy(*p1_xy), cancel_before=False, wait_after=0.35)
        r2 = send_cad_input(drv, _fmt_xy(*p2_xy), cancel_before=False, wait_after=0.35)
        r3 = send_cad_input(drv, _fmt_xy(*limit_xy), cancel_before=False, wait_after=0.45)
        popups = drv._confirm_followup_popups(0, accept_yes=True)
        drv.cancel_all()
        return {"action": "add_project_cut", "native_command": "corte", "mode": "applied", "applied": True, "active_tab": tab, "prompts": [r1["prompt_after"], r2["prompt_after"], r3["prompt_after"]], "confirmations": popups, **cfg}

    raise ValueError(f"kind inválido: '{kind}'. Use projeto|forma|remover_forma|renumerar.")


def renumber_elements(
    drv: EberickDriver,
    floor_name: str,
    scope: str = "pavimento",
    tolerance_cm: float = 50.0,
    select_all: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Renumera elementos estruturais via diálogo nativo `rentodos` ('Renumerar'):
      - `scope='pavimento'` -> 'Pavimento corrente' (ou `'projeto'` -> 'Projeto inteiro') (`1065`)
      - `select_all=True` -> clica 'Todos' (`1062`)
      - `tolerance_cm` -> 'Tolerância' (`1066`, padrão 50 cm)
    """
    sc_lbl = "Projeto inteiro" if scope.strip().lower().startswith("proj") else "Pavimento corrente"
    if not apply:
        return {"action": "renumber_elements", "native_command": "rentodos", "mode": "dry-run", "applied": False, "pavimento": floor_name, "aplicacao": sc_lbl, "tolerancia_cm": tolerance_cm, "todos": select_all}

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name)
    drv.cancel_all()
    send_cad_input(drv, "rentodos", cancel_before=False, wait_after=0.5, inspect_dialog=False)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError("Diálogo 'Renumerar' não abriu.")
    dh = dlgs[0][0]
    drv.select_combo_item(dh, 1065, sc_lbl)
    safe_sleep(0.15)
    if select_all:
        drv.click_button(dh, 1062)  # Todos
        safe_sleep(0.1)
    drv.set_edit_value(dh, 1066, f"{float(tolerance_cm):g}")
    drv.click_button(dh, 1)  # OK
    safe_sleep(0.6)
    popups = drv._confirm_followup_popups(0, accept_yes=True)
    drv.cancel_all()
    return {"action": "renumber_elements", "native_command": "rentodos", "mode": "applied", "applied": True, "active_tab": tab, "aplicacao": sc_lbl, "tolerancia_cm": tolerance_cm, "confirmations": popups}


def reposition_text(
    drv: EberickDriver,
    floor_name: str,
    elem_type: str,
    name: str,
    dest_xy: Tuple[float, float],
    vertex_xy: Optional[Tuple[float, float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Reposiciona o texto/identificação de um elemento no croqui:
      - `elem_type='pilar'` (`postextopilar`): seleciona pilar -> seleciona vértice (`vertex_xy` ou centro do pilar) -> `dest_xy`
      - `elem_type='laje'`  (`posnome`)      : seleciona laje -> `dest_xy`
    """
    et = elem_type.strip().lower()
    if et not in ("pilar", "laje"):
        raise ValueError("elem_type deve ser 'pilar' ou 'laje'.")
    ncmd = "postextopilar" if et == "pilar" else "posnome"
    q_types = ["pilar", "pilar_fundacao"] if et == "pilar" else ["laje"]

    loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[name], elem_types=q_types)
    if not loc["elementos"] or not loc["elementos"][0].get("pick_xy"):
        raise ValueError(f"Elemento '{name}' não localizado em '{floor_name}'.")
    pick_xy = loc["elementos"][0]["pick_xy"]

    if et == "pilar":
        v_xy = list(vertex_xy) if vertex_xy is not None else pick_xy
        steps = [_fmt_xy(*pick_xy), _fmt_xy(*v_xy), _fmt_xy(*dest_xy)]
    else:
        steps = [_fmt_xy(*pick_xy), _fmt_xy(*dest_xy)]

    if not apply:
        return {"action": f"reposition_text_{et}", "native_command": ncmd, "mode": "dry-run", "applied": False, "pavimento": floor_name, "elemento": name, "steps": steps}

    res = run_cad_interactive(drv, ncmd, steps=steps, floor_name=floor_name, sublevel=sublevel, cancel_before=True, confirm_enter=False, end_esc=True)
    return {"action": f"reposition_text_{et}", "native_command": ncmd, "mode": "applied", "applied": True, "elemento": name, "steps": steps, **res}


def check_model_cad(
    drv: EberickDriver,
    floor_name: str,
    check: str = "lancamento",
) -> Dict[str, Any]:
    """
    Executa verificações nativas de integridade do croqui (somente-leitura!):
      - `check='lancamento'`   (`veriflan`)  : Verificar lançamento do pavimento
      - `check='proximidades'` (`verifprox`) : Detectar proximidades entre elementos
      - `check='prumadas'`     (`verifprum`) : Verificar todas as prumadas
    """
    ck = check.strip().lower().replace("ç", "c").replace("ã", "a")
    cmd_map = {"lancamento": "veriflan", "proximidades": "verifprox", "prumadas": "verifprum"}
    if ck not in cmd_map:
        raise ValueError(f"check inválido: '{check}'. Use lancamento|proximidades|prumadas.")
    ncmd = cmd_map[ck]

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name)
    drv.cancel_all()
    send_cad_input(drv, ncmd, cancel_before=False, wait_after=0.6, inspect_dialog=False)

    msgs: List[Dict[str, Any]] = []
    seen = set()
    for _ in range(4):
        dlgs = drv.list_dialogs()
        if not dlgs:
            break
        for dh, dt, _ in dlgs:
            if dh in seen:
                continue
            seen.add(dh)
            texts = []
            try:
                sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
                for c in sc.get("controls", []):
                    if c.get("class") == "Static" and (c.get("text") or "").strip():
                        texts.append(c["text"].strip())
            except Exception:
                pass
            msgs.append({"title": dt, "texts": texts})
            drv.close_dialog(dh)
        safe_sleep(0.2)

    drv.cancel_all()
    return {
        "action": f"check_{ck}",
        "native_command": ncmd,
        "pavimento": floor_name,
        "active_tab": tab,
        "mensagens": msgs,
    }


def undo_redo(
    drv: EberickDriver,
    floor_name: Optional[str] = None,
    action: str = "desfazer",
    count: int = 1,
    apply: bool = False,
) -> Dict[str, Any]:
    """Executa `desfazer` (Undo) ou `refazer` (Redo) `count` vezes no croqui ativo."""
    act = action.strip().lower()
    if act not in ("desfazer", "refazer", "undo", "redo"):
        raise ValueError("action deve ser 'desfazer' (undo) ou 'refazer' (redo).")
    ncmd = "desfazer" if act in ("desfazer", "undo") else "refazer"
    n = max(1, int(count))

    if not apply:
        return {"action": ncmd, "native_command": ncmd, "mode": "dry-run", "applied": False, "count": n, "pavimento": floor_name}

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name) if floor_name else None
    drv.cancel_all()
    for _ in range(n):
        send_cad_input(drv, ncmd, cancel_before=False, wait_after=0.35, inspect_dialog=False)
    return {"action": ncmd, "native_command": ncmd, "mode": "applied", "applied": True, "count": n, "active_tab": tab, "final_prompt": drv.get_prompt()}

