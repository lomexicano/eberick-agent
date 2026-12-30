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
    point_xy: Tuple[float, float],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Divide uma viga existente em um ponto `(x, y)` via comando nativo `div`."""
    loc_v = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=[beam_name], elem_types=["viga"])
    if not loc_v["elementos"] or not loc_v["elementos"][0].get("pick_xy"):
        raise ValueError(f"Viga '{beam_name}' não localizada em '{floor_name}'.")
    v_pick = loc_v["elementos"][0]["pick_xy"]
    pt = [float(point_xy[0]), float(point_xy[1])]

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
        confirm_enter=True,
        end_esc=True,
    )
    return {"action": "divide_beam", "applied": True, "viga": beam_name, "ponto_divisao": pt, **res}


def set_structural_fixity(
    drv: EberickDriver,
    floor_name: str,
    elem_type: str,
    names: List[str],
    fixity: str = "rotular",
    apply: bool = False,
) -> Dict[str, Any]:
    """Aplica vinculação (rotular ou engastar) a vigas (`rotviga`/`engviga`) ou pilares (`rotpilar`/`engpilar`)."""
    et = elem_type.strip().lower()
    fx = fixity.strip().lower()
    cmd_tbl = {
        ("viga", "rotular"): "rotviga",
        ("viga", "engastar"): "engviga",
        ("pilar", "rotular"): "rotpilar",
        ("pilar", "engastar"): "engpilar",
    }
    key = ("viga" if et.startswith("viga") else "pilar" if et.startswith("pilar") else et, "rotular" if fx.startswith("rot") else "engastar" if fx.startswith("eng") else fx)
    if key not in cmd_tbl:
        raise ValueError(f"Combinação inválida ({elem_type}, {fixity}). Use viga|pilar + rotular|engastar.")

    loc = locate_elements_in_croqui(drv, floor_name=floor_name, names=names, elem_types=[key[0]])
    targets = [{"nome": el["nome"], "tipo": el["tipo"], "pick_xy": el["pick_xy"]} for el in loc["elementos"] if el.get("pick_xy")]
    return _execute_selection_cad_command(
        drv, floor_name, cmd_tbl[key], f"set_fixity_{key[0]}_{key[1]}", targets, confirm_enter=True, apply=apply
    )
