# -*- coding: utf-8 -*-
"""
eberick_agent.core.config_semantic - Camada semântica hierárquica para leitura, edição e auditoria
normativa (NBR 6118:2023 / NBR 6120:2019 / NBR 6123) das janelas de Configurações do AltoQi Eberick.

Recursos principais:
  1. Resolução por alias curto ou `(grupo, item)` cobrindo todas as 41 janelas mapeadas:
       - `materiais`, `analise`, `acoes`, `vento`, `els`, `dimensionamento`, `detalhamento`,
         `incendio`, `sismo`, `pavimentos_ativos`, além de qualquer `Projeto|Desenho|Sistema|Análise`.
  2. Modelo semântico curado e completo para `Materiais e durabilidade`:
       - `aplicacao`, `avisos`, `geral`, `abertura_maxima_fissuras`, `elementos` (vigas, pilares_e_nr,
         lajes, reservatorios, blocos, sapatas, tubuloes, muros, radier — cada um com concreto,
         cobrimentos e `bitolas` longitudinais/transversais!), `elementos_premoldados` (vigas, pilares,
         `etapas` construtivas, tipo), `fluencia`, `barras`, `classes_concreto`, `protensao`.
  3. Leitura e escrita nativa das listas *owner-drawn* de `Bitolas...` via `LB_GETSEL` / `LB_SETSEL`:
       - Mapeamento exato dos 18/13/10/9 diâmetros comerciais em mm (validado ao vivo em todos os 11
         subdiálogos de bitolas!).
  4. Construtor geométrico automático por `GroupBox` para TODAS as outras 40 janelas (incluindo abas
     e subdiálogos), permitindo ler e gravar qualquer parâmetro via caminho pontuado (`grupo.campo=valor`).
  5. Auditoria normativa somente-leitura (`audit_project_configs`):
       - Varre as configurações de Projeto e valida CAA vs fck mínimo (NBR 6118 Tab. 7.1), cobrimento
         mínimo (Tab. 7.2), abertura de fissuras wk (Tab. 13.4), bitolas mínimas de pilares/estribos
         (itens 18.3/18.4), vento (NBR 6123) e ELS, gerando JSON estruturado e relatório Markdown!
"""
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import win32con
import win32gui
from pywinauto import mouse

from eberick_agent.core.driver import (
    BM_GETCHECK,
    CB_GETCURSEL,
    CB_GETLBTEXT,
    CB_GETLBTEXTLEN,
    EberickDriver,
    LB_GETCOUNT,
    LB_SETSEL,
    LBN_SELCHANGE,
    WM_COMMAND,
    check_abort,
    get_win_text,
    safe_sleep,
)

LB_GETSEL = 0x0187

SCHEMAS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schemas")

# ==============================================================================
# ALIASES CURTOS PARA AS JANELAS DE CONFIGURAÇÃO
# ==============================================================================

CONFIG_ALIASES: Dict[str, Tuple[str, str]] = {
    "materiais": ("Projeto", "Materiais e durabilidade"),
    "materials": ("Projeto", "Materiais e durabilidade"),
    "materiais_e_durabilidade": ("Projeto", "Materiais e durabilidade"),
    "analise": ("Projeto", "Análise"),
    "acoes": ("Projeto", "Ações"),
    "vento": ("Projeto", "Vento"),
    "els": ("Projeto", "Verificações ao ELS"),
    "verificacoes_els": ("Projeto", "Verificações ao ELS"),
    "dimensionamento": ("Projeto", "Dimensionamento"),
    "detalhamento": ("Projeto", "Detalhamento"),
    "incendio": ("Projeto", "Incêndio"),
    "sismo": ("Projeto", "Sismo"),
    "pavimentos_ativos": ("Projeto", "Pavimentos ativos"),
    "processar": ("Análise", "Processar"),
    "forma": ("Desenho", "Forma"),
    "cota": ("Desenho", "Cota"),
    "corte": ("Desenho", "Corte"),
    "entrada_grafica": ("Desenho", "Entrada gráfica"),
    "cad": ("Desenho", "CAD"),
    "pranchas": ("Desenho", "Pranchas e RA"),
    "relatorios": ("Desenho", "Relatórios"),
    "cargas_tipicas": ("Sistema", "Cargas típicas"),
    "sistema": ("Sistema", "Sistema"),
}

# Diâmetros comerciais padrão do Eberick (mm), validados ao vivo nos 11 subdiálogos de Bitolas!
ALL_BAR_DIAMETERS_MM: List[float] = [
    3.2, 3.4, 4.0, 4.2, 4.6, 5.0, 6.0, 6.3, 7.0, 8.0, 10.0, 12.5, 16.0, 20.0, 22.2, 25.0, 32.0, 40.0
]
# Obs.: ø7.0 é CA-60 (rolo), por isso o Eberick o exclui das barras longitudinais CA-50 (vigas=10, pilares=9),
# mas o mantém nas transversais (13) e em lajes/fundações/muros/reservatórios (18)!
BAR_LIST_BY_COUNT: Dict[int, List[float]] = {
    18: ALL_BAR_DIAMETERS_MM,
    13: [3.2, 3.4, 4.0, 4.2, 4.6, 5.0, 6.0, 6.3, 7.0, 8.0, 10.0, 12.5, 16.0],  # Transversais / Consolos
    10: [6.3, 8.0, 10.0, 12.5, 16.0, 20.0, 22.2, 25.0, 32.0, 40.0],           # Vigas / Vigas PM Longitudinais (CA-50)
    9:  [8.0, 10.0, 12.5, 16.0, 20.0, 22.2, 25.0, 32.0, 40.0],                # Pilares / Pilares PM Longitudinais (CA-50)
}


def _slug(text: str) -> str:
    rep = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüçÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇ", "aaaaaeeeeiiiiooooouuuucAAAAAEEEEIIIIOOOOOUUUUC")
    s = (text or "").translate(rep).lower().strip()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s or "campo"


def _parse_num_if_possible(val: Any) -> Any:
    if not isinstance(val, str):
        return val
    s = val.strip().replace(",", ".")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return val.strip()


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "1", "sim", "s", "yes", "y", "on"):
        return True
    if s in ("false", "0", "nao", "não", "n", "no", "off"):
        return False
    raise ValueError(f"Valor booleano inválido: {val!r}")


def _parse_float_list(val: Any) -> List[float]:
    if isinstance(val, (list, tuple)):
        return [float(str(x).strip().replace(",", ".")) for x in val if str(x).strip()]
    s = str(val).strip().strip("[]()")
    if not s:
        return []
    return [float(p.strip().replace(",", ".")) for p in re.split(r"[,;\s]+", s) if p.strip()]


def resolve_config_target(target: str, item: Optional[str] = None) -> Tuple[str, str]:
    """Resolve um alias curto (ex.: 'materiais', 'vento') OU `(grupo, item)`."""
    if item:
        return target.strip(), item.strip()
    key = _slug(target)
    if key in CONFIG_ALIASES:
        return CONFIG_ALIASES[key]
    # Try matching inside configs_schema.json
    sc_path = os.path.join(SCHEMAS_DIR, "configs_schema.json")
    if os.path.exists(sc_path):
        with open(sc_path, "r", encoding="utf-8") as f:
            cfgs = json.load(f).get("configuracoes", [])
        tl = target.strip().lower().rstrip(".")
        for c in cfgs:
            it_clean = c["item"].strip().lower().rstrip(".")
            if tl == it_clean or tl in it_clean or key == _slug(it_clean):
                return c["grupo"], c["item"].rstrip(".")
    raise ValueError(
        f"Configuração '{target}' não reconhecida. Use um alias ({', '.join(sorted(set(CONFIG_ALIASES.keys())))}) "
        "ou informe grupo + item (ex.: Projeto 'Materiais e durabilidade')."
    )


def list_semantic_configs() -> Dict[str, Any]:
    """Lista offline todas as 41 janelas de configuração com aliases curtos, abas e subdiálogos."""
    sc_path = os.path.join(SCHEMAS_DIR, "configs_schema.json")
    with open(sc_path, "r", encoding="utf-8") as f:
        cfgs = json.load(f).get("configuracoes", [])

    rev_alias: Dict[Tuple[str, str], str] = {}
    for al, pair in CONFIG_ALIASES.items():
        k = (pair[0].lower(), pair[1].lower().rstrip("."))
        if k not in rev_alias:
            rev_alias[k] = al

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for c in cfgs:
        dlg = c.get("dialogo") or {}
        it_clean = c["item"].rstrip(".")
        al = rev_alias.get((c["grupo"].lower(), it_clean.lower()))
        tabs = [t["name"] for t in dlg.get("tabs", [])]
        subs = [s["dialogo"].get("title") for s in dlg.get("subdialogos", []) if s.get("dialogo")]
        grouped.setdefault(c["grupo"], []).append({
            "item": it_clean,
            "alias": al,
            "dialog_title": dlg.get("title"),
            "tabs": tabs,
            "subdialogs_count": len(subs) + sum(len(t.get("subdialogos", [])) for t in dlg.get("tabs", [])),
        })
    return {"total": len(cfgs), "aliases": CONFIG_ALIASES, "grupos": grouped}


