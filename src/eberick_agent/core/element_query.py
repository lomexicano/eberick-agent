# -*- coding: utf-8 -*-
"""
eberick_agent.core.element_query - Motor de busca e consulta direcionada de elementos
estruturais no AltoQi Eberick — funciona TANTO para modelos já processados ("rodados")
quanto para modelos ainda NÃO processados (apenas lançados no croqui / subníveis)!

Principais operações:
  1. `list_floors_detailed(drv)`:
       Retorna todos os pavimentos com altura, nível, subníveis intermediários
       (ex.: 'Croqui (altura 158.8)') e categorias já processadas ('Vigas', 'Pilares',
       'Lajes', 'Escadas', 'Blocos', 'Sapatas').
  2. `search_elements(...)`:
       Busca elementos em todos os pavimentos ou em pavimentos/subníveis específicos,
       filtrando por nome exato/parcial, regex (`--regex`) e/ou tipo (`--type`).
       Funciona mesmo antes de processar a estrutura (via exportação rápida `.crq` ou
       arquivos `.crq` locais offline).
  3. `get_element_info(...)`:
       Lê informações completas (ou apenas os campos solicitados em `--fields`) de um
       elemento específico pelo nome (ou de todos os elementos de um pavimento/subnível):
         - `geometria` (seção, dimensões, coordenadas, vãos, espessura) — sempre disponível
         - `cargas` (paredes, revestimento, acidental) — sempre disponível
         - `barras` (armaduras adotadas)
         - `bitolas` / `bitolas_permitidas` (todas as bitolas permitidas pelo Eberick)
         - `taxa_armadura` (% armadura e As efetivo)
         - `esforco_max` (Fd_max, Md_max, Vd_max, Mdx+/Mdy+, F_tf, esbeltez, Mrd/Msd)
         - `flechas` / `flecha_imediata_max` / `flecha_diferida_max` / `flecha_total_max`
         - `erro` / `erros` (erros ELU + alerta ELS de flecha excessiva)
"""
import fnmatch
import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Set, Tuple

from eberick_agent.core.crq_parser import parse_crq_elements
from eberick_agent.core.driver import EberickDriver
from eberick_agent.core.element_extractor import (
    extract_beam_deflections_floor,
    extract_beams_floor,
    extract_foundations_floor,
    extract_pillars_prumada,
    extract_slabs_floor,
    extract_stairs_floor,
)
from eberick_agent.core.report_parser import (
    find_project_docs_dir,
    parse_diagnostico_html,
)


_TYPE_ALIASES = {
    "viga": {"viga"},
    "vigas": {"viga"},
    "pilar": {"pilar", "pilar_fundacao"},
    "pilares": {"pilar", "pilar_fundacao"},
    "pilar_fundacao": {"pilar_fundacao"},
    "laje": {"laje"},
    "lajes": {"laje"},
    "escada": {"escada"},
    "escadas": {"escada"},
    "bloco": {"bloco"},
    "blocos": {"bloco"},
    "sapata": {"sapata"},
    "sapatas": {"sapata"},
    "fundacao": {"pilar_fundacao", "bloco", "sapata"},
    "fundacoes": {"pilar_fundacao", "bloco", "sapata"},
    "barra": {"barra"},
    "barras": {"barra"},
}

ALL_FIELDS = {
    "geometria",
    "cargas",
    "barras",
    "bitolas",
    "taxa_armadura",
    "esforco_max",
    "flechas",
    "flecha_imediata_max",
    "flecha_diferida_max",
    "flecha_total_max",
    "erro",
}

_RESULT_FIELDS = {
    "barras",
    "bitolas",
    "taxa_armadura",
    "esforco_max",
    "flechas",
    "flecha_imediata_max",
    "flecha_diferida_max",
    "flecha_total_max",
    "erro",
}

_DEFLECTION_FIELDS = {
    "flechas",
    "flecha_imediata_max",
    "flecha_diferida_max",
    "flecha_total_max",
}


def _normalize_types(elem_types: Optional[List[str]]) -> Optional[Set[str]]:
    if not elem_types:
        return None
    out: Set[str] = set()
    for t in elem_types:
        k = t.strip().lower().replace("ç", "c").replace("ã", "a").replace("õ", "o")
        out.update(_TYPE_ALIASES.get(k, {k}))
    return out


