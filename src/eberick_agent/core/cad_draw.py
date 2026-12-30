# -*- coding: utf-8 -*-
"""
eberick_agent.core.cad_draw - Desenho 2D, cotas, textos, medição e ferramentas CAD de linha
(Estender, Ajustar, Offset, Cortar, Unir, Mover, Copiar, Rotacionar, Espelhar, Alinhar)
no croqui do AltoQi Eberick.

Todos os comandos que modificam o desenho operam em dry-run por padrão (`apply=False`) e exigem
`apply=True` (`--apply`). Apenas `measure_distance` (`medir`) é somente-leitura e executa direto!
"""
import re
from typing import Any, Dict, List, Optional, Tuple

import win32gui
import win32process

from eberick_agent.core.cad_editor import (
    _fmt_xy,
    _open_croqui_or_sublevel,
    locate_elements_in_croqui,
    run_cad_interactive,
    send_cad_input,
)
from eberick_agent.core.driver import EberickDriver, check_abort, get_win_text, safe_sleep


# ==============================================================================
# 1. MEDIÇÃO DE DISTÂNCIA / PERÍMETRO (`medir` - SOMENTE LEITURA!)
# ==============================================================================

def _read_medir_window(drv: EberickDriver) -> Optional[Dict[str, Any]]:
    """Lê a janela flutuante `OWL_Window` titulada 'Medir' exibida pelo Eberick."""
    found_text = None

    def _cb(h, _):
        nonlocal found_text
        if win32gui.IsWindowVisible(h):
            _, pid = win32process.GetWindowThreadProcessId(h)
            if pid == drv.pid and h != drv.main_hwnd:
                title = (win32gui.GetWindowText(h) or "").strip()
                if title.lower() == "medir":
                    def _ccb(ch, _2):
                        nonlocal found_text
                        if win32gui.GetClassName(ch) == "Static":
                            txt = get_win_text(ch)
                            if txt and ("dx" in txt.lower() or "parcial" in txt.lower()):
                                found_text = txt
                        return True
                    try:
                        win32gui.EnumChildWindows(h, _ccb, None)
                    except Exception:
                        pass
        return True

    win32gui.EnumWindows(_cb, None)
    if not found_text:
        return None

    parsed: Dict[str, Any] = {"raw": found_text.strip()}
    for line in found_text.splitlines():
        parts = [p.strip() for p in line.split("\t") if p.strip()]
        if len(parts) >= 2:
            k = parts[0].lower().replace("â", "a")
            try:
                parsed[k] = float(parts[1].replace(",", "."))
            except ValueError:
                parsed[k] = parts[1]
    return parsed