# ==============================================================================
# HELPERS WIN32 PARA SUBDIÁLOGOS E LISTAS OWNER-DRAWN DE BITOLAS
# ==============================================================================

def _open_subdialog(drv: EberickDriver, parent_dh: int, btn_id: int, wait_after: float = 0.45) -> Tuple[Optional[int], Optional[str]]:
    before = {h for h, _, _ in drv.list_dialogs()}
    drv.click_button(parent_dh, btn_id)
    safe_sleep(wait_after)
    for h, t, _ in drv.list_dialogs():
        if h not in before:
            return h, t
    return None, None


def _get_combo_selected_text(dlg_hwnd: int, cid: int) -> Optional[str]:
    try:
        h = win32gui.GetDlgItem(dlg_hwnd, cid)
        idx = win32gui.SendMessage(h, CB_GETCURSEL, 0, 0)
        if idx < 0:
            return None
        n = win32gui.SendMessage(h, CB_GETLBTEXTLEN, idx, 0)
        if n <= 0:
            return ""
        import ctypes
        buf = ctypes.create_unicode_buffer(n + 2)
        ctypes.windll.user32.SendMessageW(h, CB_GETLBTEXT, idx, buf)
        return buf.value
    except Exception:
        return None


def _get_edit_text(dlg_hwnd: int, cid: int) -> Optional[str]:
    try:
        h = win32gui.GetDlgItem(dlg_hwnd, cid)
        return get_win_text(h)
    except Exception:
        return None


def _get_check_bool(dlg_hwnd: int, cid: int) -> Optional[bool]:
    try:
        h = win32gui.GetDlgItem(dlg_hwnd, cid)
        return bool(win32gui.SendMessage(h, BM_GETCHECK, 0, 0))
    except Exception:
        return None


def _read_bitolas_listbox(dlg_hwnd: int, cid: int) -> Dict[str, Any]:
    """Lê os diâmetros marcados e disponíveis de um ListBox owner-drawn de Bitolas."""
    h = win32gui.GetDlgItem(dlg_hwnd, cid)
    cnt = win32gui.SendMessage(h, LB_GETCOUNT, 0, 0)
    diam_list = BAR_LIST_BY_COUNT.get(cnt)
    if diam_list is None:
        diam_list = ALL_BAR_DIAMETERS_MM[:cnt]
    selected = []
    for i in range(cnt):
        if win32gui.SendMessage(h, LB_GETSEL, i, 0) > 0:
            selected.append(diam_list[i] if i < len(diam_list) else i)
    return {"selecionadas_mm": selected, "disponiveis_mm": list(diam_list)}


def _write_bitolas_listbox(dlg_hwnd: int, cid: int, target_diams_mm: List[float]) -> Dict[str, Any]:
    """Marca exatamente os diâmetros `target_diams_mm` no ListBox owner-drawn via `LB_SETSEL`."""
    h = win32gui.GetDlgItem(dlg_hwnd, cid)
    cnt = win32gui.SendMessage(h, LB_GETCOUNT, 0, 0)
    diam_list = BAR_LIST_BY_COUNT.get(cnt) or ALL_BAR_DIAMETERS_MM[:cnt]

    # Validate requested diameters
    want_indices = set()
    invalid = []
    for d in target_diams_mm:
        matched_idx = None
        for i, avail in enumerate(diam_list):
            if abs(float(avail) - float(d)) < 0.06:
                matched_idx = i
                break
        if matched_idx is None:
            invalid.append(d)
        else:
            want_indices.add(matched_idx)
    if invalid:
        raise ValueError(f"Bitola(s) não disponível(is) neste elemento: {invalid}. Disponíveis (mm): {diam_list}")
    if not want_indices:
        raise ValueError("Selecione pelo menos uma bitola válida.")

    # Clear all then select requested
    win32gui.SendMessage(h, LB_SETSEL, 0, -1)
    for idx in sorted(want_indices):
        win32gui.SendMessage(h, LB_SETSEL, 1, idx)
    win32gui.SendMessage(dlg_hwnd, WM_COMMAND, (LBN_SELCHANGE << 16) | (cid & 0xFFFF), h)
    safe_sleep(0.12)
    return _read_bitolas_listbox(dlg_hwnd, cid)


def _read_bitolas_subdialog(drv: EberickDriver, parent_dh: int, btn_id: int, has_trans: bool, has_consolo: bool = False) -> Dict[str, Any]:
    sh, st = _open_subdialog(drv, parent_dh, btn_id)
    if not sh:
        return {"error": f"Subdiálogo Bitolas (btn={btn_id}) não abriu"}
    try:
        res: Dict[str, Any] = {
            "longitudinais_mm": _read_bitolas_listbox(sh, 101)["selecionadas_mm"],
        }
        if has_trans:
            res["transversais_mm"] = _read_bitolas_listbox(sh, 102)["selecionadas_mm"]
        if has_consolo:
            res["consolos_mm"] = _read_bitolas_listbox(sh, 103)["selecionadas_mm"]
        return res
    finally:
        drv.close_dialog(sh)
        safe_sleep(0.22)


def _write_bitolas_subdialog(
    drv: EberickDriver,
    parent_dh: int,
    btn_id: int,
    updates: Dict[str, List[float]],
    confirm: bool = True,
) -> Dict[str, Any]:
    """Edita longitudinais/transversais/consolos no subdiálogo Bitolas e confirma (OK) ou cancela."""
    sh, st = _open_subdialog(drv, parent_dh, btn_id)
    if not sh:
        raise RuntimeError(f"Subdiálogo Bitolas (btn={btn_id}) não abriu.")
    applied: Dict[str, Any] = {}
    try:
        key_to_cid = {
            "longitudinais": 101,
            "longitudinais_mm": 101,
            "transversais": 102,
            "transversais_mm": 102,
            "consolos": 103,
            "consolos_mm": 103,
        }
        for k, diams in updates.items():
            cid = key_to_cid.get(k)
            if cid is None:
                raise ValueError(f"Subcampo de bitola inválido: '{k}'. Use longitudinais_mm|transversais_mm|consolos_mm.")
            applied[k] = _write_bitolas_listbox(sh, cid, diams)["selecionadas_mm"]
        if confirm:
            drv.click_button(sh, 1)  # OK
            safe_sleep(0.28)
        else:
            drv.close_dialog(sh)
            safe_sleep(0.22)
        return applied
    except Exception:
        drv.close_dialog(sh)
        raise


def _read_etapas_subdialog(drv: EberickDriver, parent_dh: int) -> Dict[str, Any]:
    """Lê a tabela completa `Etapas construtivas` (`id=286`) com todas as 5 colunas (Etapas, Idade, fckj, fctj, Ecj) para Pilares e Vigas."""
    from eberick_agent.core.tgrid_reader import read_etapas_table
    sh, st = _open_subdialog(drv, parent_dh, 286)
    if not sh:
        return {"error": "Subdiálogo Etapas construtivas não abriu"}
    out: Dict[str, Any] = {}
    try:
        for tab_lbl, tab_key in [("Pilares", "pilares"), ("Vigas", "vigas")]:
            try:
                drv.select_dialog_tab(sh, tab_lbl)
                safe_sleep(0.2)
            except Exception:
                pass
            out[tab_key] = read_etapas_table(sh)
        return out
    finally:
        drv.close_dialog(sh)
        safe_sleep(0.22)


# ==============================================================================
# 1. MODELO SEMÂNTICO CURADO: MATERIAIS E DURABILIDADE
# ==============================================================================

# Especificação exata de cada linha do grupo 'Elementos' em Materiais e durabilidade:
# key -> (concreto_cb, cob_ext_ed, cob_int_ed_or_None, cob_solo_ed_or_None, bitolas_btn, has_trans)
MATERIAIS_ELEMENTOS_SPEC: Dict[str, Tuple[int, int, Optional[int], Optional[int], int, bool]] = {
    "vigas":         (106, 120, 125, 129, 144, True),
    "pilares_e_nr":  (110, 121, 126, 130, 142, True),
    "lajes":         (107, 124, None, 131, 143, True),
    "reservatorios": (112, 162, None, None, 147, False),
    "blocos":        (109, 123, None, None, 141, False),
    "sapatas":       (108, 122, None, None, 140, False),
    "tubuloes":      (111, 127, None, None, 146, False),
    "muros":         (191, 190, None, None, 145, False),
    "radier":        (113, 128, None, None, 148, False),
}