def _normalize_fields(fields: Optional[List[str]]) -> Set[str]:
    if not fields:
        return set(ALL_FIELDS)
    out: Set[str] = set()
    for f in fields:
        k = f.strip().lower().replace("ç", "c").replace("ã", "a").replace("õ", "o")
        if k in ("all", "todos", "*"):
            return set(ALL_FIELDS)
        if k in ("bitolas_permitidas", "opcoes_bitolas"):
            out.add("bitolas")
        elif k in ("erros", "avisos"):
            out.add("erro")
        elif k in ("esforco", "esforcos"):
            out.add("esforco_max")
        elif k in ("taxa", "taxa_aco"):
            out.add("taxa_armadura")
        elif k in ("armadura", "armaduras"):
            out.add("barras")
        elif k in ("deflexao", "deflexoes", "flecha", "deslocamento", "deslocamentos"):
            out.add("flechas")
        elif k in ("deflexao_diferida_max", "deflexao_max_diferida", "flecha_diferida"):
            out.add("flecha_diferida_max")
        elif k in ("deflexao_total_max", "flecha_total"):
            out.add("flecha_total_max")
        elif k in ("deflexao_imediata_max", "flecha_imediata"):
            out.add("flecha_imediata_max")
        else:
            out.add(k)
    return out


def _name_matches(elem_name: str, name: Optional[str], pattern: Optional[re.Pattern]) -> bool:
    if name:
        n_low = name.strip().lower()
        e_low = elem_name.strip().lower()
        # Exact match by default (prevents 'P1' from matching P10..P18!); use '*'/'?' for wildcards or --regex
        if "*" in n_low or "?" in n_low:
            if not fnmatch.fnmatchcase(e_low, n_low):
                return False
        elif e_low != n_low:
            return False
    if pattern is not None:
        if not pattern.search(elem_name):
            return False
    return True


def _list_floors_from_tree(drv: EberickDriver) -> List[Dict[str, Any]]:
    """
    Lê a lista de pavimentos, subníveis intermediários e categorias processadas diretamente
    da árvore 'Edificação' (SEM abrir o diálogo 'Propriedades dos pavimentos' — instantâneo!).
    """
    if not drv.tree_hwnd:
        try:
            drv._bring_to_front_maximized()
            drv.connect()
        except Exception:
            pass
    tree = drv.read_edificacao_tree()
    floors_order: List[str] = []
    sublevels_by_floor: Dict[str, List[str]] = {}
    cats_by_floor: Dict[str, List[str]] = {}
    in_pavs = False
    cur_floor = None
    proc_nodes = {"vigas", "pilares", "lajes", "escadas", "blocos", "sapatas"}

    for item in tree:
        d = item["depth"]
        txt = (item["text"] or "").strip()
        if d == 0:
            in_pavs = (txt.lower() == "pavimentos")
            cur_floor = None
        elif in_pavs and d == 1:
            cur_floor = txt
            if cur_floor not in sublevels_by_floor:
                floors_order.append(cur_floor)
                sublevels_by_floor[cur_floor] = []
                cats_by_floor[cur_floor] = []
        elif in_pavs and d == 2 and cur_floor:
            tl = txt.lower()
            if tl.startswith("croqui") and "(" in txt:
                sublevels_by_floor[cur_floor].append(txt)
            elif tl in proc_nodes:
                cats_by_floor[cur_floor].append(txt)

    return [
        {
            "nome": nm,
            "altura_cm": None,
            "nivel_cm": None,
            "subniveis": sublevels_by_floor[nm],
            "categorias_processadas": cats_by_floor[nm],
            "processado": len(cats_by_floor[nm]) > 0,
        }
        for nm in floors_order
    ]