def measure_distance(
    drv: EberickDriver,
    points: List[Tuple[float, float]],
    floor_name: Optional[str] = None,
    sublevel: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executa o comando nativo `medir` entre 2 ou mais pontos `(x, y)` no croqui e lê a janela
    flutuante 'Medir' do Eberick, retornando `dx`, `dy`, `parcial`, `angulo` e `total` (cm / °)!
    (Operação 100% somente-leitura — não altera o modelo e cancela o comando ao final.)
    """
    if not points or len(points) < 2:
        raise ValueError("Informe pelo menos 2 pontos [(x1, y1), (x2, y2), ...] para medir.")

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel) if floor_name else None
    drv.cancel_all()

    r0 = send_cad_input(drv, "medir", cancel_before=False, wait_after=0.35)
    segments = []
    last_reading = None
    for idx, (x, y) in enumerate(points):
        r = send_cad_input(drv, _fmt_xy(x, y), cancel_before=False, wait_after=0.35)
        if idx >= 1:
            safe_sleep(0.15)
            reading = _read_medir_window(drv)
            if reading:
                last_reading = reading
                segments.append({
                    "de": [float(points[idx - 1][0]), float(points[idx - 1][1])],
                    "para": [float(x), float(y)],
                    **{k: v for k, v in reading.items() if k != "raw"},
                })

    drv.cancel_all()
    return {
        "action": "measure_distance",
        "native_command": "medir",
        "pavimento": floor_name,
        "active_tab": tab,
        "points": [[float(x), float(y)] for x, y in points],
        "medicao": last_reading,
        "segmentos": segments,
        "prompt_start": r0["prompt_after"],
    }


# ==============================================================================
# 2. DESENHO 2D E BARRAS (`linha`, `poligonal`, `retangulo`, `circulo`, `arco`, `barra`, `brigida`)
# ==============================================================================

def draw_geometry(
    drv: EberickDriver,
    floor_name: str,
    kind: str,
    points: List[Tuple[float, float]],
    radius: Optional[float] = None,
    width: float = 0.0,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Desenha geometria 2D ou barras de contorno/rígidas no croqui:
      - `kind='linha'`     : 2 ou mais pontos encadeados (`linha`)
      - `kind='poligonal'` : 2 ou mais vértices (`poligonal`)
      - `kind='retangulo'` : 2 vértices opostos (`retangulo`)
      - `kind='circulo'`   : 1 ponto centro + `radius` (ou 2 pontos: centro + ponto na circunferência) (`circulo`)
      - `kind='arco'`      : 3 pontos (centro, inicial, final) (`arco`)
      - `kind='barra'`     : barra de contorno (padrão `width=0` para bordo livre!) entre 2+ pontos (`barra`)
      - `kind='brigida'`   : barra rígida entre 2 pontos/nós (`brigida`)
    """
    k = kind.strip().lower().replace("í", "i").replace("â", "a")
    valid = {"linha", "poligonal", "retangulo", "circulo", "arco", "barra", "brigida"}
    if k not in valid:
        raise ValueError(f"kind inválido: '{kind}'. Use um de {sorted(valid)}.")
    if not points:
        raise ValueError(f"Informe os pontos para desenhar '{k}'.")

    steps: List[str] = []
    if k == "barra":
        if len(points) < 2:
            raise ValueError("'barra' exige pelo menos 2 pontos (nó inicial e final).")
        steps = [f"{float(width):g}"] + [_fmt_xy(x, y) for x, y in points]
    elif k == "circulo":
        if len(points) == 1 and radius is not None:
            cx, cy = points[0]
            steps = [_fmt_xy(cx, cy), f"{float(radius):g}"]
        elif len(points) >= 2:
            steps = [_fmt_xy(points[0][0], points[0][1]), _fmt_xy(points[1][0], points[1][1])]
        else:
            raise ValueError("'circulo' exige 1 ponto + radius OU 2 pontos (centro e ponto tangente).")
    elif k == "retangulo":
        if len(points) < 2:
            raise ValueError("'retangulo' exige 2 pontos (cantos opostos).")
        steps = [_fmt_xy(points[0][0], points[0][1]), _fmt_xy(points[1][0], points[1][1])]
    elif k == "arco":
        if len(points) < 3:
            raise ValueError("'arco' exige 3 pontos (centro, ponto inicial, ponto final).")
        steps = [_fmt_xy(x, y) for x, y in points[:3]]
    else:
        if len(points) < 2:
            raise ValueError(f"'{k}' exige pelo menos 2 pontos.")
        steps = [_fmt_xy(x, y) for x, y in points]

    if not apply:
        return {
            "action": f"draw_{k}",
            "native_command": k,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "steps": steps,
            "note": f"Dry-run: comando '{k}' pronto com {len(steps)} passo(s). Passe --apply para desenhar no Eberick.",
        }

    res = run_cad_interactive(
        drv,
        k,
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=(k in ("poligonal", "barra")),
        end_esc=True,
        wait_after=0.35,
    )
    popups = drv._confirm_followup_popups(0, accept_yes=True)
    return {
        "action": f"draw_{k}",
        "native_command": k,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "subnivel": sublevel,
        "confirmations": popups,
        **res,
    }


# ==============================================================================
# 3. TEXTOS (`texto`)
# ==============================================================================

def draw_text(
    drv: EberickDriver,
    floor_name: str,
    text: str,
    position_xy: Tuple[float, float],
    angle: float = 0.0,
    alignment: str = "início",
    layer: Optional[str] = None,
    opaque_bg: bool = False,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Insere um texto no croqui via comando nativo `texto`:
      - Preenche diálogo 'Texto' (`163` Texto, `165` Ângulo, `166` Alinhamento, `106` Nível, `164` Fundo opaco, `1` OK)
      - Envia a coordenada `position_xy` para o prompt 'Texto-Posição'.
    """
    if not text or not text.strip():
        raise ValueError("Informe o conteúdo de `text` para inserir no croqui.")

    al_map = {"inicio": "início", "início": "início", "centro": "centro", "fim": "fim"}
    al_lbl = al_map.get(alignment.strip().lower(), "início")
    pos = [float(position_xy[0]), float(position_xy[1])]

    if not apply:
        return {
            "action": "draw_text",
            "native_command": "texto",
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "texto": text,
            "posicao_cm": pos,
            "angulo": angle,
            "alinhamento": al_lbl,
            "nivel": layer,
            "fundo_opaco": opaque_bg,
            "note": "Dry-run: texto validado. Passe --apply para inserir no croqui.",
        }

    check_abort()
    tab = _open_croqui_or_sublevel(drv, floor_name, sublevel=sublevel)
    drv.cancel_all()

    r0 = send_cad_input(drv, "texto", cancel_before=False, wait_after=0.5, inspect_dialog=False)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError(f"Diálogo 'Texto' não abriu (prompt={r0['prompt_after']!r}).")
    dh = dlgs[0][0]
    drv.set_edit_value(dh, 163, text)
    drv.set_edit_value(dh, 165, f"{float(angle):g}")
    drv.select_combo_item(dh, 166, al_lbl)
    if layer:
        drv.select_combo_item(dh, 106, layer)
    drv.set_checkbox(dh, 164, bool(opaque_bg))
    drv.click_button(dh, 1)
    safe_sleep(0.45)

    p_after_ok = drv.get_prompt()
    r1 = send_cad_input(drv, _fmt_xy(pos[0], pos[1]), cancel_before=False, wait_after=0.35)
    drv.cancel_all()

    return {
        "action": "draw_text",
        "native_command": "texto",
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "active_tab": tab,
        "texto": text,
        "posicao_cm": pos,
        "prompt_after_ok": p_after_ok,
        "prompt_after_pos": r1["prompt_after"],
        "final_prompt": drv.get_prompt(),
    }


# ==============================================================================
# 4. COTAS (`cotahoriz`, `cotavert`, `cotaalin`, `lcota*`, `cotaforma*`)
# ==============================================================================

def draw_dimension(
    drv: EberickDriver,
    floor_name: str,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    position_xy: Tuple[float, float],
    orientation: str = "horizontal",
    mode: str = "cota",
    extra_points: Optional[List[Tuple[float, float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Insere cota no croqui:
      - `mode='cota'`  + `orientation='horizontal'|'vertical'|'alinhada'` -> `cotahoriz` / `cotavert` / `cotaalin`
      - `mode='linha'` + `orientation='horizontal'|'vertical'|'alinhada'` -> `lcotahoriz` / `lcotavert` / `lcotaalin`
      - `mode='forma'` + `orientation='horizontal'|'vertical'|'alinhada'` -> `cotaformahor` / `cotaformaver` / `cotaformaali`
    Fluxo: Ponto inicial (`p1`) -> Ponto final (`p2`) -> Posição (`position_xy`) [-> extra_points] -> ESC.
    """
    ori = orientation.strip().lower()[:3]
    md = mode.strip().lower()
    cmd_map = {
        ("cota", "hor"): "cotahoriz",
        ("cota", "ver"): "cotavert",
        ("cota", "ali"): "cotaalin",
        ("linha", "hor"): "lcotahoriz",
        ("linha", "ver"): "lcotavert",
        ("linha", "ali"): "lcotaalin",
        ("forma", "hor"): "cotaformahor",
        ("forma", "ver"): "cotaformaver",
        ("forma", "ali"): "cotaformaali",
    }
    cmd = cmd_map.get((md, ori))
    if not cmd:
        raise ValueError(f"Combinação inválida mode='{mode}' + orientation='{orientation}'. Use cota|linha|forma + horizontal|vertical|alinhada.")

    steps = [_fmt_xy(*p1), _fmt_xy(*p2), _fmt_xy(*position_xy)]
    for ep in extra_points or []:
        steps.append(_fmt_xy(*ep))

    if not apply:
        return {
            "action": "draw_dimension",
            "native_command": cmd,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "steps": steps,
            "note": f"Dry-run: cota '{cmd}' mapeada ({steps}). Passe --apply para inserir.",
        }

    res = run_cad_interactive(
        drv,
        cmd,
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=False,
        end_esc=True,
        wait_after=0.35,
    )
    return {
        "action": "draw_dimension",
        "native_command": cmd,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "subnivel": sublevel,
        **res,
    }


# ==============================================================================
# 5. FERRAMENTAS DE LINHA (`estender`, `ajustar`, `offset`, `cortar`, `unir`)
# ==============================================================================

def line_tool(
    drv: EberickDriver,
    floor_name: str,
    tool: str,
    ref_xy: Tuple[float, float],
    target_points: Optional[List[Tuple[float, float]]] = None,
    side_xy: Optional[Tuple[float, float]] = None,
    distance: Optional[float] = None,
    p1_xy: Optional[Tuple[float, float]] = None,
    p2_xy: Optional[Tuple[float, float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Executa ferramentas CAD de edição de linhas:
      - `tool='estender'` (`estender`): estende linha(s) em `target_points` até fronteira `ref_xy`
      - `tool='ajustar'`  (`ajustar`) : corta (trim) linha(s) em `target_points` mantendo o lado clicado até `ref_xy`
      - `tool='offset'`   (`offset`)  : cria cópia paralela do elemento em `ref_xy`, para o lado `side_xy`, à distância `distance` cm
      - `tool='cortar'`   (`cortar`)  : corta elemento em `ref_xy` entre `p1_xy` e `p2_xy` (ou divide em `p1_xy` se `p2_xy=None`)
      - `tool='unir'`     (`unir`)    : une (fillet 0) a linha em `ref_xy` com a linha em `target_points[0]`
    """
    tl = tool.strip().lower()
    valid = {"estender", "ajustar", "offset", "cortar", "unir"}
    if tl not in valid:
        raise ValueError(f"tool inválido: '{tool}'. Use um de {sorted(valid)}.")

    steps: List[str] = []
    confirm_enter = False
    if tl in ("estender", "ajustar"):
        if not target_points:
            raise ValueError(f"'{tl}' exige `target_points` (pelo menos 1 ponto sobre a linha a {tl}).")
        steps = [_fmt_xy(*ref_xy)] + [_fmt_xy(*pt) for pt in target_points]
    elif tl == "offset":
        if side_xy is None or distance is None:
            raise ValueError("'offset' exige `side_xy` (ponto indicando o lado) e `distance` (em cm).")
        steps = [_fmt_xy(*ref_xy), _fmt_xy(*side_xy), f"{float(distance):g}"]
    elif tl == "cortar":
        if p1_xy is None:
            raise ValueError("'cortar' exige `p1_xy` (primeiro ponto de corte) e opcionalmente `p2_xy`.")
        steps = [_fmt_xy(*ref_xy), _fmt_xy(*p1_xy)]
        if p2_xy is not None:
            steps.append(_fmt_xy(*p2_xy))
        else:
            confirm_enter = True  # <Enter> divide a linha no ponto p1_xy!
    elif tl == "unir":
        if not target_points:
            raise ValueError("'unir' exige `target_points[0]` (segunda linha a unir).")
        steps = [_fmt_xy(*ref_xy), _fmt_xy(*target_points[0])]

    if not apply:
        return {
            "action": f"line_tool_{tl}",
            "native_command": tl,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "steps": steps,
            "note": f"Dry-run: ferramenta '{tl}' pronta com passos {steps}. Passe --apply para executar.",
        }

    res = run_cad_interactive(
        drv,
        tl,
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=confirm_enter,
        end_esc=True,
        wait_after=0.35,
    )
    return {
        "action": f"line_tool_{tl}",
        "native_command": tl,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "subnivel": sublevel,
        **res,
    }


# ==============================================================================
# 6. TRANSFORMAÇÕES CAD (`mover`, `copiar`, `rotacionar`, `espelhar`, `alinhoriz`, `alinvert`)
# ==============================================================================

def transform_elements(
    drv: EberickDriver,
    floor_name: str,
    action: str,
    select_points: Optional[List[Tuple[float, float]]] = None,
    names: Optional[List[str]] = None,
    base_xy: Optional[Tuple[float, float]] = None,
    dest_xy: Optional[Tuple[float, float]] = None,
    angle: Optional[float] = None,
    delete_original: bool = False,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Aplica transformações CAD sobre elementos (por nome ou coordenada):
      - `action='mover'`      : seleciona elementos -> Enter -> `base_xy` -> `dest_xy`
      - `action='copiar'`     : seleciona elementos -> Enter -> `base_xy` -> `dest_xy`
      - `action='rotacionar'` : seleciona elementos -> Enter -> `base_xy` (pivô) -> `angle` (graus)
      - `action='espelhar'`   : seleciona elementos -> Enter -> `base_xy` (1º pt eixo) -> `dest_xy` (2º pt eixo) -> popup apagar originais
      - `action='alinhoriz'`  : seleciona elementos -> Enter -> `base_xy` (ponto referência Y)
      - `action='alinvert'`   : seleciona elementos -> Enter -> `base_xy` (ponto referência X)
    """
    act = action.strip().lower()
    valid = {"mover", "copiar", "rotacionar", "espelhar", "alinhoriz", "alinvert"}
    if act not in valid:
        raise ValueError(f"action inválida: '{action}'. Use um de {sorted(valid)}.")

    pts: List[List[float]] = [[float(x), float(y)] for x, y in (select_points or [])]
    if names:
        loc = locate_elements_in_croqui(drv, floor_name=floor_name, sublevel=sublevel, names=names)
        for el in loc["elementos"]:
            if el.get("pick_xy"):
                pts.append(el["pick_xy"])
    if not pts:
        raise ValueError(f"Informe `select_points` ou `names` para '{act}'.")
    if base_xy is None:
        raise ValueError(f"'{act}' exige `base_xy` (ponto base / referência / eixo 1).")

    tail_steps: List[str] = [_fmt_xy(*base_xy)]
    if act in ("mover", "copiar", "espelhar"):
        if dest_xy is None:
            raise ValueError(f"'{act}' exige `dest_xy`.")
        tail_steps.append(_fmt_xy(*dest_xy))
    elif act == "rotacionar":
        if angle is None:
            raise ValueError("'rotacionar' exige `angle` (em graus).")
        tail_steps.append(f"{float(angle):g}")

    if not apply:
        return {
            "action": f"transform_{act}",
            "native_command": act,
            "mode": "dry-run",
            "applied": False,
            "pavimento": floor_name,
            "subnivel": sublevel,
            "pontos_selecao": pts,
            "passos_transformacao": tail_steps,
            "note": f"Dry-run: '{act}' pronto para {len(pts)} elemento(s). Passe --apply para executar.",
        }

    steps = [_fmt_xy(p[0], p[1]) for p in pts] + [""] + tail_steps
    res = run_cad_interactive(
        drv,
        act,
        steps=steps,
        floor_name=floor_name,
        sublevel=sublevel,
        cancel_before=True,
        confirm_enter=False,
        end_esc=False,
        wait_after=0.35,
    )
    popups = drv._confirm_followup_popups(0, accept_yes=bool(delete_original) if act == "espelhar" else True)
    drv.cancel_all()
    return {
        "action": f"transform_{act}",
        "native_command": act,
        "mode": "applied",
        "applied": True,
        "pavimento": floor_name,
        "subnivel": sublevel,
        "confirmations": popups,
        **res,
    }