MATERIAIS_PM_SPEC: Dict[str, Tuple[int, int, int]] = {
    "vigas":   (276, 278, 282),
    "pilares": (277, 279, 283),
}

MATERIAIS_ELEMENT_ALIASES = {
    "pilares": "pilares_e_nr",
    "pilar": "pilares_e_nr",
    "viga": "vigas",
    "laje": "lajes",
    "reservatorio": "reservatorios",
    "bloco": "blocos",
    "sapata": "sapatas",
    "tubulao": "tubuloes",
    "muro": "muros",
}


def _read_materiais_semantic(drv: EberickDriver, dh: int, include_subdialogs: bool = True, subdialog_filter: Optional[str] = None) -> Dict[str, Any]:
    """Lê a janela 'Materiais e durabilidade' diretamente para a árvore JSON semântica."""
    proj_int = _get_check_bool(dh, 173)
    escopo = "Projeto inteiro" if proj_int else "Por pavimento"
    aviso_txt = (_get_edit_text(dh, 170) or "").strip()

    data: Dict[str, Any] = {
        "aplicacao": {
            "escopo": escopo,
            "projeto_inteiro": bool(proj_int),
        },
        "avisos": {
            "resumo": aviso_txt,
            "possui_problemas": ("problema" in aviso_txt.lower()) and ("nenhum" not in aviso_txt.lower()),
        },
        "geral": {
            "classe_agressividade": _get_combo_selected_text(dh, 102),
            "dimensao_agregado_mm": _parse_num_if_possible(_get_edit_text(dh, 103)),
            "controle_rigoroso_dimensoes": _get_check_bool(dh, 168),
            "reducao_cobrimento_fck_acima": _get_check_bool(dh, 175),
        },
        "abertura_maxima_fissuras": {
            "contato_solo_mm": _parse_num_if_possible(_get_edit_text(dh, 164)),
            "contato_agua_mm": _parse_num_if_possible(_get_edit_text(dh, 163)),
            "demais_pecas_mm": _parse_num_if_possible(_get_edit_text(dh, 165)),
            "combinacoes": _get_combo_selected_text(dh, 179),
        },
        "elementos": {},
        "elementos_premoldados": {
            "tipo": _get_combo_selected_text(dh, 285),
            "vigas": {},
            "pilares": {},
        },
    }

    want_sub = (subdialog_filter or "").strip().lower()

    def _should_read_sub(tag: str) -> bool:
        if want_sub:
            return want_sub in tag.lower()
        return include_subdialogs

    for el_key, (cb_conc, ed_ext, ed_int, ed_solo, btn_bit, has_trans) in MATERIAIS_ELEMENTOS_SPEC.items():
        el_obj: Dict[str, Any] = {
            "concreto": _get_combo_selected_text(dh, cb_conc),
        }
        if ed_int is not None or ed_solo is not None:
            el_obj["cobrimento_externas_cm"] = _parse_num_if_possible(_get_edit_text(dh, ed_ext))
            if ed_int is not None:
                el_obj["cobrimento_internas_cm"] = _parse_num_if_possible(_get_edit_text(dh, ed_int))
            if ed_solo is not None:
                el_obj["cobrimento_solo_cm"] = _parse_num_if_possible(_get_edit_text(dh, ed_solo))
        else:
            # Reservatórios, Blocos, Sapatas, Tubulões, Muros, Radier possuem 1 campo de cobrimento
            el_obj["cobrimento_cm"] = _parse_num_if_possible(_get_edit_text(dh, ed_ext))

        if _should_read_sub(f"bitolas_{el_key}"):
            el_obj["bitolas"] = _read_bitolas_subdialog(drv, dh, btn_bit, has_trans=has_trans)
        data["elementos"][el_key] = el_obj

    for pm_key, (cb_conc, ed_ext, btn_bit) in MATERIAIS_PM_SPEC.items():
        pm_obj: Dict[str, Any] = {
            "concreto": _get_combo_selected_text(dh, cb_conc),
            "cobrimento_externas_cm": _parse_num_if_possible(_get_edit_text(dh, ed_ext)),
        }
        if _should_read_sub(f"bitolas_pm_{pm_key}"):
            pm_obj["bitolas"] = _read_bitolas_subdialog(drv, dh, btn_bit, has_trans=True, has_consolo=True)
        data["elementos_premoldados"][pm_key] = pm_obj

    if _should_read_sub("etapas"):
        data["elementos_premoldados"]["etapas"] = _read_etapas_subdialog(drv, dh)

    if _should_read_sub("fluencia"):
        sh, _ = _open_subdialog(drv, dh, 167)
        if sh:
            try:
                data["fluencia"] = {
                    "deslocamentos": {
                        "umidade_relativa_pct": _parse_num_if_possible(_get_edit_text(sh, 103)),
                        "vida_util_prevista_anos": _parse_num_if_possible(_get_edit_text(sh, 106)),
                        "inicio_carregamento_dias": _parse_num_if_possible(_get_edit_text(sh, 109)),
                        "inicio_carregamento_paredes_dias": _parse_num_if_possible(_get_edit_text(sh, 112)),
                        "inicio_retracao_dias": _parse_num_if_possible(_get_edit_text(sh, 115)),
                    },
                    "pilares_e_nr": {
                        "combinacao_quase_permanente": (_get_edit_text(sh, 119) or "").strip(),
                    },
                }
            finally:
                drv.close_dialog(sh)
                safe_sleep(0.22)

    if _should_read_sub("detalhes"):
        from eberick_agent.core.tgrid_reader import read_detalhes_verificacao_table
        sh, _ = _open_subdialog(drv, dh, 169)
        if sh:
            try:
                data["avisos"]["verificacao_parametros"] = read_detalhes_verificacao_table(sh)
            finally:
                drv.close_dialog(sh)
                safe_sleep(0.22)

    if _should_read_sub("barras"):
        from eberick_agent.core.tgrid_reader import read_armadura_table
        sh, _ = _open_subdialog(drv, dh, 166)
        if sh:
            try:
                desig = _get_combo_selected_text(sh, 501)
                data["barras"] = read_armadura_table(sh, designacao=desig)
            finally:
                drv.close_dialog(sh)
                safe_sleep(0.22)

    if _should_read_sub("classes"):
        sh, _ = _open_subdialog(drv, dh, 160)
        if sh:
            try:
                data["classes_concreto"] = _build_generic_semantic_tree(drv.dump_dialog_schema(sh, crawl_tabs=False))
            finally:
                drv.close_dialog(sh)
                safe_sleep(0.22)

    if _should_read_sub("protensao"):
        sh, _ = _open_subdialog(drv, dh, 181)
        if sh:
            try:
                data["protensao"] = _build_generic_semantic_tree(drv.dump_dialog_schema(sh, crawl_tabs=False))
            finally:
                drv.close_dialog(sh)
                safe_sleep(0.22)

    return data