def list_floors_detailed(drv: EberickDriver) -> Dict[str, Any]:
    """
    Combina `Propriedades dos pavimentos` (alturas, níveis, nível do solo) com a árvore
    `Edificação` para retornar:
      - `subniveis` intermediários (ex.: 'Croqui (altura 158.8)')
      - `categorias_processadas` presentes na árvore ('Vigas', 'Pilares', 'Lajes', 'Escadas', 'Blocos', 'Sapatas')
      - `processado`: bool
    """
    base = drv.list_floors()
    tree = drv.read_edificacao_tree()

    sublevels_by_floor: Dict[str, List[str]] = {}
    cats_by_floor: Dict[str, List[str]] = {}
    in_pavs = False
    cur_floor = None
    proc_nodes = {"vigas", "pilares", "lajes", "escadas", "blocos", "sapatas"}

    for item in tree:
        d = item["depth"]
        txt = (item["text"] or "").strip()
        if d == 0:
            in_pavs = (txt.lower() == "pavimentos")
            cur_floor = None
        elif in_pavs and d == 1:
            cur_floor = txt
            sublevels_by_floor.setdefault(cur_floor, [])
            cats_by_floor.setdefault(cur_floor, [])
        elif in_pavs and d == 2 and cur_floor:
            tl = txt.lower()
            if tl.startswith("croqui") and "(" in txt:
                sublevels_by_floor[cur_floor].append(txt)
            elif tl in proc_nodes:
                cats_by_floor[cur_floor].append(txt)

    enriched = []
    for p in base.get("pavimentos", []):
        nm = p["nome"]
        cats = cats_by_floor.get(nm, [])
        enriched.append({
            "nome": nm,
            "altura_cm": p["altura_cm"],
            "nivel_cm": p["nivel_cm"],
            "subniveis": sublevels_by_floor.get(nm, []),
            "categorias_processadas": cats,
            "processado": len(cats) > 0,
        })

    return {
        "projeto": base.get("projeto"),
        "nivel_solo_cm": base.get("nivel_solo_cm"),
        "count": len(enriched),
        "pavimentos": enriched,
    }