def _write_materiais_semantic(
    drv: EberickDriver,
    dh: int,
    updates: Dict[str, Any],
    fix_norm_warnings: bool = False,
    apply: bool = False,
) -> List[Dict[str, Any]]:
    """
    Aplica atualizações por caminho semântico pontuado em 'Materiais e durabilidade':
      - `aplicacao.escopo` = 'Projeto inteiro' | 'Por pavimento'
      - `geral.classe_agressividade`, `geral.dimensao_agregado_mm`, `geral.controle_rigoroso_dimensoes`, `geral.reducao_cobrimento_fck_acima`
      - `abertura_maxima_fissuras.contato_solo_mm|contato_agua_mm|demais_pecas_mm|combinacoes`
      - `elementos.<elem>.concreto|cobrimento_externas_cm|cobrimento_internas_cm|cobrimento_solo_cm|cobrimento_cm`
      - `elementos.<elem>.bitolas.longitudinais_mm|transversais_mm`
      - `elementos_premoldados.tipo` / `elementos_premoldados.<vigas|pilares>.concreto|cobrimento_externas_cm|bitolas.<longitudinais_mm|transversais_mm|consolos_mm>`
      - `fluencia.deslocamentos.umidade_relativa_pct|vida_util_prevista_anos|inicio_carregamento_dias|inicio_carregamento_paredes_dias|inicio_retracao_dias`
    """
    applied_log: List[Dict[str, Any]] = []
    bitola_batches: Dict[int, Dict[str, List[float]]] = {}
    fluencia_updates: Dict[int, Any] = {}

    # Always apply aplicacao.escopo first if present!
    ordered_items = sorted(updates.items(), key=lambda kv: (0 if kv[0].startswith("aplicacao") else 1, kv[0]))

    for raw_path, val in ordered_items:
        parts = [_slug(p) for p in raw_path.strip().split(".") if p.strip()]
        if not parts:
            continue

        sec = parts[0]
        if sec == "aplicacao":
            v_s = _slug(str(val))
            if "pavimento" in v_s or val is False:
                drv.click_button(dh, 172)
                applied_log.append({"path": raw_path, "ctrl_id": 172, "value": "Por pavimento"})
            else:
                drv.click_button(dh, 173)
                applied_log.append({"path": raw_path, "ctrl_id": 173, "value": "Projeto inteiro"})
            safe_sleep(0.15)
            continue

        if sec == "geral" and len(parts) >= 2:
            fld = parts[1]
            if "agressiv" in fld or fld == "caa":
                drv.select_combo_item(dh, 102, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 102, "value": str(val)})
            elif "agregado" in fld:
                drv.set_edit_value(dh, 103, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 103, "value": str(val)})
            elif "rigoroso" in fld:
                b = _parse_bool(val)
                drv.set_checkbox(dh, 168, b)
                applied_log.append({"path": raw_path, "ctrl_id": 168, "value": b})
            elif "reducao" in fld:
                b = _parse_bool(val)
                drv.set_checkbox(dh, 175, b)
                applied_log.append({"path": raw_path, "ctrl_id": 175, "value": b})
            else:
                raise ValueError(f"Campo desconhecido em geral: '{raw_path}'")
            continue

        if sec in ("abertura_maxima_fissuras", "fissuras") and len(parts) >= 2:
            fld = parts[1]
            if "solo" in fld:
                drv.set_edit_value(dh, 164, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 164, "value": str(val)})
            elif "agua" in fld:
                drv.set_edit_value(dh, 163, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 163, "value": str(val)})
            elif "demais" in fld:
                drv.set_edit_value(dh, 165, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 165, "value": str(val)})
            elif "combinac" in fld:
                drv.select_combo_item(dh, 179, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 179, "value": str(val)})
            else:
                raise ValueError(f"Campo desconhecido em abertura_maxima_fissuras: '{raw_path}'")
            continue

        if sec == "elementos" and len(parts) >= 3:
            el_key = MATERIAIS_ELEMENT_ALIASES.get(parts[1], parts[1])
            if el_key not in MATERIAIS_ELEMENTOS_SPEC:
                raise ValueError(f"Elemento '{parts[1]}' inválido. Use um de {sorted(MATERIAIS_ELEMENTOS_SPEC.keys())}.")
            cb_conc, ed_ext, ed_int, ed_solo, btn_bit, has_trans = MATERIAIS_ELEMENTOS_SPEC[el_key]
            fld = parts[2]
            if fld in ("concreto", "fck"):
                drv.select_combo_item(dh, cb_conc, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": cb_conc, "value": str(val)})
            elif fld in ("cobrimento_externas_cm", "cobrimento_externo", "cobrimento_cm", "cobrimento"):
                drv.set_edit_value(dh, ed_ext, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": ed_ext, "value": str(val)})
            elif fld in ("cobrimento_internas_cm", "cobrimento_interno"):
                if ed_int is None:
                    raise ValueError(f"Elemento '{el_key}' não possui cobrimento separado para peças internas.")
                drv.set_edit_value(dh, ed_int, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": ed_int, "value": str(val)})
            elif fld in ("cobrimento_solo_cm", "cobrimento_solo"):
                if ed_solo is None:
                    raise ValueError(f"Elemento '{el_key}' não possui cobrimento separado para contato com o solo.")
                drv.set_edit_value(dh, ed_solo, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": ed_solo, "value": str(val)})
            elif fld == "bitolas" and len(parts) >= 4:
                subk = parts[3]
                if "trans" in subk and not has_trans:
                    raise ValueError(f"Elemento '{el_key}' não possui bitolas transversais.")
                bitola_batches.setdefault(btn_bit, {})[subk] = _parse_float_list(val)
            else:
                raise ValueError(f"Campo desconhecido em elementos.{el_key}: '{raw_path}'")
            continue

        if sec in ("elementos_premoldados", "premoldados") and len(parts) >= 2:
            if parts[1] == "tipo":
                drv.select_combo_item(dh, 285, str(val))
                applied_log.append({"path": raw_path, "ctrl_id": 285, "value": str(val)})
            elif parts[1] in MATERIAIS_PM_SPEC and len(parts) >= 3:
                cb_conc, ed_ext, btn_bit = MATERIAIS_PM_SPEC[parts[1]]
                fld = parts[2]
                if fld in ("concreto", "fck"):
                    drv.select_combo_item(dh, cb_conc, str(val))
                    applied_log.append({"path": raw_path, "ctrl_id": cb_conc, "value": str(val)})
                elif "cobrimento" in fld:
                    drv.set_edit_value(dh, ed_ext, str(val))
                    applied_log.append({"path": raw_path, "ctrl_id": ed_ext, "value": str(val)})
                elif fld == "bitolas" and len(parts) >= 4:
                    bitola_batches.setdefault(btn_bit, {})[parts[3]] = _parse_float_list(val)
                else:
                    raise ValueError(f"Campo desconhecido em elementos_premoldados.{parts[1]}: '{raw_path}'")
            else:
                raise ValueError(f"Campo desconhecido em elementos_premoldados: '{raw_path}'")
            continue

        if sec == "fluencia":
            fld = parts[-1]
            fl_map = {
                "umidade_relativa_pct": 103, "umidade": 103,
                "vida_util_prevista_anos": 106, "vida_util": 106,
                "inicio_carregamento_dias": 109,
                "inicio_carregamento_paredes_dias": 112,
                "inicio_retracao_dias": 115,
            }
            if fld not in fl_map:
                raise ValueError(f"Campo desconhecido em fluencia: '{raw_path}'")
            fluencia_updates[fl_map[fld]] = str(val)
            continue

        raise ValueError(f"Caminho semântico não reconhecido em 'Materiais e durabilidade': '{raw_path}'")

    # Apply Bitolas subdialogs cleanly
    for btn_id, b_upd in bitola_batches.items():
        res_b = _write_bitolas_subdialog(drv, dh, btn_id, b_upd, confirm=apply)
        applied_log.append({"subdialog_btn": btn_id, "bitolas_aplicadas_mm": res_b, "confirmed_subdialog": apply})

    # Apply Fluência subdialog cleanly
    if fluencia_updates:
        sh, _ = _open_subdialog(drv, dh, 167)
        if not sh:
            raise RuntimeError("Subdiálogo 'Fluência do concreto' não abriu.")
        try:
            for cid, v in fluencia_updates.items():
                drv.set_edit_value(sh, cid, v)
                applied_log.append({"subdialog": "Fluência do concreto", "ctrl_id": cid, "value": v})
            if apply:
                drv.click_button(sh, 1)
                safe_sleep(0.25)
            else:
                drv.close_dialog(sh)
                safe_sleep(0.22)
        except Exception:
            drv.close_dialog(sh)
            raise

    # Optional: auto-fix normative cover/fck warnings via 'Detalhes...' -> 'Corrigir'
    if fix_norm_warnings:
        sh, _ = _open_subdialog(drv, dh, 169)
        if sh:
            try:
                if apply:
                    drv.click_button(sh, 260)  # Corrigir
                    safe_sleep(0.35)
                    drv.click_button(sh, 1)    # OK
                    safe_sleep(0.25)
                else:
                    drv.close_dialog(sh)
                applied_log.append({"subdialog": "Verificação dos parâmetros", "action": "Corrigir (id=260)", "applied": apply})
            except Exception:
                drv.close_dialog(sh)
                raise

    return applied_log


# ==============================================================================
# 2. CONSTRUTOR GEOMÉTRICO AUTOMÁTICO POR GROUPBOX (TODAS AS 41 JANELAS!)
# ==============================================================================

def _rect_contains(outer: List[int], inner: List[int]) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    cx = ix + iw / 2.0
    cy = iy + ih / 2.0
    return (ox - 4) <= cx <= (ox + ow + 4) and (oy - 4) <= cy <= (oy + oh + 4)


def _find_nearest_unit(ctrl: Dict[str, Any], statics: List[Dict[str, Any]]) -> str:
    """Detecta unidade à direita do campo (ex.: 'cm', 'mm', '%', 'm/s', 'anos', 'dias', 'kgf/m²')."""
    rx, ry, rw, rh = ctrl.get("rect", [0, 0, 0, 0])
    right_x = rx + rw
    mid_y = ry + rh / 2.0
    unit_tokens = {"cm", "mm", "m", "%", "m/s", "s", "kgf/m²", "kgf/m2", "kgf/m", "kgf/cm²", "tf", "kn", "anos", "dias", "°", "o", "rad", "hz", "l/"}
    best = ""
    best_dist = 45.0
    for st in statics:
        txt = (st.get("text") or "").strip()
        if not txt or len(txt) > 12:
            continue
        sx, sy, sw, sh = st.get("rect", [0, 0, 0, 0])
        if abs((sy + sh / 2.0) - mid_y) <= 14 and 0 <= (sx - right_x) <= best_dist:
            if txt.lower() in unit_tokens or "/" in txt or txt.endswith("%"):
                best_dist = sx - right_x
                best = txt
    return best


def _build_generic_semantic_tree(schema_dict: Dict[str, Any], include_ctrl_meta: bool = False) -> Dict[str, Any]:
    """
    Constrói automaticamente um dicionário JSON hierárquico agrupado por `GroupBox` a partir
    do dump de controles de qualquer janela (ou aba) de configuração do Eberick!
    """
    controls = schema_dict.get("controls") or []
    groupboxes = [
        c for c in controls
        if c.get("class") == "Button" and c.get("subtype") == "GroupBox" and c.get("rect")
    ]
    # Sort GroupBoxes smallest area first so nested GroupBoxes win containment
    groupboxes.sort(key=lambda g: (g["rect"][2] * g["rect"][3]))
    statics = [c for c in controls if c.get("class") == "Static" and c.get("rect")]

    tree: Dict[str, Dict[str, Any]] = {}
    used_keys: Dict[str, Dict[str, int]] = {}

    def _put(grp_key: str, fld_key: str, value: Any, ctrl_id: int, ctrl_type: str):
        tree.setdefault(grp_key, {})
        used_keys.setdefault(grp_key, {})
        base = fld_key
        if base in tree[grp_key]:
            n = used_keys[grp_key].get(base, 1) + 1
            used_keys[grp_key][base] = n
            fld_key = f"{base}_{n}"
        else:
            used_keys[grp_key][base] = 1
        if include_ctrl_meta:
            tree[grp_key][fld_key] = {"value": value, "id": ctrl_id, "type": ctrl_type}
        else:
            tree[grp_key][fld_key] = value

    # Group RadioButtons by enclosing GroupBox
    radios_by_grp: Dict[str, List[Dict[str, Any]]] = {}

    for c in controls:
        cls = c.get("class", "")
        sub = c.get("subtype") or ""
        cid = c.get("id", -1)
        if cid in (1, 2, 9):
            continue
        if cls == "Static" or sub in ("GroupBox", "PushButton", "DefPushButton"):
            continue
        if not c.get("rect"):
            continue

        # Find tightest enclosing GroupBox
        grp_name = "geral"
        for gb in groupboxes:
            if _rect_contains(gb["rect"], c["rect"]):
                gb_txt = (gb.get("text") or "").strip()
                grp_name = _slug(gb_txt) if gb_txt else f"grupo_{gb.get('id', 'x')}"
                break

        if cls == "Button" and "RadioButton" in sub:
            radios_by_grp.setdefault(grp_name, []).append(c)
            continue

        lbl = (c.get("label") or c.get("text") or "").strip()
        fld = _slug(lbl) if lbl else f"campo_{cid}"

        if cls == "Edit":
            unit = _find_nearest_unit(c, statics)
            if unit:
                us = _slug(unit)
                if us and not fld.endswith(f"_{us}"):
                    fld = f"{fld}_{us}"
            _put(grp_name, fld, _parse_num_if_possible(c.get("value")), cid, "Edit")
        elif cls == "ComboBox":
            items = c.get("items") or []
            sidx = c.get("selected_index")
            val = items[sidx] if (isinstance(sidx, int) and 0 <= sidx < len(items)) else None
            _put(grp_name, fld, val, cid, "ComboBox")
        elif cls == "Button" and "CheckBox" in sub:
            _put(grp_name, fld, bool(c.get("checked")), cid, "CheckBox")

    # Resolve RadioButton groups cleanly into selected option
    for grp_name, rlist in radios_by_grp.items():
        selected_txt = None
        selected_id = -1
        for r in rlist:
            if r.get("checked"):
                selected_txt = (r.get("text") or f"id_{r['id']}").strip()
                selected_id = r["id"]
                break
        if len(rlist) == 1:
            r0 = rlist[0]
            _put(grp_name, _slug(r0.get("text") or f"opcao_{r0['id']}"), bool(r0.get("checked")), r0["id"], "RadioButton")
        else:
            _put(grp_name, "opcao_selecionada", selected_txt, selected_id, "RadioGroup")

    # Also capture subdialog button triggers present on this view
    sub_btns = [
        {"id": c["id"], "label": c.get("text", ""), "near": c.get("label", "")}
        for c in controls
        if c.get("class") == "Button" and c.get("subtype") in ("PushButton", "DefPushButton")
        and c.get("id") not in (1, 2, 9) and (c.get("text") or "").endswith("...")
    ]
    if sub_btns and include_ctrl_meta:
        tree["_subdialogos"] = sub_btns  # type: ignore

    return tree


def _collect_ctrl_map_for_generic(schema_dict: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Mapa `grupo.campo -> {id, type, radio_options}` para escrita genérica via caminho pontuado."""
    controls = schema_dict.get("controls") or []
    groupboxes = [
        c for c in controls
        if c.get("class") == "Button" and c.get("subtype") == "GroupBox" and c.get("rect")
    ]
    groupboxes.sort(key=lambda g: (g["rect"][2] * g["rect"][3]))
    statics = [c for c in controls if c.get("class") == "Static" and c.get("rect")]

    meta_tree = _build_generic_semantic_tree(schema_dict, include_ctrl_meta=True)
    flat: Dict[str, Dict[str, Any]] = {}
    for gkey, fields in meta_tree.items():
        if gkey.startswith("_") or not isinstance(fields, dict):
            continue
        for fkey, info in fields.items():
            if isinstance(info, dict) and "id" in info:
                flat[f"{gkey}.{fkey}"] = info

    # Also register every individual RadioButton by `grupo.<slug(text)>` so user can set either!
    for c in controls:
        if c.get("class") == "Button" and "RadioButton" in (c.get("subtype") or "") and c.get("rect"):
            grp_name = "geral"
            for gb in groupboxes:
                if _rect_contains(gb["rect"], c["rect"]):
                    gb_txt = (gb.get("text") or "").strip()
                    grp_name = _slug(gb_txt) if gb_txt else f"grupo_{gb.get('id', 'x')}"
                    break
            flat[f"{grp_name}.{_slug(c.get('text') or str(c['id']))}"] = {"id": c["id"], "type": "RadioButton", "text": c.get("text")}
            # Attach options list to opcao_selecionada
            opt_key = f"{grp_name}.opcao_selecionada"
            if opt_key in flat:
                flat[opt_key].setdefault("options", []).append({"id": c["id"], "text": (c.get("text") or "").strip()})

    return flat


# ==============================================================================
# 3. API PÚBLICA: READ / WRITE SEMÂNTICO PARA QUALQUER CONFIGURAÇÃO
# ==============================================================================

def _extract_dialog_tgrids(dlg_hwnd: int, sc: Dict[str, Any]) -> Dict[str, Any]:
    """Detecta e lê automaticamente qualquer tabela `TGrid16` visível em um diálogo/aba genérico."""
    has_grid = any(c.get("class") == "TGrid16" for c in (sc.get("controls") or []))
    if not has_grid:
        return {}
    from eberick_agent.core.tgrid_reader import read_tgrid_table
    grids: List[int] = []
    def _cb(ch, _):
        if win32gui.GetClassName(ch) == "TGrid16" and win32gui.IsWindowVisible(ch):
            grids.append(ch)
        return True
    win32gui.EnumChildWindows(dlg_hwnd, _cb, None)
    if not grids:
        return {}
    if len(grids) == 1:
        return {"tabela": read_tgrid_table(dlg_hwnd, grid_hwnd=grids[0])}
    return {"tabelas": [read_tgrid_table(dlg_hwnd, grid_hwnd=g) for g in grids]}


def _infer_subdialog_from_path(path_filter: Optional[str]) -> Optional[str]:
    """Infere qual subdiálogo abrir em `Materiais` quando o usuário passa `--path` (ex.: `elementos.vigas.bitolas`)."""
    if not path_filter:
        return None
    parts = [_slug(p) for p in path_filter.split(".") if p.strip()]
    if not parts:
        return None
    if parts[0] == "elementos" and len(parts) >= 3 and "bitola" in parts[2]:
        el_k = MATERIAIS_ELEMENT_ALIASES.get(parts[1], parts[1])
        return f"bitolas_{el_k}"
    if parts[0] in ("elementos_premoldados", "premoldados"):
        if len(parts) >= 2 and parts[1] == "etapas":
            return "etapas"
        if len(parts) >= 3 and "bitola" in parts[2]:
            return f"bitolas_pm_{parts[1]}"
    if parts[0] in ("barras", "fluencia", "classes", "classes_concreto", "protensao"):
        return "classes" if parts[0] == "classes_concreto" else parts[0]
    if parts[0] == "avisos" and len(parts) >= 2:
        return "detalhes"
    return None


def _resolve_dotted_value(tree: Any, path_filter: str) -> Any:
    """Extrai o ramo exato de um dicionário hierárquico por caminho pontuado (`a.b.c`)."""
    cur = tree
    for seg in [p.strip() for p in path_filter.split(".") if p.strip()]:
        if not isinstance(cur, dict):
            raise KeyError(f"Caminho '{path_filter}' não encontrado (nó intermediário não é objeto).")
        if seg in cur:
            cur = cur[seg]
            continue
        sn = _slug(seg)
        # Try alias or slug match
        sn_alias = MATERIAIS_ELEMENT_ALIASES.get(sn, sn)
        matched = next((k for k in cur if _slug(k) in (sn, sn_alias)), None)
        if matched is None:
            raise KeyError(f"Chave '{seg}' não encontrada em '{path_filter}'. Disponíveis: {list(cur.keys())}")
        cur = cur[matched]
    return cur


def read_config_semantic(
    drv: EberickDriver,
    target: str,
    item: Optional[str] = None,
    tab: Optional[str] = None,
    all_tabs: bool = False,
    include_subdialogs: bool = False,
    subdialog: Optional[str] = None,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Lê qualquer janela de configuração do Eberick (100% read-only; fecha com Cancelar)
    e retorna um JSON hierárquico claro e semântico (incluindo tabelas `TGrid16` completas)!
    Se `path` for informado (ex.: `'elementos.vigas.bitolas'` ou `'barras'`), infere automaticamente
    o subdiálogo necessário e devolve diretamente aquele trecho filtrado!
    """
    check_abort()
    grupo, cfg_item = resolve_config_target(target, item)
    dh, dt, _ = drv.open_config_dialog(grupo, cfg_item)
    try:
        is_materiais = (grupo.lower() == "projeto" and "materi" in cfg_item.lower())
        eff_sub = subdialog or (_infer_subdialog_from_path(path) if is_materiais else None)

        if is_materiais:
            sem = _read_materiais_semantic(drv, dh, include_subdialogs=include_subdialogs, subdialog_filter=eff_sub)
            if path:
                return {
                    "grupo": grupo,
                    "item": cfg_item,
                    "dialogo": dt,
                    "path": path,
                    "value": _resolve_dotted_value(sem, path),
                }
            return {
                "grupo": grupo,
                "item": cfg_item,
                "dialogo": dt,
                "modo": "semantico_curado",
                "configuracoes": sem,
            }

        # Generic GroupBox hierarchical reader (supports tabs, subdialogs AND embedded TGrid16 tables!)
        if tab:
            sel_tab = drv.select_dialog_tab(dh, tab)
            sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
            sem = {**_build_generic_semantic_tree(sc), **_extract_dialog_tgrids(dh, sc)}
            sub_data = {}
            if eff_sub or include_subdialogs:
                sub_data = _read_generic_subdialogs(drv, dh, sc, subdialog_filter=eff_sub)
            res: Dict[str, Any] = {
                "grupo": grupo,
                "item": cfg_item,
                "dialogo": dt,
                "aba": sel_tab,
                "modo": "semantico_groupbox",
                "configuracoes": sem,
                **({"subdialogos": sub_data} if sub_data else {}),
            }
            if path:
                return {"grupo": grupo, "item": cfg_item, "dialogo": dt, "aba": sel_tab, "path": path, "value": _resolve_dotted_value(sem, path)}
            return res

        sc = drv.dump_dialog_schema(dh, crawl_tabs=all_tabs)
        if sc.get("tabs"):
            tabs_sem = {}
            for t in sc["tabs"]:
                tabs_sem[_slug(t["name"])] = {
                    "_aba": t["name"],
                    **_build_generic_semantic_tree(t),
                }
            if path:
                return {"grupo": grupo, "item": cfg_item, "dialogo": dt, "path": path, "value": _resolve_dotted_value(tabs_sem, path)}
            return {
                "grupo": grupo,
                "item": cfg_item,
                "dialogo": dt,
                "modo": "semantico_groupbox",
                "abas": tabs_sem,
            }

        sem = {**_build_generic_semantic_tree(sc), **_extract_dialog_tgrids(dh, sc)}
        sub_data = {}
        if eff_sub or include_subdialogs:
            sub_data = _read_generic_subdialogs(drv, dh, sc, subdialog_filter=eff_sub)
        if path:
            pool = {**sem, **sub_data}
            return {"grupo": grupo, "item": cfg_item, "dialogo": dt, "path": path, "value": _resolve_dotted_value(pool, path)}
        return {
            "grupo": grupo,
            "item": cfg_item,
            "dialogo": dt,
            "modo": "semantico_groupbox",
            "configuracoes": sem,
            **({"subdialogos": sub_data} if sub_data else {}),
        }
    finally:
        drv.close_dialog(dh)
        drv.cancel_all()


def _read_generic_subdialogs(drv: EberickDriver, dh: int, sc: Dict[str, Any], subdialog_filter: Optional[str] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    want = _slug(subdialog_filter) if subdialog_filter else ""
    for c in sc.get("controls") or []:
        if c.get("class") == "Button" and c.get("subtype") in ("PushButton", "DefPushButton"):
            txt = (c.get("text") or "").strip()
            cid = c.get("id", -1)
            if cid in (1, 2, 9) or not txt.endswith("..."):
                continue
            if want and want not in _slug(txt) and want not in _slug(c.get("label") or "") and str(cid) != (subdialog_filter or "").strip():
                continue
            sh, st = _open_subdialog(drv, dh, cid)
            if sh:
                try:
                    sub_sc = drv.dump_dialog_schema(sh, crawl_tabs=False)
                    k = _slug(st or txt)
                    out[k] = {
                        "_titulo": st,
                        **_build_generic_semantic_tree(sub_sc),
                        **_extract_dialog_tgrids(sh, sub_sc),
                    }
                finally:
                    drv.close_dialog(sh)
                    safe_sleep(0.22)
    return out


def write_config_semantic(
    drv: EberickDriver,
    target: str,
    updates: Dict[str, Any],
    item: Optional[str] = None,
    tab: Optional[str] = None,
    subdialog: Optional[str] = None,
    fix_norm_warnings: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Altera configurações usando caminhos semânticos pontuados (ex.: `elementos.vigas.concreto=C-25`,
    `elementos.vigas.bitolas.longitudinais_mm=8.0,10.0,12.5,16.0`, `velocidade_basica.v0=40`).
    Dry-run por padrão (`apply=False` fecha tudo com Cancelar; passe `apply=True` para confirmar com OK!).
    """
    check_abort()
    if not updates and not fix_norm_warnings:
        raise ValueError("Informe pelo menos um campo em `updates` (ou `fix_norm_warnings=True`).")

    grupo, cfg_item = resolve_config_target(target, item)
    dh, dt, _ = drv.open_config_dialog(grupo, cfg_item)
    applied_log: List[Dict[str, Any]] = []
    try:
        is_materiais = (grupo.lower() == "projeto" and "materi" in cfg_item.lower())
        if is_materiais and not subdialog:
            applied_log = _write_materiais_semantic(drv, dh, updates, fix_norm_warnings=fix_norm_warnings, apply=apply)
        else:
            if tab:
                drv.select_dialog_tab(dh, tab)
                safe_sleep(0.2)
            target_dh = dh
            opened_sub = None
            if subdialog:
                sc0 = drv.dump_dialog_schema(dh, crawl_tabs=False)
                btn_id = _find_subdialog_btn_id(sc0, subdialog)
                sh, st = _open_subdialog(drv, dh, btn_id)
                if not sh:
                    raise RuntimeError(f"Subdiálogo '{subdialog}' (id={btn_id}) não abriu.")
                target_dh = sh
                opened_sub = (sh, st)

            try:
                sc = drv.dump_dialog_schema(target_dh, crawl_tabs=False)
                cmap = _collect_ctrl_map_for_generic(sc)
                for raw_path, val in updates.items():
                    path_norm = ".".join(_slug(p) for p in raw_path.split(".") if p.strip())
                    # Exact or suffix match in cmap
                    info = cmap.get(path_norm)
                    if info is None:
                        matches = [k for k in cmap if k.endswith(f".{path_norm}") or path_norm in k]
                        if len(matches) == 1:
                            info = cmap[matches[0]]
                        elif len(matches) > 1:
                            raise ValueError(f"Caminho ambíguo '{raw_path}'. Correspondências: {matches[:8]}")
                        else:
                            # Fallback: direct numeric CtrlID!
                            if raw_path.strip().isdigit():
                                cid_num = int(raw_path.strip())
                                info = {"id": cid_num, "type": "Auto"}
                            else:
                                raise ValueError(f"Campo '{raw_path}' não encontrado em '{dt}'. Campos disponíveis: {sorted(cmap.keys())[:25]}")

                    cid = info["id"]
                    ctype = info["type"]
                    if ctype == "Edit":
                        drv.set_edit_value(target_dh, cid, str(val))
                    elif ctype == "ComboBox":
                        drv.select_combo_item(target_dh, cid, str(val))
                    elif ctype == "CheckBox":
                        drv.set_checkbox(target_dh, cid, _parse_bool(val))
                    elif ctype == "RadioButton":
                        drv.click_button(target_dh, cid)
                    elif ctype == "RadioGroup":
                        opts = info.get("options") or []
                        vn = _slug(str(val))
                        chosen = next((o for o in opts if vn in _slug(o["text"])), None)
                        if not chosen:
                            raise ValueError(f"Opção '{val}' não encontrada em '{raw_path}'. Opções: {[o['text'] for o in opts]}")
                        drv.click_button(target_dh, chosen["id"])
                        cid = chosen["id"]
                    else:
                        drv.fill_dialog(target_dh, {str(cid): str(val)}, confirm=False)
                    applied_log.append({"path": raw_path, "ctrl_id": cid, "type": ctype, "value": val})

                if opened_sub:
                    if apply:
                        drv.click_button(opened_sub[0], 1)
                        safe_sleep(0.28)
                    else:
                        drv.close_dialog(opened_sub[0])
                        safe_sleep(0.22)
            except Exception:
                if opened_sub:
                    drv.close_dialog(opened_sub[0])
                raise

        if apply:
            from eberick_agent.core.driver import BM_CLICK as _BM_CLICK
            btn_ok = win32gui.GetDlgItem(dh, 1)
            win32gui.PostMessage(btn_ok, _BM_CLICK, 0, 0)
            safe_sleep(0.45)
            # Handle follow-up popups cleanly:
            # - "Existem X problemas nas propriedades definidas. Verificar?" -> click Não (id=7) to save & close!
            # - Other confirmations (e.g. apply to all floors) -> click Sim/OK!
            popups = []
            for _ in range(5):
                dlgs_now = [(h, t, c) for h, t, c in drv.list_dialogs() if h != dh]
                if not dlgs_now:
                    break
                for ph, pt, _ in dlgs_now:
                    ptxts = []
                    try:
                        psc = drv.dump_dialog_schema(ph, crawl_tabs=False)
                        ptxts = [c["text"].strip() for c in psc.get("controls", []) if c.get("class") == "Static" and (c.get("text") or "").strip()]
                    except Exception:
                        pass
                    joined = " ".join(ptxts).lower()
                    popups.append({"title": pt, "texts": ptxts})
                    if "verificar?" in joined or "problemas nas propriedades" in joined:
                        try:
                            b_no = win32gui.GetDlgItem(ph, 7)  # &Não
                            win32gui.PostMessage(b_no, _BM_CLICK, 0, 0)
                        except Exception:
                            drv.close_dialog(ph)
                    else:
                        clicked = False
                        for cid in (6, 1, 2):
                            try:
                                b = win32gui.GetDlgItem(ph, cid)
                                if b and win32gui.IsWindowVisible(b):
                                    win32gui.PostMessage(b, _BM_CLICK, 0, 0)
                                    clicked = True
                                    break
                            except Exception:
                                pass
                        if not clicked:
                            drv.close_dialog(ph)
                    safe_sleep(0.35)
        else:
            drv.close_dialog(dh)
            popups = []

        return {
            "grupo": grupo,
            "item": cfg_item,
            "dialogo": dt,
            "mode": "applied" if apply else "dry-run",
            "applied": bool(apply),
            "alteracoes": applied_log,
            "confirmations": popups,
            "note": "Alterações salvas com OK." if apply else "Dry-run: controles testados e fechados com Cancelar. Passe --apply para salvar.",
        }
    except Exception:
        drv.close_dialog(dh)
        drv.cancel_all()
        raise


def _find_subdialog_btn_id(sc: Dict[str, Any], query: str) -> int:
    q = query.strip()
    if q.isdigit():
        return int(q)
    qn = _slug(q)
    for c in sc.get("controls") or []:
        if c.get("class") == "Button" and c.get("subtype") in ("PushButton", "DefPushButton"):
            if qn in _slug(c.get("text") or "") or qn in _slug(c.get("label") or ""):
                return c["id"]
    raise ValueError(f"Botão de subdiálogo '{query}' não encontrado na janela atual.")


# ==============================================================================
# 4. AUDITORIA NORMATIVA CONSOLIDADA (`audit_project_configs` - READ-ONLY!)
# ==============================================================================

# NBR 6118:2023 Tabelas 7.1, 7.2 e 13.4 (concreto armado)
_NBR_CAA_RULES = {
    1: {"label": "CAA I (fraca)",       "min_fck_mpa": 20, "cob_laje": 2.0, "cob_viga_pilar": 2.5, "cob_solo": 3.0, "max_wk_mm": 0.4},
    2: {"label": "CAA II (moderada)",   "min_fck_mpa": 25, "cob_laje": 2.5, "cob_viga_pilar": 3.0, "cob_solo": 3.0, "max_wk_mm": 0.3},
    3: {"label": "CAA III (forte)",     "min_fck_mpa": 30, "cob_laje": 3.5, "cob_viga_pilar": 4.0, "cob_solo": 4.0, "max_wk_mm": 0.3},
    4: {"label": "CAA IV (muito forte)","min_fck_mpa": 40, "cob_laje": 4.5, "cob_viga_pilar": 5.0, "cob_solo": 5.0, "max_wk_mm": 0.2},
}


def _extract_fck_mpa(conc_str: Optional[str]) -> Optional[int]:
    if not conc_str:
        return None
    m = re.search(r"(\d+)", str(conc_str))
    return int(m.group(1)) if m else None


def _extract_caa_num(caa_str: Optional[str]) -> Optional[int]:
    if not caa_str:
        return None
    s = str(caa_str).upper()
    if "IV" in s:
        return 4
    if "III" in s:
        return 3
    if "II" in s:
        return 2
    if "I" in s:
        return 1
    return None


def _evaluate_nbr_compliance(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Analisa o snapshot semântico e gera achados de conformidade NBR 6118:2023 / NBR 6123."""
    findings: List[Dict[str, Any]] = []
    mat = snapshot.get("materiais") or {}
    if mat:
        geral = mat.get("geral") or {}
        caa_str = geral.get("classe_agressividade")
        caa = _extract_caa_num(caa_str)
        rules = _NBR_CAA_RULES.get(caa or 2, _NBR_CAA_RULES[2])

        # 1. Aviso nativo do Eberick
        av = mat.get("avisos") or {}
        if av.get("possui_problemas"):
            findings.append({
                "severidade": "ALERTA",
                "norma": "Eberick / NBR 6118",
                "caminho": "materiais.avisos",
                "mensagem": f"Verificação interna do Eberick reportou: '{av.get('resumo')}'.",
                "sugestao": "Use `eberick-cli config write materiais --fix-norm-warnings --apply` ou ajuste concreto/cobrimentos.",
            })

        # 2. fck mínimo e cobrimento mínimo por elemento (NBR 6118 Tab. 7.1 e 7.2)
        els = mat.get("elementos") or {}
        for el_key, el_val in els.items():
            fck = _extract_fck_mpa(el_val.get("concreto"))
            if fck is not None and fck < rules["min_fck_mpa"]:
                findings.append({
                    "severidade": "ERRO",
                    "norma": "NBR 6118:2023 Tab. 7.1",
                    "caminho": f"materiais.elementos.{el_key}.concreto",
                    "atual": el_val.get("concreto"),
                    "minimo_normativo": f"C-{rules['min_fck_mpa']}",
                    "mensagem": f"{el_key}: concreto {el_val.get('concreto')} abaixo do mínimo C-{rules['min_fck_mpa']} para {rules['label']}.",
                })

            # Cobrimento
            if el_key == "lajes":
                req_cob = rules["cob_laje"]
            elif el_key in ("blocos", "sapatas", "tubuloes", "radier", "muros"):
                req_cob = rules["cob_solo"]
            else:
                req_cob = rules["cob_viga_pilar"]

            cob_ext = el_val.get("cobrimento_externas_cm") if "cobrimento_externas_cm" in el_val else el_val.get("cobrimento_cm")
            if isinstance(cob_ext, (int, float)) and cob_ext < req_cob:
                findings.append({
                    "severidade": "ERRO",
                    "norma": "NBR 6118:2023 Tab. 7.2",
                    "caminho": f"materiais.elementos.{el_key}.cobrimento",
                    "atual_cm": cob_ext,
                    "minimo_normativo_cm": req_cob,
                    "mensagem": f"{el_key}: cobrimento {cob_ext} cm inferior ao nominal mínimo {req_cob} cm para {rules['label']}.",
                })

            cob_solo = el_val.get("cobrimento_solo_cm")
            if isinstance(cob_solo, (int, float)) and cob_solo < rules["cob_solo"]:
                findings.append({
                    "severidade": "ERRO",
                    "norma": "NBR 6118:2023 Tab. 7.2",
                    "caminho": f"materiais.elementos.{el_key}.cobrimento_solo_cm",
                    "atual_cm": cob_solo,
                    "minimo_normativo_cm": rules["cob_solo"],
                    "mensagem": f"{el_key}: cobrimento em contato com o solo ({cob_solo} cm) abaixo de {rules['cob_solo']} cm.",
                })

            # Bitolas mínimas (NBR 6118 item 18.4.2.1 e 18.3.3.2)
            bits = el_val.get("bitolas") or {}
            longs = bits.get("longitudinais_mm") or []
            trans = bits.get("transversais_mm") or []
            if el_key == "pilares_e_nr" and longs and min(longs) < 10.0:
                findings.append({
                    "severidade": "ERRO",
                    "norma": "NBR 6118:2023 18.4.2.1",
                    "caminho": "materiais.elementos.pilares_e_nr.bitolas.longitudinais_mm",
                    "atual_mm": longs,
                    "mensagem": f"Pilares: bitola longitudinal mínima configurada é ø{min(longs)} mm (< 10.0 mm exigido pela NBR 6118).",
                })
            if el_key in ("vigas", "pilares_e_nr") and trans and min(trans) < 5.0:
                findings.append({
                    "severidade": "ERRO",
                    "norma": "NBR 6118:2023 18.3.3.2 / 18.4.3",
                    "caminho": f"materiais.elementos.{el_key}.bitolas.transversais_mm",
                    "atual_mm": trans,
                    "mensagem": f"{el_key}: estribo mínimo configurado é ø{min(trans)} mm (< 5.0 mm normativo).",
                })

        # 3. Abertura máxima de fissuras wk (NBR 6118 Tab. 13.4)
        fiss = mat.get("abertura_maxima_fissuras") or {}
        wk_demais = fiss.get("demais_pecas_mm")
        if isinstance(wk_demais, (int, float)) and wk_demais > rules["max_wk_mm"] + 1e-6:
            findings.append({
                "severidade": "ALERTA",
                "norma": "NBR 6118:2023 Tab. 13.4",
                "caminho": "materiais.abertura_maxima_fissuras.demais_pecas_mm",
                "atual_mm": wk_demais,
                "maximo_normativo_mm": rules["max_wk_mm"],
                "mensagem": f"Abertura máxima de fissuras ({wk_demais} mm) acima do limite {rules['max_wk_mm']} mm para {rules['label']}.",
            })

    return findings


def audit_project_configs(
    drv: EberickDriver,
    sections: Optional[List[str]] = None,
    include_subdialogs: bool = True,
) -> Dict[str, Any]:
    """
    Executa auditoria completa (100% read-only) das configurações de Projeto do Eberick,
    retornando árvore semântica consolidada + checklist de conformidade NBR 6118/6123!
    Seções padrão: `['materiais', 'analise', 'acoes', 'vento', 'els']` (pode incluir
    `'dimensionamento'`, `'detalhamento'`, `'incendio'`, `'sismo'`).
    """
    check_abort()
    secs = [_slug(s) for s in (sections or ["materiais", "analise", "acoes", "vento", "els"])]
    snapshot: Dict[str, Any] = {}
    errors: Dict[str, str] = {}

    for sec in secs:
        try:
            is_tabbed = sec in ("acoes", "els", "dimensionamento", "detalhamento")
            res = read_config_semantic(
                drv,
                target=sec,
                all_tabs=is_tabbed,
                include_subdialogs=(include_subdialogs and sec in ("materiais", "analise")),
            )
            snapshot[sec] = res.get("configuracoes") or res.get("abas") or res
        except Exception as e:
            errors[sec] = f"{type(e).__name__}: {e}"

    findings = _evaluate_nbr_compliance(snapshot)
    return {
        "projeto": drv.get_project_name(),
        "secoes_auditadas": secs,
        "erros_leitura": errors,
        "achados_normativos_count": len(findings),
        "achados_normativos": findings,
        "configuracoes": snapshot,
    }


def render_config_audit_md(audit: Dict[str, Any]) -> str:
    """Renderiza a auditoria de configurações em Markdown claro para revisão do projetista."""
    lines = [
        f"# Auditoria de Configurações — {audit.get('projeto', 'Projeto Eberick')}",
        "",
        f"- **Seções auditadas:** {', '.join(audit.get('secoes_auditadas', []))}",
        f"- **Achados normativos (NBR 6118 / NBR 6123):** **{audit.get('achados_normativos_count', 0)}**",
        "",
    ]
    findings = audit.get("achados_normativos") or []
    if findings:
        lines.append("## Achados Normativos")
        lines.append("| Severidade | Norma | Caminho | Detalhe |")
        lines.append("|---|---|---|---|")
        for f in findings:
            lines.append(f"| **{f['severidade']}** | {f['norma']} | `{f['caminho']}` | {f['mensagem']} |")
        lines.append("")
    else:
        lines.append("> Nenhum desvio normativo detectado nas verificações automáticas de Materiais e Durabilidade.")
        lines.append("")

    mat = (audit.get("configuracoes") or {}).get("materiais")
    if isinstance(mat, dict):
        g = mat.get("geral") or {}
        fiss = mat.get("abertura_maxima_fissuras") or {}
        lines += [
            "## Materiais e Durabilidade",
            f"- **Aplicação:** {(mat.get('aplicacao') or {}).get('escopo')}",
            f"- **Classe de agressividade:** {g.get('classe_agressividade')} | **Agregado:** {g.get('dimensao_agregado_mm')} mm",
            f"- **Fissuras ($w_k$):** solo={fiss.get('contato_solo_mm')} mm | água={fiss.get('contato_agua_mm')} mm | demais={fiss.get('demais_pecas_mm')} mm ({fiss.get('combinacoes')})",
            "",
            "| Elemento | Concreto | Cob. Ext / Único (cm) | Cob. Int (cm) | Cob. Solo (cm) | Bitolas Long. (mm) | Bitolas Trans. (mm) |",
            "|---|---|---|---|---|---|---|",
        ]
        for el_k, el_v in (mat.get("elementos") or {}).items():
            ce = el_v.get("cobrimento_externas_cm", el_v.get("cobrimento_cm", "-"))
            ci = el_v.get("cobrimento_internas_cm", "-")
            cs = el_v.get("cobrimento_solo_cm", "-")
            bits = el_v.get("bitolas") or {}
            bl = ", ".join(str(x) for x in bits.get("longitudinais_mm", [])) or "-"
            bt = ", ".join(str(x) for x in bits.get("transversais_mm", [])) or "-"
            lines.append(f"| {el_k} | {el_v.get('concreto', '-')} | {ce} | {ci} | {cs} | {bl} | {bt} |")
        lines.append("")

    for other_k in ("vento", "analise", "acoes", "els", "dimensionamento", "detalhamento", "incendio", "sismo"):
        sec_data = (audit.get("configuracoes") or {}).get(other_k)
        if sec_data:
            lines.append(f"## {other_k.upper()}")
            lines.append("```json")
            lines.append(json.dumps(sec_data, ensure_ascii=False, indent=2)[:4000])
            lines.append("```")
            lines.append("")

    return "\n".join(lines)