def _collect_launched_elements(
    drv: Optional[EberickDriver],
    floors_meta: List[Dict[str, Any]],
    target_floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    include_sublevels: bool = True,
    crq_files: Optional[List[str]] = None,
    want_types: Optional[Set[str]] = None,
    exact_name: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Coleta todos os elementos lançados (rodados ou não!) via:
      - `crq_files` offline (se fornecidos), OU
      - exportação temporária de `.crq` de cada pavimento/subnível no Eberick (~1.5s/croqui)
    Complementa com elementos que não existem no .crq (ex.: Escadas, Blocos/Sapatas nomeados)
    quando já processados na árvore Edificação e solicitados no filtro de tipos.
    """
    warnings: List[str] = []
    all_els: List[Dict[str, Any]] = []

    if crq_files:
        for cf in crq_files:
            fl_guess = os.path.splitext(os.path.basename(cf))[0]
            parsed = parse_crq_elements(cf, floor_name=fl_guess)
            all_els.extend(parsed["elements"])
        return all_els, warnings

    if drv is None:
        raise RuntimeError("Informe `drv` (Eberick aberto) ou `crq_files` para consulta offline.")

    # Resolve target floors
    if target_floors:
        tf_low = {f.strip().lower() for f in target_floors}
        sel_floors = [f for f in floors_meta if f["nome"].strip().lower() in tf_low]
        if not sel_floors:
            raise ValueError(
                f"Pavimento(s) {target_floors} não encontrado(s). Disponíveis: {[f['nome'] for f in floors_meta]}"
            )
    else:
        sel_floors = list(floors_meta)

    for fl in sel_floors:
        fname = fl["nome"]
        cats_low = {c.lower() for c in fl.get("categorias_processadas", [])}
        # Decide whether to export main croqui and/or sublevels
        targets_to_export: List[Optional[str]] = []
        if sublevel:
            # Match specific sublevel only
            sub_low = sublevel.strip().lower()
            matched_subs = [s for s in fl.get("subniveis", []) if sub_low in s.lower()]
            targets_to_export.extend(matched_subs)
        else:
            targets_to_export.append(None)
            if include_sublevels:
                targets_to_export.extend(fl.get("subniveis", []))

        for sub_name in targets_to_export:
            fd, tmp_crq = tempfile.mkstemp(prefix="eberick_q_", suffix=".crq")
            os.close(fd)
            try:
                drv.export_croqui(fname, tmp_crq, sublevel=sub_name, apply=True)
                parsed = parse_crq_elements(tmp_crq, floor_name=fname, sublevel=sub_name)
                for el in parsed["elements"]:
                    # Annotate whether this element's category appears processed on this floor
                    t = el["tipo"]
                    if t == "viga":
                        el["processado"] = ("vigas" in cats_low) and (sub_name is None)
                    elif t in ("pilar", "pilar_fundacao"):
                        el["processado"] = ("pilares" in cats_low) and (sub_name is None)
                    elif t == "laje":
                        el["processado"] = ("lajes" in cats_low) and (sub_name is None)
                    else:
                        el["processado"] = False
                    all_els.append(el)
            except Exception as e:
                warnings.append(f"Exportação CRQ ({fname}" + (f" / {sub_name}" if sub_name else "") + f"): {e}")
            finally:
                if os.path.exists(tmp_crq):
                    try:
                        os.remove(tmp_crq)
                    except Exception:
                        pass

        # Processed-only categories not serialized in .crq: Escadas, Blocos, Sapatas
        # Se já buscamos por nome exato e já encontramos esse elemento no .crq, não abrir Escadas/Blocos/Sapatas!
        exact_already_found = bool(
            exact_name
            and "*" not in exact_name
            and "?" not in exact_name
            and any(e["nome"].strip().lower() == exact_name.strip().lower() for e in all_els)
        )
        if not sublevel and not exact_already_found:
            if "escadas" in cats_low and (want_types is None or "escada" in want_types):
                try:
                    esc = extract_stairs_floor(drv, fname)
                    for e_obj in esc.get("escadas", []):
                        for ln in e_obj.get("lances", []):
                            all_els.append({
                                "pavimento": fname,
                                "subnivel": None,
                                "nome": ln["elemento"],
                                "tipo": "escada",
                                "geometria": {"escada_grupo": e_obj["escada"]},
                                "cargas": {},
                                "processado": True,
                                "origem": "escada_window",
                                "_cached_escada": ln,
                            })
                except Exception as e:
                    warnings.append(f"Escadas ({fname}): {e}")
            if "blocos" in cats_low and (want_types is None or "bloco" in want_types):
                try:
                    bl = extract_foundations_floor(drv, fname, "Blocos")
                    for b_obj in bl.get("elementos", []):
                        all_els.append({
                            "pavimento": fname,
                            "subnivel": None,
                            "nome": b_obj["elemento"],
                            "tipo": "bloco",
                            "geometria": {"estacas": b_obj.get("estacas")},
                            "cargas": {},
                            "processado": True,
                            "origem": "bloco_window",
                            "_cached_fundacao": b_obj,
                        })
                except Exception as e:
                    warnings.append(f"Blocos ({fname}): {e}")
            if "sapatas" in cats_low and (want_types is None or "sapata" in want_types):
                try:
                    sp = extract_foundations_floor(drv, fname, "Sapatas")
                    for s_obj in sp.get("elementos", []):
                        all_els.append({
                            "pavimento": fname,
                            "subnivel": None,
                            "nome": s_obj["elemento"],
                            "tipo": "sapata",
                            "geometria": {},
                            "cargas": {},
                            "processado": True,
                            "origem": "sapata_window",
                            "_cached_fundacao": s_obj,
                        })
                except Exception as e:
                    warnings.append(f"Sapatas ({fname}): {e}")

    return all_els, warnings


def _summarize_geometry(el: Dict[str, Any]) -> str:
    t = el["tipo"]
    g = el.get("geometria") or {}
    if t == "viga":
        return f"{g.get('bw_cm')}x{g.get('h_cm')} cm | {g.get('num_trechos')} trecho(s) | L={g.get('comprimento_total_cm')} cm"
    if t in ("pilar", "pilar_fundacao"):
        sh = g.get("secao_tipo") or "retangular"
        dim = f"ø{g.get('b_cm') or g.get('h_cm')} cm" if sh == "circular" else f"{g.get('b_cm')}x{g.get('h_cm')} cm"
        extra = f" ({g['fundacao_subtipo']})" if g.get("fundacao_subtipo") else ""
        return f"{sh} {dim}{extra} @ ({g.get('x_cm')}, {g.get('y_cm')})"
    if t == "laje":
        return f"{g.get('subtipo')} h={g.get('espessura_cm')} cm"
    if t == "escada":
        return f"Escada {g.get('escada_grupo', '')}"
    if t in ("bloco", "sapata"):
        return g.get("estacas") or t
    if t == "barra":
        return f"{g.get('de')}->{g.get('para')} L={g.get('comprimento_cm')} cm"
    return ""


def search_elements(
    drv: Optional[EberickDriver] = None,
    floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    include_sublevels: bool = True,
    name: Optional[str] = None,
    regex: Optional[str] = None,
    elem_types: Optional[List[str]] = None,
    crq_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Busca elementos estruturais (rodados ou não!) em todos os pavimentos ou em pavimentos/subníveis
    específicos, filtrando por nome, regex opcional e/ou tipo de elemento.
    """
    want_types = _normalize_types(elem_types)
    pat = re.compile(regex, re.I) if regex else None
    floors_meta = _list_floors_from_tree(drv) if (drv is not None and not crq_files) else []

    raw_els, warnings = _collect_launched_elements(
        drv=drv,
        floors_meta=floors_meta,
        target_floors=floors,
        sublevel=sublevel,
        include_sublevels=include_sublevels,
        crq_files=crq_files,
        want_types=want_types,
        exact_name=name if not regex else None,
    )

    matches = []
    for el in raw_els:
        if want_types is not None and el["tipo"] not in want_types:
            continue
        if not _name_matches(el["nome"], name, pat):
            continue
        matches.append({
            "pavimento": el["pavimento"],
            "subnivel": el["subnivel"],
            "nome": el["nome"],
            "tipo": el["tipo"],
            "processado": el.get("processado", False),
            "resumo_geometria": _summarize_geometry(el),
            "geometria": el["geometria"],
            "cargas": el["cargas"],
        })

    return {
        "projeto": drv.get_project_name() if drv is not None else "(offline CRQ)",
        "filtros": {
            "floors": floors,
            "sublevel": sublevel,
            "name": name,
            "regex": regex,
            "types": sorted(want_types) if want_types else None,
        },
        "count": len(matches),
        "elementos": matches,
        "warnings": warnings,
    }


def _compute_metrics_and_filter(
    el: Dict[str, Any],
    res_data: Optional[Dict[str, Any]],
    deflection_rows: Optional[List[Dict[str, Any]]],
    diag_els_rows: Optional[List[Dict[str, Any]]],
    wanted_fields: Set[str],
) -> Dict[str, Any]:
    """Monta o dicionário normalizado de saída aplicando o filtro `--fields` solicitado."""
    out: Dict[str, Any] = {
        "pavimento": el["pavimento"],
        "subnivel": el["subnivel"],
        "nome": el["nome"],
        "tipo": el["tipo"],
        "processado": bool(el.get("processado", False) and (res_data is not None or deflection_rows)),
    }

    if "geometria" in wanted_fields:
        out["geometria"] = el["geometria"]
    if "cargas" in wanted_fields:
        out["cargas"] = el["cargas"]

    t = el["tipo"]
    barras: Any = None
    bitolas: Any = None
    taxa: Any = None
    esforco: Any = None
    erros: List[str] = []

    if t in ("pilar", "pilar_fundacao") and res_data:
        lances = res_data.get("lances") or []
        fds = [l["Fd_tf"] for l in lances if l.get("Fd_tf") is not None]
        taxas = [l["taxa_armadura_pct"] for l in lances if l.get("taxa_armadura_pct") is not None]
        esbs = [l["esbeltez"] for l in lances if l.get("esbeltez") is not None]
        mrds = [l["Mrd_Msd"] for l in lances if l.get("Mrd_Msd") is not None]
        for l in lances:
            if l.get("erro"):
                erros.append(f"{l['lance']}: {l['erro']}")
        barras = [
            {"lance": l["lance"], "barras": l.get("barras"), "estribo": l.get("estribo"), "As_efetivo_cm2": l.get("As_efetivo_cm2")}
            for l in lances
        ]
        bitolas = [
            {
                "lance": l["lance"],
                "armadura_B": l["armadura_B"]["permitidas"],
                "armadura_H": l["armadura_H"]["permitidas"],
                "estribo": l["estribo_opcoes"]["permitidas"],
            }
            for l in lances
        ]
        taxa = {
            "taxa_max_pct": max(taxas) if taxas else None,
            "por_lance": [{"lance": l["lance"], "taxa_pct": l.get("taxa_armadura_pct"), "As_efetivo_cm2": l.get("As_efetivo_cm2")} for l in lances],
        }
        esforco = {
            "Fd_max_tf": max(fds) if fds else None,
            "esbeltez_max": max(esbs) if esbs else None,
            "Mrd_Msd_min": min(mrds) if mrds else None,
            "por_lance": [{"lance": l["lance"], "Fd_tf": l.get("Fd_tf"), "esbeltez": l.get("esbeltez"), "Mrd_Msd": l.get("Mrd_Msd")} for l in lances],
        }

    elif t == "viga" and res_data:
        barras = {
            "positivas": [{"trecho": v["trecho"], "selecionada": v["as_positiva"]["selecionada"], "porta_estribo": v["as_superior"]["selecionada"]} for v in res_data.get("vaos", [])],
            "negativas": [{"apoio": n["apoio"], "selecionada": n["as_neg_superior"]["selecionada"]} for n in res_data.get("nos", []) if n["as_neg_superior"]["selecionada"]],
            "estribos": [{"trecho": c["trecho_idx"], "estribo": c["estribo"]["selecionada"], "ramos": c["ramos"]["selecionada"]} for c in res_data.get("cisalhamento", [])],
        }
        bitolas = {
            "positivas": [{"trecho": v["trecho"], "permitidas": v["as_positiva"]["permitidas"], "porta_estribo": v["as_superior"]["permitidas"]} for v in res_data.get("vaos", [])],
            "negativas": [{"apoio": n["apoio"], "permitidas": n["as_neg_superior"]["permitidas"]} for n in res_data.get("nos", []) if n["as_neg_superior"]["permitidas"]],
            "estribos": [{"trecho": c["trecho_idx"], "permitidas": c["estribo"]["permitidas"], "ramos": c["ramos"]["permitidas"]} for c in res_data.get("cisalhamento", [])],
        }
        calc = res_data.get("esforcos_calculo_html")
        if calc:
            mds = [abs(x["Md_kgfm"]) for x in (calc.get("vaos") or []) + (calc.get("nos") or []) if x.get("Md_kgfm") is not None]
            vds = [x["Vd_tf"] for x in (calc.get("cisalhamento") or []) if x.get("Vd_tf") is not None]
            txs = [x["taxa_armadura_pct"] for x in (calc.get("vaos") or []) + (calc.get("nos") or []) if x.get("taxa_armadura_pct") is not None]
            esforco = {"Md_max_kgfm": max(mds) if mds else None, "Vd_max_tf": max(vds) if vds else None, "html_detalhe": calc}
            taxa = {"taxa_max_pct": max(txs) if txs else None}

    elif t == "laje" and res_data:
        if res_data.get("erro"):
            erros.append(res_data["erro"])
        pos = (res_data.get("esforcos") or {}).get("positivos") or {}
        mdx = (pos.get("X") or {}).get("Md_kgfm_m")
        mdy = (pos.get("Y") or {}).get("Md_kgfm_m")
        asx = (pos.get("X") or {}).get("As_calc_cm2_m")
        asy = (pos.get("Y") or {}).get("As_calc_cm2_m")
        barras = {
            "armadura_pos_X": res_data["armadura_pos_X"]["selecionada"],
            "armadura_pos_Y": res_data["armadura_pos_Y"]["selecionada"],
        }
        bitolas = {
            "armadura_pos_X": res_data["armadura_pos_X"]["permitidas"],
            "armadura_pos_Y": res_data["armadura_pos_Y"]["permitidas"],
        }
        mds = [abs(m) for m in (mdx, mdy) if m is not None]
        esforco = {"Md_pos_max_kgfm_m": max(mds) if mds else None, "Mdx_kgfm_m": mdx, "Mdy_kgfm_m": mdy}
        taxa = {"As_calc_X_cm2_m": asx, "As_calc_Y_cm2_m": asy}

    elif t == "escada" and res_data:
        if res_data.get("erro"):
            erros.append(res_data["erro"])
        esforco = res_data.get("esforcos")

    elif t in ("bloco", "sapata") and res_data:
        if res_data.get("erro"):
            erros.append(res_data["erro"])
        esforco = {"F_tf": res_data.get("F_tf"), "cargas_html": res_data.get("cargas_html")}
        barras = res_data.get("armaduras")

    # Deflection metrics (from Deslocamentos Alt+X / GDWG DXF + Diagnostico_estrutura.html!)
    im_max = dif_max = tot_max = None
    excessivo = False
    if deflection_rows:
        ims = [abs(r["imediato_recalculado_cm"]) for r in deflection_rows if r.get("imediato_recalculado_cm") is not None]
        difs = [abs(r["diferido_cm"]) for r in deflection_rows if r.get("diferido_cm") is not None]
        tots = [abs(r["total_cm"]) for r in deflection_rows if r.get("total_cm") is not None]
        im_max = max(ims) if ims else None
        dif_max = max(difs) if difs else None
        tot_max = max(tots) if tots else None
        excessivo = any(r.get("excessivo") for r in deflection_rows)
        if excessivo:
            erros.append(f"Flecha excessiva detectada (total máx = {tot_max} cm)")
    elif diag_els_rows:
        tots = [abs(r["flecha_cm"]) for r in diag_els_rows if r.get("flecha_cm") is not None]
        tot_max = max(tots) if tots else None
        excessivo = len(diag_els_rows) > 0

    if "barras" in wanted_fields:
        out["barras"] = barras
    if "bitolas" in wanted_fields:
        out["bitolas_permitidas"] = bitolas
    if "taxa_armadura" in wanted_fields:
        out["taxa_armadura"] = taxa
    if "esforco_max" in wanted_fields:
        out["esforco_max"] = esforco
    if "flecha_imediata_max" in wanted_fields:
        out["flecha_imediata_max_cm"] = im_max
    if "flecha_diferida_max" in wanted_fields:
        out["flecha_diferida_max_cm"] = dif_max
    if "flecha_total_max" in wanted_fields:
        out["flecha_total_max_cm"] = tot_max
    if "flechas" in wanted_fields:
        out["flechas"] = {
            "flecha_imediata_max_cm": im_max,
            "flecha_diferida_max_cm": dif_max,
            "flecha_total_max_cm": tot_max,
            "excessiva": excessivo,
            "por_vao_dxf": deflection_rows or [],
            "alertas_diagnostico_els": diag_els_rows or [],
        }
    if "erro" in wanted_fields:
        out["erros"] = erros

    if not out["processado"] and (wanted_fields & _RESULT_FIELDS):
        out["nota"] = "Elemento ainda não processado/dimensionado (ou em subnível sem janela de dimensionamento); apenas geometria/cargas lançadas disponíveis."

    return out


def get_element_info(
    drv: Optional[EberickDriver] = None,
    name: Optional[str] = None,
    regex: Optional[str] = None,
    floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    include_sublevels: bool = False,
    elem_types: Optional[List[str]] = None,
    fields: Optional[List[str]] = None,
    project_dir: Optional[str] = None,
    crq_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Lê informações detalhadas de um elemento específico (por `name` ou `regex`) ou de todos
    os elementos de um pavimento/subnível, retornando apenas os `--fields` desejados.

    Otimizado para velocidade: abre e lê NO EBERICK apenas os elementos efetivamente
    encontrados pelo filtro (ex.: buscar `V7` na `Laje 1` lê somente `V7` em ~2s!).
    """
    wanted_fields = _normalize_fields(fields)
    want_types = _normalize_types(elem_types)
    pat = re.compile(regex, re.I) if regex else None
    need_results = bool(wanted_fields & _RESULT_FIELDS) and (drv is not None) and (not crq_files)
    need_deflections = bool(wanted_fields & _DEFLECTION_FIELDS) and (drv is not None) and (not crq_files)

    floors_meta = _list_floors_from_tree(drv) if (drv is not None and not crq_files) else []
    docs_dir = find_project_docs_dir(project_dir) if project_dir else None

    # Pre-load Diagnostico ELS alerts if project_dir provided
    diag_els_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    if docs_dir and os.path.exists(os.path.join(docs_dir, "Diagnostico_estrutura.html")):
        try:
            diag = parse_diagnostico_html(os.path.join(docs_dir, "Diagnostico_estrutura.html"))
            for fl_row in diag.get("flechas_els") or []:
                key = (fl_row.get("pavimento", "").strip().lower(), fl_row["elemento"].strip().split()[0].upper())
                diag_els_by_key.setdefault(key, []).append(fl_row)
        except Exception:
            pass

    raw_els, warnings = _collect_launched_elements(
        drv=drv,
        floors_meta=floors_meta,
        target_floors=floors,
        sublevel=sublevel,
        include_sublevels=include_sublevels or bool(sublevel),
        crq_files=crq_files,
        want_types=want_types,
        exact_name=name if not regex else None,
    )

    matched = [
        el for el in raw_els
        if (want_types is None or el["tipo"] in want_types) and _name_matches(el["nome"], name, pat)
    ]

    # Batch targeted live reads ONLY for matched processed elements!
    pillar_results: Dict[str, Dict[str, Any]] = {}
    beam_results: Dict[Tuple[str, str], Dict[str, Any]] = {}
    slab_results: Dict[Tuple[str, str], Dict[str, Any]] = {}
    deflections_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    if need_results and matched:
        include_alts = "bitolas" in wanted_fields
        # 1. Pillars (all matched pillars in a single pass through Pilares em prumada!)
        pil_names = {el["nome"] for el in matched if el["tipo"] in ("pilar", "pilar_fundacao") and el.get("processado")}
        if pil_names:
            try:
                pr = extract_pillars_prumada(drv, only_names=pil_names, include_alternatives=include_alts)
                for p in pr.get("pilares", []):
                    pillar_results[p["pilar"].strip().upper()] = p
            except Exception as e:
                warnings.append(f"Resultados de pilares: {e}")

        # 2. Beams grouped by floor
        beams_by_floor: Dict[str, Set[str]] = {}
        for el in matched:
            if el["tipo"] == "viga" and el.get("processado") and el["pavimento"]:
                beams_by_floor.setdefault(el["pavimento"], set()).add(el["nome"])
        for fl_name, bnames in beams_by_floor.items():
            if wanted_fields & {"barras", "bitolas", "taxa_armadura", "esforco_max", "erro"}:
                try:
                    br = extract_beams_floor(drv, fl_name, docs_dir=docs_dir, only_names=bnames, include_alternatives=include_alts)
                    for b in br.get("vigas", []):
                        beam_results[(fl_name.lower(), b["viga"].strip().upper())] = b
                except Exception as e:
                    warnings.append(f"Resultados de vigas ({fl_name}): {e}")
            if need_deflections:
                try:
                    dr = extract_beam_deflections_floor(drv, fl_name)
                    if dr.get("disponivel") and dr.get("tabela_dxf"):
                        for row in dr["tabela_dxf"].get("linhas", []):
                            key = (fl_name.lower(), row["viga"].strip().upper())
                            deflections_by_key.setdefault(key, []).append(row)
                    elif dr.get("aviso"):
                        warnings.append(f"Deslocamentos ({fl_name}): {dr['aviso']}")
                except Exception as e:
                    warnings.append(f"Deslocamentos ({fl_name}): {e}")

        # 3. Slabs grouped by floor
        slabs_by_floor: Dict[str, Set[str]] = {}
        for el in matched:
            if el["tipo"] == "laje" and el.get("processado") and el["pavimento"]:
                slabs_by_floor.setdefault(el["pavimento"], set()).add(el["nome"])
        for fl_name, snames in slabs_by_floor.items():
            try:
                sr = extract_slabs_floor(drv, fl_name, docs_dir=docs_dir, only_names=snames, include_alternatives=include_alts)
                for s in sr.get("lajes", []):
                    slab_results[(fl_name.lower(), s["laje"].strip().upper())] = s
            except Exception as e:
                warnings.append(f"Resultados de lajes ({fl_name}): {e}")

    # Assemble final filtered records
    out_els = []
    for el in matched:
        fl_low = (el["pavimento"] or "").lower()
        nm_up = el["nome"].strip().upper()
        t = el["tipo"]
        res_data = None
        if t in ("pilar", "pilar_fundacao"):
            res_data = pillar_results.get(nm_up)
        elif t == "viga":
            res_data = beam_results.get((fl_low, nm_up))
        elif t == "laje":
            res_data = slab_results.get((fl_low, nm_up))
        elif t == "escada":
            res_data = el.get("_cached_escada")
        elif t in ("bloco", "sapata"):
            res_data = el.get("_cached_fundacao")

        out_els.append(
            _compute_metrics_and_filter(
                el=el,
                res_data=res_data,
                deflection_rows=deflections_by_key.get((fl_low, nm_up)),
                diag_els_rows=diag_els_by_key.get((fl_low, nm_up)),
                wanted_fields=wanted_fields,
            )
        )

    return {
        "projeto": drv.get_project_name() if drv is not None else "(offline CRQ)",
        "fields": sorted(wanted_fields),
        "count": len(out_els),
        "elementos": out_els,
        "warnings": warnings,
    }

