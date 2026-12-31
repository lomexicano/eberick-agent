# -*- coding: utf-8 -*-
"""
eberick_agent.mcp_server - Servidor MCP local (stdio) para o AltoQi Eberick.

Expõe todas as capacidades offline (análise IFC, extração de plantas DXF/PNG,
geometria de .CRQ, busca nos 9.764+ controles mapeados) e online (criação de
edificação, pavimentos, alinhamento e plano de corte de IFC, janela Desenho,
escadas, configurações e comandos CAD nativos) como ferramentas tipadas MCP.
"""
import json
import os
from typing import Any, Dict, List, Optional

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer

from eberick_agent.core.crq_parser import parse_crq_beams
from eberick_agent.core.ifc_analyzer import IFCAnalyzer

mcp = _MCPServer("eberick")

SCHEMAS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schemas")


def _drv():
    """Conecta à instância aberta do AltoQi Eberick."""
    from eberick_agent.core.driver import EberickDriver
    drv = EberickDriver()
    drv.connect(quiet=True)
    return drv


def _load_schema(filename: str) -> Dict[str, Any]:
    path = os.path.join(SCHEMAS_DIR, filename)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ==============================================================================
# 1. FERRAMENTAS OFFLINE (não precisam do Eberick aberto)
# ==============================================================================

@mcp.tool()
def eberick_ifc_inspect(ifc_path: str) -> Dict[str, Any]:
    """[Offline] Retorna resumo completo de um arquivo .ifc: schema, unidades, projeto,
    pavimentos (níveis em m/cm e pés-direitos) e contagem de classes IFC."""
    return IFCAnalyzer(ifc_path).inspect_summary()


@mcp.tool()
def eberick_ifc_storeys(ifc_path: str) -> Dict[str, Any]:
    """[Offline] Extrai os níveis de pavimentos (nomes, elevação em m/cm, pé-direito e
    contagem de paredes/lajes/vigas/aberturas) de um arquivo .ifc."""
    an = IFCAnalyzer(ifc_path)
    return {"file": an.ifc_path, "storeys": an.get_storeys()}


@mcp.tool()
def eberick_ifc_elements(
    ifc_path: str,
    storey: Optional[str] = None,
    element_type: str = "all",
    min_wall_thickness_cm: float = 7.0,
) -> Dict[str, Any]:
    """[Offline] Extrai geometria (cm), dimensões, aberturas e materiais de elementos de um .ifc.
    element_type: 'all' | 'walls' | 'slabs' | 'beams' | 'columns' | 'stairs' | 'openings' | 'spaces'."""
    an = IFCAnalyzer(ifc_path)
    t = element_type.strip().lower()
    if t == "all":
        return an.extract_storey_plan_data(storey=storey, min_wall_thickness_cm=min_wall_thickness_cm)
    if t == "walls":
        items = an.extract_walls(storey=storey, min_thickness_cm=min_wall_thickness_cm)
        return {"file": an.ifc_path, "storey": storey, "count": len(items), "walls": items}
    if t == "slabs":
        items = an.extract_slabs(storey=storey)
        return {"file": an.ifc_path, "storey": storey, "count": len(items), "slabs": items}
    if t in ("beams", "columns"):
        bc = an.extract_beams_and_columns(storey=storey)
        return {"file": an.ifc_path, "storey": storey, "count": len(bc[t]), t: bc[t]}
    if t == "stairs":
        items = an.extract_stairs(storey=storey)
        return {"file": an.ifc_path, "storey": storey, "count": len(items), "stairs": items}
    if t == "openings":
        items = an.extract_openings_standalone(storey=storey)
        return {"file": an.ifc_path, "storey": storey, "count": len(items), "openings": items}
    if t == "spaces":
        items = an.extract_spaces(storey=storey)
        return {"file": an.ifc_path, "storey": storey, "count": len(items), "spaces": items}
    raise ValueError(f"element_type inválido: {element_type}")


@mcp.tool()
def eberick_ifc_extract_plan(
    ifc_path: str,
    out_dxf: str,
    storey: Optional[str] = None,
    out_png: Optional[str] = None,
    unit: str = "cm",
    origin_zero: bool = False,
    min_wall_thickness_cm: float = 7.0,
    include_axes: bool = True,
    include_labels: bool = False,
) -> Dict[str, Any]:
    """[Offline] Extrai planta baixa 2D limpa em DXF R2007 (compatível com AltoQi Eberick)
    e opcionalmente prévia PNG de um pavimento do .ifc."""
    an = IFCAnalyzer(ifc_path)
    data = an.extract_storey_plan_data(storey=storey, min_wall_thickness_cm=min_wall_thickness_cm)
    res: Dict[str, Any] = {
        "dxf": an.export_floor_plan_dxf(
            out_dxf,
            storey=storey,
            min_wall_thickness_cm=min_wall_thickness_cm,
            unit=unit,
            origin_zero=origin_zero,
            include_axes=include_axes,
            include_labels=include_labels,
            plan_data=data,
        )
    }
    if out_png:
        res["png"] = an.export_floor_plan_png(
            out_png, storey=storey, min_wall_thickness_cm=min_wall_thickness_cm, plan_data=data
        )
    return res


@mcp.tool()
def eberick_crq_beams(crq_path: str) -> Dict[str, Any]:
    """[Offline] Extrai os eixos geométricos reais e pontos médios das vigas de um arquivo .crq
    (somando excentricidades 644..647 aos centros dos apoios 100/101)."""
    return parse_crq_beams(crq_path)


@mcp.tool()
def eberick_presize_from_ifc(
    ifc_path: str,
    mode: str = "frame",
    target_span_cm: float = 400.0,
    beam_ratio: float = 10.0,
    round_h_cm: float = 5.0,
    fck_mpa: float = 25.0,
    storey: Optional[str] = None,
    min_wall_thickness_cm: float = 7.0,
    live_load_kgf_m2: float = 150.0,
    rev_load_kgf_m2: float = 100.0,
    out_crq_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """[Offline] Pré-dimensiona pilares, vigas e lajes a partir de um .ifc.
    mode: 'frame' (pórtico/esforços diretos ELU+ELS NBR 6118) ou 'ratio' (rápido L/10, L/12).
    target_span_cm: vão usual entre pilares (ex.: 300, 400, 500, 600 cm).
    Se out_crq_dir for informado, gera diretamente os arquivos .crq por pavimento."""
    from eberick_agent.core.presizer import (
        export_presized_model_to_crq,
        load_model_from_ifc,
        place_pillars_on_model,
        presize_model,
    )
    model = load_model_from_ifc(
        ifc_path,
        storey_filter=storey,
        min_wall_thickness_cm=min_wall_thickness_cm,
        default_live_load_kgf_m2=live_load_kgf_m2,
        default_rev_load_kgf_m2=rev_load_kgf_m2,
    )
    place_pillars_on_model(model, target_span_cm=target_span_cm)
    report = presize_model(
        model,
        mode=mode,
        target_span_cm=target_span_cm,
        beam_ratio=beam_ratio,
        round_h_cm=round_h_cm,
        fck_mpa=fck_mpa,
    )
    if out_crq_dir:
        report["exported_crq"] = export_presized_model_to_crq(model, out_crq_dir)
    return report


@mcp.tool()
def eberick_presize_from_dxf(
    dxf_paths: List[str],
    floor_names: Optional[List[str]] = None,
    floor_height_cm: float = 300.0,
    unit: str = "auto",
    mode: str = "frame",
    target_span_cm: float = 400.0,
    beam_ratio: float = 10.0,
    round_h_cm: float = 5.0,
    fck_mpa: float = 25.0,
    live_load_kgf_m2: float = 150.0,
    rev_load_kgf_m2: float = 100.0,
    out_crq_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """[Offline] Pré-dimensiona pilares, vigas e lajes a partir de uma ou mais plantas .dxf.
    mode: 'frame' (esforços diretos ELU+ELS) ou 'ratio' (rápido L/10, L/12).
    target_span_cm: vão usual entre pilares (ex.: 300, 400, 500, 600 cm)."""
    from eberick_agent.core.presizer import (
        export_presized_model_to_crq,
        load_model_from_dxf,
        place_pillars_on_model,
        presize_model,
    )
    model = load_model_from_dxf(
        dxf_paths,
        floor_names=floor_names,
        floor_height_cm=floor_height_cm,
        unit=unit,
        default_live_load_kgf_m2=live_load_kgf_m2,
        default_rev_load_kgf_m2=rev_load_kgf_m2,
    )
    place_pillars_on_model(model, target_span_cm=target_span_cm)
    report = presize_model(
        model,
        mode=mode,
        target_span_cm=target_span_cm,
        beam_ratio=beam_ratio,
        round_h_cm=round_h_cm,
        fck_mpa=fck_mpa,
    )
    if out_crq_dir:
        report["exported_crq"] = export_presized_model_to_crq(model, out_crq_dir)
    return report


@mcp.tool()
def eberick_schema_search(query: str) -> Dict[str, Any]:
    """[Offline] Busca por palavra-chave nos 290 comandos CAD e 41 janelas de configuração
    mapeados (9.764+ controles)."""
    q = query.strip().lower()
    dialogs = _load_schema("dialogs_schema.json").get("comandos", [])
    configs = _load_schema("configs_schema.json").get("configuracoes", [])
    cmds = [
        {
            "comando": c["comando"],
            "categoria": c["categoria"],
            "descricao": c["descricao"],
            "dialogo": (c.get("dialogo") or {}).get("title"),
            "prompt": c.get("prompt_rodape"),
        }
        for c in dialogs
        if q in f"{c.get('categoria','')} {c.get('comando','')} {c.get('descricao','')} {c.get('prompt_rodape','')} {(c.get('dialogo') or {}).get('title','')}".lower()
    ]
    cfgs = [
        {
            "grupo": cfg["grupo"],
            "item": cfg["item"],
            "dialogo": (cfg.get("dialogo") or {}).get("title"),
            "abas": [t.get("name", "") for t in (cfg.get("dialogo") or {}).get("tabs", [])],
        }
        for cfg in configs
        if q in f"{cfg.get('grupo','')} {cfg.get('item','')} {(cfg.get('dialogo') or {}).get('title','')}".lower()
    ]
    return {"query": query, "comandos": cmds[:25], "configuracoes": cfgs[:25]}


# ==============================================================================
# 2. FERRAMENTAS ONLINE (interagem ao vivo com o AltoQi Eberick aberto)
# ==============================================================================

@mcp.tool()
def eberick_status() -> Dict[str, Any]:
    """Retorna status ao vivo do Eberick: título, projeto aberto, prompt atual, abas e diálogos abertos."""
    drv = _drv()
    return {
        "pid": drv.pid,
        "window_title": drv.get_window_title(),
        "project_open": drv.is_project_open(),
        "project_name": drv.get_project_name(),
        "prompt": drv.get_prompt(),
        "open_tabs": [t for t, _ in drv.list_croqui_tabs()],
        "open_dialogs": [{"hwnd": h, "title": t, "class": c} for h, t, c in drv.list_dialogs()],
    }


@mcp.tool()
def eberick_tree() -> List[Dict[str, Any]]:
    """Lê a árvore completa da janela 'Edificação' (pavimentos, croquis, desenhos, modelos 3D)."""
    return _drv().read_edificacao_tree()


@mcp.tool()
def eberick_project_new(
    name: str,
    directory: Optional[str] = None,
    floors: Optional[List[Dict[str, Any]]] = None,
    estado: str = "Acre (AC)",
    municipio: str = "Acrelândia",
    tipo: str = "Residencial",
    categoria: str = "Multifamiliar / Condomínios",
    iniciativa: str = "Privada",
    apply: bool = False,
) -> Dict[str, Any]:
    """Cria uma nova edificação no assistente 'Nova edificação' (3 passos).
    floors: lista opcional de dicts {'name': str, 'height': float_cm, 'rep': int}.
    Por segurança, dry-run por padrão; passe apply=True para finalizar a criação."""
    return _drv().create_new_project(
        name=name,
        directory=directory,
        floors=floors,
        estado=estado,
        municipio=municipio,
        tipo=tipo,
        categoria=categoria,
        iniciativa=iniciativa,
        apply=apply,
    )


@mcp.tool()
def eberick_floors_list() -> Dict[str, Any]:
    """Lê todos os pavimentos (nomes, alturas, níveis, nível do solo), subníveis intermediários
    (ex.: 'Croqui (altura 158.8)') e quais categorias já estão processadas em cada pavimento."""
    from eberick_agent.core.element_query import list_floors_detailed
    return list_floors_detailed(_drv())


@mcp.tool()
def eberick_elements_find(
    floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    include_sublevels: bool = True,
    name: Optional[str] = None,
    regex: Optional[str] = None,
    types: Optional[List[str]] = None,
    crq_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Busca elementos estruturais (rodados OU ainda não processados!) em todos os pavimentos/subníveis
    ou em pavimentos específicos, filtrando por nome, regex opcional e/ou tipo (viga, pilar,
    pilar_fundacao, laje, escada, bloco, sapata, fundacao, barra). Se crq_files for informado, roda 100% offline."""
    from eberick_agent.core.element_query import search_elements
    return search_elements(
        drv=None if crq_files else _drv(),
        floors=floors,
        sublevel=sublevel,
        include_sublevels=include_sublevels,
        name=name,
        regex=regex,
        elem_types=types,
        crq_files=crq_files,
    )


@mcp.tool()
def eberick_elements_get(
    name: Optional[str] = None,
    regex: Optional[str] = None,
    floors: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    include_sublevels: bool = False,
    types: Optional[List[str]] = None,
    fields: Optional[List[str]] = None,
    project_dir: Optional[str] = None,
    crq_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Lê informações detalhadas de um elemento pelo nome (ou de todos os elementos de um pavimento/subnível),
    funcionando para elementos rodados ou não. Permite escolher apenas os `fields` desejados:
    ['geometria', 'cargas', 'barras', 'bitolas', 'taxa_armadura', 'esforco_max', 'flechas',
     'flecha_imediata_max', 'flecha_diferida_max', 'flecha_total_max', 'erro'] (ou ['all'])."""
    from eberick_agent.core.element_query import get_element_info
    return get_element_info(
        drv=None if crq_files else _drv(),
        name=name,
        regex=regex,
        floors=floors,
        sublevel=sublevel,
        include_sublevels=include_sublevels,
        elem_types=types,
        fields=fields,
        project_dir=project_dir,
        crq_files=crq_files,
    )


@mcp.tool()
def eberick_floors_add(
    ref_floor: str,
    name: str,
    height_cm: float,
    position: str = "above",
    apply: bool = False,
) -> Dict[str, Any]:
    """Adiciona um novo pavimento acima ('above') ou abaixo ('below') de ref_floor. Dry-run sem apply=True."""
    return _drv().add_floor(ref_floor=ref_floor, name=name, height=height_cm, position=position, apply=apply)


@mcp.tool()
def eberick_floors_add_intermediate(
    floor: str,
    height_cm: float,
    copy_pillars: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """Insere um nível intermediário em `floor` (altura em cm relativa ao pavimento inferior).
    copy_pillars=False responde 'Não' ao diálogo de pilares nascendo no pavimento."""
    return _drv().add_intermediate_level(floor=floor, height=height_cm, copy_pillars=copy_pillars, apply=apply)


@mcp.tool()
def eberick_floors_import_crq(floor: str, crq_path: str, apply: bool = True) -> Dict[str, Any]:
    """Importa um arquivo .crq para o pavimento especificado no Eberick."""
    return _drv().import_croqui(floor_name=floor, crq_path=crq_path, apply=apply)


@mcp.tool()
def eberick_floors_export_crq(floor: str, crq_path: str, apply: bool = True) -> Dict[str, Any]:
    """Exporta o croqui do pavimento especificado para .crq."""
    return _drv().export_croqui(floor_name=floor, crq_path=crq_path, apply=apply)


@mcp.tool()
def eberick_ifc_list() -> Dict[str, Any]:
    """Lista os modelos 3D/IFC vinculados em 'Modelos 3D' no projeto aberto."""
    return _drv().list_ifc_models()


@mcp.tool()
def eberick_ifc_link(ifc_path: str, apply: bool = True) -> Dict[str, Any]:
    """Vincula um arquivo .ifc ao projeto aberto ('Arquivo -> Interoperabilidade BIM -> Vincular modelo 3D...')."""
    return _drv().link_ifc(ifc_path=ifc_path, apply=apply)


@mcp.tool()
def eberick_ifc_align(
    model_name: Optional[str] = None,
    dx_cm: Optional[float] = None,
    dy_cm: Optional[float] = None,
    dz_cm: Optional[float] = None,
    angle_deg: Optional[float] = None,
    from_ifc: Optional[List[float]] = None,
    to_struct: Optional[List[float]] = None,
    from_ifc2: Optional[List[float]] = None,
    to_struct2: Optional[List[float]] = None,
    positioning: Optional[str] = None,
    reset: bool = False,
    inspect_only: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """Alinha um modelo IFC vinculado à estrutura via 'Localização' (X, Y, Z em cm e Rotação em graus).
    Aceita deslocamento direto, 1 ponto de referência (from_ifc/to_struct) ou 2 pontos (auto-rotação + verificação de escala).
    Dry-run 100% seguro sem apply=True."""
    return _drv().align_ifc(
        model_name=model_name,
        dx=dx_cm,
        dy=dy_cm,
        dz=dz_cm,
        angle=angle_deg,
        positioning=positioning,
        from_ifc=tuple(from_ifc) if from_ifc else None,
        to_struct=tuple(to_struct) if to_struct else None,
        from_ifc2=tuple(from_ifc2) if from_ifc2 else None,
        to_struct2=tuple(to_struct2) if to_struct2 else None,
        reset=reset,
        inspect_only=inspect_only,
        apply=apply,
    )


@mcp.tool()
def eberick_ifc_cut_plane(
    model_name: Optional[str] = None,
    scope: Optional[str] = None,
    groups: Optional[List[str]] = None,
    exclude_groups: Optional[List[str]] = None,
    floors: Optional[List[str]] = None,
    cut_overrides: Optional[Dict[str, Dict[str, float]]] = None,
    inspect_only: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """Inspeciona ou gera plantas de referência 2D nativas via 'Plano de corte...' do modelo IFC vinculado.
    cut_overrides ex.: {'Baldrame': {'sup': 150, 'inf': -30}}. Dry-run sem apply=True."""
    return _drv().ifc_cut_plane(
        model_name=model_name,
        scope=scope,
        groups=groups,
        exclude_groups=exclude_groups,
        floors=floors,
        cut_overrides=cut_overrides,
        inspect_only=inspect_only,
        apply=apply,
    )


@mcp.tool()
def eberick_desenho_import_dxf(
    floor: str,
    dxf_path: str,
    scale_mode: str = "auto",
    orig_scale: str = "1:1",
    orig_unit: str = "Centímetros",
    layer_mode: str = "keep",
    target_layer: str = "Arquitetura",
    origin_xy: Optional[List[float]] = None,
    apply: bool = True,
) -> Dict[str, Any]:
    """Importa um arquivo .dxf/.dwg na janela 'Desenho-<floor>' (sob Croqui -> Forma -> Desenho).
    Padrão: scale_mode='auto', orig_scale='1:1', orig_unit='Centímetros' (escala 1:1 exata em cm)."""
    return _drv().import_dxf_to_desenho(
        floor_name=floor,
        dxf_path=dxf_path,
        scale_mode=scale_mode,
        orig_scale=orig_scale,
        orig_unit=orig_unit,
        layer_mode=layer_mode,
        target_layer=target_layer,
        origin_xy=tuple(origin_xy) if origin_xy else None,
        apply=apply,
    )


@mcp.tool()
def eberick_stair_launch(
    floor_top: str,
    stair_name: str,
    pt_apoio: List[float],
    pt_base: List[float],
    floor_base: Optional[str] = None,
    pt_lat1: Optional[List[float]] = None,
    pt_lat2: Optional[List[float]] = None,
    guide_lat1: Optional[List[List[float]]] = None,
    guide_lat2: Optional[List[List[float]]] = None,
    flight_name: Optional[str] = None,
    grupo: Optional[str] = None,
    tipo_secao: Optional[str] = None,
    espessura: Optional[float] = None,
    revestimento: Optional[float] = None,
    acidental: Optional[float] = None,
    piso: Optional[float] = None,
    espelho: Optional[float] = None,
    primeira_face: Optional[float] = None,
    lateral_width: float = 0.0,
    clear_extra: bool = False,
    clear_temp: bool = False,
    auto_adjust: bool = True,
) -> Dict[str, Any]:
    """Lança um lance de escada completo por coordenadas ('Fundo plano', 'Plissada' ou 'Rampa').
    Suporta linhas guia temporárias guide_lat1=[[x1,y1],[x2,y2]] criadas e apagadas automaticamente."""
    return _drv().launch_stair_flight(
        floor_top=floor_top,
        stair_name=stair_name,
        pt_apoio=tuple(pt_apoio),
        pt_lat1=tuple(pt_lat1) if pt_lat1 else None,
        pt_lat2=tuple(pt_lat2) if pt_lat2 else None,
        pt_base=tuple(pt_base),
        floor_base=floor_base,
        flight_name=flight_name,
        grupo=grupo,
        tipo=tipo_secao,
        espessura=espessura,
        piso=piso,
        espelho=espelho,
        primeira_face=primeira_face,
        revestimento=revestimento,
        acidental=acidental,
        lateral_width=lateral_width,
        clear_extra=clear_extra,
        clear_temp=clear_temp,
        guide_lat1=(tuple(guide_lat1[0]), tuple(guide_lat1[1])) if guide_lat1 else None,
        guide_lat2=(tuple(guide_lat2[0]), tuple(guide_lat2[1])) if guide_lat2 else None,
        adjust_steps=auto_adjust,
    )


@mcp.tool()
def eberick_stair_landing(
    floor: str,
    stair_name: str,
    pt_interior: List[float],
    landing_name: Optional[str] = None,
    grupo: Optional[str] = None,
    espessura: Optional[float] = None,
    elevacao: Optional[float] = None,
    revestimento: Optional[float] = None,
    acidental: Optional[float] = None,
    clear_extra: bool = False,
    clear_temp: bool = False,
    create_stair: bool = False,
) -> Dict[str, Any]:
    """Lança um patamar de escada ('patamar') em um ponto interior do pavimento/nível intermediário."""
    return _drv().launch_stair_landing(
        floor=floor,
        stair_name=stair_name,
        pt_interior=tuple(pt_interior),
        landing_name=landing_name,
        grupo=grupo,
        espessura=espessura,
        elevacao=elevacao,
        revestimento=revestimento,
        acidental=acidental,
        clear_extra=clear_extra,
        clear_temp=clear_temp,
        create_stair=create_stair,
    )


@mcp.tool()
def eberick_ramp_launch(
    floor_top: str,
    pt_apoio: List[float],
    pt_base: List[float],
    floor_base: Optional[str] = None,
    sublevel_top: Optional[str] = None,
    pt_lat1: Optional[List[float]] = None,
    pt_lat2: Optional[List[float]] = None,
    guide_lat1: Optional[List[List[float]]] = None,
    guide_lat2: Optional[List[List[float]]] = None,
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
    """Lança uma rampa estrutural independente (`rampa` — laje inclinada R1, R2...) suportando
    todos os 13 tipos de laje do Eberick e linhas guia temporárias automáticas.
    Dry-run por padrão; passe apply=True para lançar ao vivo."""
    from eberick_agent.core.inclined import launch_ramp
    return launch_ramp(
        _drv(),
        floor_top=floor_top,
        floor_base=floor_base,
        sublevel_top=sublevel_top,
        pt_apoio=tuple(pt_apoio),
        pt_lat1=tuple(pt_lat1) if pt_lat1 else None,
        pt_lat2=tuple(pt_lat2) if pt_lat2 else None,
        guide_lat1=(tuple(guide_lat1[0]), tuple(guide_lat1[1])) if guide_lat1 else None,
        guide_lat2=(tuple(guide_lat2[0]), tuple(guide_lat2[1])) if guide_lat2 else None,
        cleanup_guides=cleanup_guides,
        pt_base=tuple(pt_base),
        name=name,
        tipo=tipo,
        ambiente=ambiente,
        grupo=grupo,
        acidental=acidental,
        revestimento=revestimento,
        espessura=espessura,
        ec=ec,
        ee=ee,
        enx=enx,
        eny=eny,
        enchimento_tipo=enchimento_tipo,
        enchimento_dim=enchimento_dim,
        vigota_tipo=vigota_tipo,
        vigota_arranjo=vigota_arranjo,
        vigota_altura=vigota_altura,
        clear_extra=clear_extra,
        clear_temp=clear_temp,
        lateral_width=lateral_width,
        apply=apply,
    )


@mcp.tool()
def eberick_inclined_beam_launch(
    floor_top: str,
    floor_base: str,
    from_node: Optional[str] = None,
    from_xy: Optional[List[float]] = None,
    to_node: Optional[str] = None,
    to_xy: Optional[List[float]] = None,
    sublevel_top: Optional[str] = None,
    sublevel_base: Optional[str] = None,
    kind: str = "concreto",
    name: Optional[str] = None,
    ambiente: Optional[str] = None,
    secao_tipo: Optional[str] = None,
    bw: Optional[float] = None,
    h: Optional[float] = None,
    bf: Optional[float] = None,
    hf: Optional[float] = None,
    material: Optional[str] = None,
    classe: Optional[str] = None,
    familia: Optional[str] = None,
    grupo_perfil: Optional[str] = None,
    secao_perfil: Optional[str] = None,
    rotacao: Optional[float] = None,
    elev_ini: Optional[float] = None,
    elev_fim: Optional[float] = None,
    carga_extra: Optional[float] = None,
    clear_extra: bool = False,
    clear_temp: bool = False,
    side_xy: Optional[List[float]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lança uma viga inclinada (`vigaincl` concreto | `vigagincl` genérica | `vigamincl` metálica)
    conectando um nó/pilar de floor_top a floor_base (aceita nomes como 'P1'/'P4' ou coordenadas XY).
    Dry-run por padrão; passe apply=True para lançar ao vivo."""
    from eberick_agent.core.inclined import launch_inclined_beam
    return launch_inclined_beam(
        _drv(),
        floor_top=floor_top,
        floor_base=floor_base,
        from_node=from_node,
        from_xy=tuple(from_xy) if from_xy else None,
        to_node=to_node,
        to_xy=tuple(to_xy) if to_xy else None,
        sublevel_top=sublevel_top,
        sublevel_base=sublevel_base,
        kind=kind,
        name=name,
        ambiente=ambiente,
        secao_tipo=secao_tipo,
        bw=bw,
        h=h,
        bf=bf,
        hf=hf,
        material=material,
        classe=classe,
        familia=familia,
        grupo_perfil=grupo_perfil,
        secao_perfil=secao_perfil,
        rotacao=rotacao,
        elev_ini=elev_ini,
        elev_fim=elev_fim,
        carga_extra=carga_extra,
        clear_extra=clear_extra,
        clear_temp=clear_temp,
        side_xy=tuple(side_xy) if side_xy else None,
        apply=apply,
    )


@mcp.tool()
def eberick_inclined_bar_launch(
    floor_top: str,
    floor_base: str,
    from_node: Optional[str] = None,
    from_xy: Optional[List[float]] = None,
    to_node: Optional[str] = None,
    to_xy: Optional[List[float]] = None,
    sublevel_top: Optional[str] = None,
    sublevel_base: Optional[str] = None,
    width: float = 0.0,
    side_xy: Optional[List[float]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lança uma barra inclinada (`barraincl` — bordo livre se width=0, ou contorno com deslocamento)
    entre um nó/pilar de floor_top e floor_base (aceita nomes ou coordenadas XY). Dry-run sem apply=True."""
    from eberick_agent.core.inclined import launch_inclined_bar
    return launch_inclined_bar(
        _drv(),
        floor_top=floor_top,
        floor_base=floor_base,
        from_node=from_node,
        from_xy=tuple(from_xy) if from_xy else None,
        to_node=to_node,
        to_xy=tuple(to_xy) if to_xy else None,
        sublevel_top=sublevel_top,
        sublevel_base=sublevel_base,
        width=width,
        side_xy=tuple(side_xy) if side_xy else None,
        apply=apply,
    )


@mcp.tool()
def eberick_pillar_verticality(
    floor: str,
    names: List[str],
    verticality: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lê ou altera a propriedade `Verticalidade` ('Automático', 'Vertical' ou 'Inclinado')
    de pilares existentes no croqui de `floor`.
    Use 'Vertical' quando houver redução/mudança de seção em planta (ex.: 80x20 -> 50x20 com centro
    deslocado) sem inclinar o pilar; use 'Inclinado' para pilares realmente inclinados entre pavimentos;
    use 'Automático' (padrão) para detecção automática. (No .crq corresponde à tag `527`: 0=Auto, 1=Incl, 2=Vert.)
    Se verticality=None, apenas lê; para alterar, passe apply=True."""
    from eberick_agent.core.inclined import set_pillar_verticality
    return set_pillar_verticality(
        _drv(),
        floor_name=floor,
        names=names,
        verticality=verticality,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_pillar_align_inclined(
    floor: str,
    pillar_name: str,
    target_floor: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Alinha a prumada de um pilar inclinado (`alincl`) ajustando automaticamente as seções nos
    pavimentos intermediários entre `floor` e `target_floor`. Dry-run sem apply=True."""
    from eberick_agent.core.inclined import align_inclined_pillar
    return align_inclined_pillar(
        _drv(),
        floor_name=floor,
        pillar_name=pillar_name,
        target_floor=target_floor,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_check_beam_supports(
    floor: Optional[str] = None,
    sublevel: Optional[str] = None,
    crq_path: Optional[str] = None,
    short_span_cm: float = 35.0,
    near_miss_cm: float = 30.0,
) -> Dict[str, Any]:
    """Audita geometricamente apoios de vigas em pilares/fundações ('nós grandes'):
    no Eberick, uma viga só se apoia em um pilar se o seu eixo central atingir a seção do pilar
    (inclusive na face/quina). Detecta eixos ligeiramente fora da face que acabam se apoiando em
    outra viga e criando mini-trechos curtos de alto cisalhamento. Funciona offline (crq_path) ou ao vivo (floor)."""
    from eberick_agent.core.support_audit import audit_beam_supports
    return audit_beam_supports(
        drv=None if crq_path else _drv(),
        floor_name=floor,
        sublevel=sublevel,
        crq_path=crq_path,
        short_span_cm=short_span_cm,
        near_miss_cm=near_miss_cm,
    )


@mcp.tool()
def eberick_layers_profile(
    profile_name: Optional[str] = None,
    floor: Optional[str] = None,
    window: str = "croqui",
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lê o perfil de níveis ativo ('Geral', 'Personalizado', 'Croqui', 'Forma', etc.) e lista todos os
    perfis disponíveis na guia `DESENHO -> Níveis`. Valida que existe uma janela CAD (Croqui, Desenho ou
    Forma) ativa antes de operar. Se `floor` for omitido, atua na janela CAD atualmente aberta; se informado,
    abre `window` ('croqui'|'desenho'|'forma') desse pavimento."""
    from eberick_agent.core.layers import get_layer_profile, set_layer_profile
    if profile_name:
        return set_layer_profile(
            _drv(),
            profile_name=profile_name,
            floor_name=floor,
            sublevel=sublevel,
            window=window,
            apply=apply,
        )
    return get_layer_profile(_drv(), floor_name=floor, sublevel=sublevel, window=window)


@mcp.tool()
def eberick_layers_isolate(
    floor: str,
    names: Optional[List[str]] = None,
    coords: Optional[List[List[float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Isola (`isonivel`) apenas os níveis dos elementos selecionados em `floor` (perfil muda para
    'Personalizado'; use `eberick_layers_profile('Geral', apply=True)` para restaurar). Dry-run sem apply=True."""
    from eberick_agent.core.layers import isolate_element_layers
    return isolate_element_layers(
        _drv(),
        floor_name=floor,
        names=names,
        coords=[tuple(c) for c in coords] if coords else None,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_layers_hide(
    floor: str,
    names: Optional[List[str]] = None,
    coords: Optional[List[List[float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Desliga (`deslnivel`) os níveis dos elementos selecionados em `floor` (use
    `eberick_layers_profile('Geral', apply=True)` para restaurar). Dry-run sem apply=True."""
    from eberick_agent.core.layers import hide_element_layers
    return hide_element_layers(
        _drv(),
        floor_name=floor,
        names=names,
        coords=[tuple(c) for c in coords] if coords else None,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_layers_manage(
    floor: Optional[str] = None,
    window: str = "croqui",
    sublevel: Optional[str] = None,
    in_use_only: bool = True,
    show: Optional[List[str]] = None,
    hide: Optional[List[str]] = None,
    activate: Optional[List[str]] = None,
    deactivate: Optional[List[str]] = None,
    current_layer: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lista ou edita níveis individuais na janela `DESENHO -> Níveis` (Visível, Ativo, Nível atual).
    Valida que existe uma janela CAD (Croqui, Desenho ou Forma) ativa. Se `floor` for omitido, atua na
    janela CAD atualmente aberta; se informado, abre `window` ('croqui'|'desenho'|'forma') desse pavimento."""
    from eberick_agent.core.layers import list_layers, set_layers
    if any([show, hide, activate, deactivate, current_layer]):
        return set_layers(
            _drv(),
            floor_name=floor,
            sublevel=sublevel,
            window=window,
            show=show,
            hide=hide,
            activate=activate,
            deactivate=deactivate,
            current_layer=current_layer,
            apply=apply,
        )
    return list_layers(_drv(), floor_name=floor, sublevel=sublevel, window=window, in_use_only=in_use_only)


@mcp.tool()
def eberick_typical_loads_list(
    category: str = "Lajes",
    search: Optional[str] = None,
    with_details: bool = False,
    limit: int = 40,
) -> Dict[str, Any]:
    """Lista os grupos cadastrados em `Sistema -> Cargas típicas` (Lajes, Patamares, Lances de escada,
    Rampas, Paredes) com leitura direta Win32 (instantânea). Se `with_details=True`, retorna também
    as cargas acidentais, revestimentos e camadas de cada grupo."""
    from eberick_agent.core.typical_loads import list_typical_loads
    return list_typical_loads(_drv(), category=category, search=search, with_details=with_details, limit=limit)


@mcp.tool()
def eberick_typical_loads_apply(
    floor: str,
    elem_type: str,
    group_name: str,
    targets: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Aplica um grupo de Carga Típica (NBR 6120:2019) de forma otimizada a uma lista de lajes ou
    paredes sobre vigas: atribui o grupo ao 1º elemento e replica em lote nos demais via `cpdados`
    (`Grupo de carga` / `Carga de parede`). Dry-run por padrão; passe `apply=True` para executar."""
    from eberick_agent.core.typical_loads import apply_typical_load
    return apply_typical_load(
        _drv(),
        floor_name=floor,
        elem_type=elem_type,
        group_name=group_name,
        targets=targets,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_config_get(grupo: str, item: str, tab: Optional[str] = None, all_tabs: bool = False) -> Dict[str, Any]:
    """Lê valores ao vivo de uma janela em Estrutura -> Configurações (Projeto|Desenho|Sistema|Analise) e fecha com Cancelar."""
    drv = _drv()
    dh, _, _ = drv.open_config_dialog(grupo, item)
    try:
        if tab:
            sel = drv.select_dialog_tab(dh, tab)
            sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
            sc["selected_tab"] = sel
        else:
            sc = drv.dump_dialog_schema(dh, crawl_tabs=all_tabs)
        sc.pop("_subdialog_btn_hwnds", None)
        return sc
    finally:
        drv.close_dialog(dh)


@mcp.tool()
def eberick_analyze_process(
    preset: str = "completo",
    analise_estatica: Optional[bool] = None,
    dimensionar: Optional[bool] = None,
    verificar_redistribuicao: Optional[bool] = None,
    flechas_portico: Optional[bool] = None,
    flechas_lajes: Optional[bool] = None,
    rigidez_fissurada: bool = True,
    dinamica_portico: bool = False,
    dinamica_lajes: bool = False,
    generate_diagnostico: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """Configura e dispara 'Estrutura -> Análise -> Processar' ('Análise da estrutura'), aguarda
    conclusão e lê o resumo de 'Análise Estática Linear'.
    Suporta presets rápidos para projetos grandes: 'portico' (só estática), 'elu' (+dimensionar),
    'els' (+flechas), 'completo' (tudo). Flags explícitas sobrescrevem o preset.
    Dry-run por padrão; passe apply=True para processar."""
    p = (preset or "completo").lower()
    defaults = {
        "portico": (True, False, False, False, False),
        "elu": (True, True, False, False, False),
        "els": (True, False, False, True, True),
        "completo": (True, True, True, True, True),
    }.get(p, (True, True, True, True, True))
    res = _drv().process_structure(
        analise_estatica=defaults[0] if analise_estatica is None else analise_estatica,
        dimensionar=defaults[1] if dimensionar is None else dimensionar,
        verificar_redistribuicao=defaults[2] if verificar_redistribuicao is None else verificar_redistribuicao,
        flechas_portico=defaults[3] if flechas_portico is None else flechas_portico,
        flechas_portico_fissurada=rigidez_fissurada,
        flechas_lajes=defaults[4] if flechas_lajes is None else flechas_lajes,
        flechas_lajes_fissurada=rigidez_fissurada,
        dinamica_portico=dinamica_portico,
        dinamica_lajes=dinamica_lajes,
        generate_diagnostico=generate_diagnostico,
        apply=apply,
    )
    res["preset"] = p
    return res


@mcp.tool()
def eberick_analyze_errors(close_after: bool = True) -> Dict[str, Any]:
    """Executa 'Dimensionar elementos' (Todos + OK) e extrai a árvore completa de erros
    ELU/armadura (Erro Dxx + detalhes por bitola Erro Axx) por pavimento e elemento."""
    return _drv().get_sizing_errors(close_after=close_after)


@mcp.tool()
def eberick_analyze_report(
    project_path_or_html: str,
    refresh_in_eberick: bool = False,
    include_sizing_errors: bool = False,
    out_md: Optional[str] = None,
) -> Dict[str, Any]:
    """[Offline/Online] Extrai indicadores estruturados de Diagnostico_estrutura.html e
    Mensagens_da_analise.html (cargas, Gama-Z, consumo de materiais, resumo de dimensionamento,
    todas as flechas ELS-DEF fora do limite NBR 6118) e gera relatório executivo em Markdown."""
    from eberick_agent.core.report_parser import (
        find_project_docs_dir,
        parse_diagnostico_html,
        parse_mensagens_analise_html,
        render_executive_report_md,
    )
    sizing_errs = None
    if refresh_in_eberick or include_sizing_errors:
        drv = _drv()
        if refresh_in_eberick:
            drv.generate_eberick_report("diagnostico")
            drv.generate_eberick_report("analise", "Mensagens da análise")
        if include_sizing_errors:
            sizing_errs = drv.get_sizing_errors(close_after=True)

    p = os.path.abspath(project_path_or_html)
    diag = parse_diagnostico_html(p) if (os.path.isfile(p) and p.lower().endswith(".html")) else None
    mensagens = None
    if diag is None:
        docs_dir = find_project_docs_dir(p)
        if not docs_dir:
            raise FileNotFoundError(f"Documentos\\Eberick não encontrado em: {p}")
        dp = os.path.join(docs_dir, "Diagnostico_estrutura.html")
        mp = os.path.join(docs_dir, "Mensagens_da_analise.html")
        if os.path.exists(dp):
            diag = parse_diagnostico_html(dp)
        if os.path.exists(mp):
            mensagens = parse_mensagens_analise_html(mp)

    md_text = render_executive_report_md(diag=diag, sizing_errors=sizing_errs)
    if out_md:
        mp_out = os.path.abspath(out_md)
        os.makedirs(os.path.dirname(mp_out) or ".", exist_ok=True)
        with open(mp_out, "w", encoding="utf-8") as f:
            f.write(md_text)
    return {
        "diagnostico": diag,
        "mensagens_analise": mensagens,
        "erros_dimensionamento": sizing_errs,
        "markdown_report": md_text,
    }


@mcp.tool()
def eberick_analyze_elements(
    floors: Optional[List[str]] = None,
    types: Optional[List[str]] = None,
    project_dir: Optional[str] = None,
    include_deflections: bool = False,
    out_md: Optional[str] = None,
    out_json: Optional[str] = None,
) -> Dict[str, Any]:
    """[Eberick] Extrai detalhadamente esforços, taxas de armadura, nº de barras, erros e TODAS
    as bitolas permitidas pelo Eberick por elemento dimensionado (suporta rolagem >13 itens):
      - Pilares em prumada (Fd, esbeltez, barras, taxa %, As, Mrd/Msd, bitolas B/H/estribo)
      - Vigas (Nó negativas, Vão positivas + porta-estribo, Cisalhamento estribos/ramos + HTML + ELS)
      - Lajes (Positiva X+/Y+ e Negativa por continuidade)
      - Escadas (por escada e lance/patamar)
      - Fundações (Sapatas e Blocos com F, estacas, armaduras e erros)
      - Opcionalmente inclui deslocamentos completos via Alt+X + GDWG (include_deflections=True)."""
    import json as _json
    from eberick_agent.core.element_extractor import (
        extract_all_elements,
        render_detailed_elements_md,
    )
    out = extract_all_elements(
        _drv(),
        floors=floors,
        types=types,
        project_dir=project_dir,
        include_deflections=include_deflections,
    )
    md_text = render_detailed_elements_md(out)
    if out_md:
        mp = os.path.abspath(out_md)
        os.makedirs(os.path.dirname(mp) or ".", exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            f.write(md_text)
        out["saved_md"] = mp
    if out_json:
        jp = os.path.abspath(out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            _json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp
    out["markdown_report"] = md_text
    return out


@mcp.tool()
def eberick_analyze_deflections(
    floors: Optional[List[str]] = None,
    out_dxf_dir: Optional[str] = None,
    out_md: Optional[str] = None,
    out_json: Optional[str] = None,
) -> Dict[str, Any]:
    """[Eberick] Abre 'Deslocamentos (Alt+X)' em cada pavimento, lê os avisos flutuantes de
    'Flechas excessivas' e 'Viga(s) com erro(s)', exporta a planta/tabela via 'GDWG' para DXF
    e retorna a tabela completa de flechas (Imediata, Recalculada, Diferida, Total, Var. EI % e flag excessivo)."""
    import json as _json
    from eberick_agent.core.element_extractor import (
        extract_beam_deflections_floor,
        render_detailed_elements_md,
    )
    drv = _drv()
    fl_list = floors or [p["nome"] for p in drv.list_floors().get("pavimentos", [])]
    blocks = []
    for fl in fl_list:
        out_dxf = None
        if out_dxf_dir:
            os.makedirs(os.path.abspath(out_dxf_dir), exist_ok=True)
            safe_fl = "".join(c if c.isalnum() or c in "-_" else "_" for c in fl)
            out_dxf = os.path.join(os.path.abspath(out_dxf_dir), f"deslocamentos_{safe_fl}.dxf")
        blocks.append(extract_beam_deflections_floor(drv, fl, out_dxf=out_dxf))
    out = {"project": drv.get_project_name(), "floors": fl_list, "deslocamentos_vigas": blocks}
    md_text = render_detailed_elements_md(out)
    if out_md:
        mp = os.path.abspath(out_md)
        os.makedirs(os.path.dirname(mp) or ".", exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            f.write(md_text)
        out["saved_md"] = mp
    if out_json:
        jp = os.path.abspath(out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            _json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp
    out["markdown_report"] = md_text
    return out


@mcp.tool()
def eberick_optimize_plan(
    project_dir: Optional[str] = None,
    floors: Optional[List[str]] = None,
    max_pillar_taxa_pct: float = 2.5,
    round_h_cm: float = 5.0,
    include_rebar_tuning: bool = True,
) -> Dict[str, Any]:
    """[Somente leitura] Diagnostica erros ELU, flechas ELS-DEF e taxas de armadura/esbeltez de
    pilares e gera um plano interativo priorizado (P1 ELU, P2 ELS, P3 Taxa/Esbeltez, P4 Bitolas)."""
    from eberick_agent.core.optimizer import diagnose_and_plan, render_optimization_plan_md
    plan = diagnose_and_plan(
        _drv(),
        project_dir=project_dir,
        floors=floors,
        max_pillar_taxa_pct=max_pillar_taxa_pct,
        round_h_cm=round_h_cm,
        include_rebar_tuning=include_rebar_tuning,
    )
    plan["markdown_plan"] = render_optimization_plan_md(plan)
    return plan


@mcp.tool()
def eberick_optimize_edit_section(
    elem_type: str,
    name: str,
    floor: Optional[str] = None,
    bw_or_b_cm: Optional[float] = None,
    h_cm: Optional[float] = None,
    spans_or_lances: Optional[List[Any]] = None,
    recalculate: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """Edita seção de viga (`bw × h` na guia Seção) ou pilar (`b × h` na guia Seção de Pilares em
    prumada, garantindo b <= h contra Erro L24). Dry-run por padrão; passe apply=True para alterar."""
    from eberick_agent.core.optimizer import edit_beam_section, edit_pillar_section
    et = elem_type.strip().lower()
    if et in ("viga", "vigas"):
        if not floor:
            raise ValueError("`floor` é obrigatório para viga.")
        spans = [int(x) for x in spans_or_lances] if spans_or_lances else None
        return edit_beam_section(_drv(), floor, name, bw_cm=bw_or_b_cm, h_cm=h_cm, span_indices=spans, recalculate=recalculate, apply=apply)
    if et in ("pilar", "pilares"):
        lances = [str(x) for x in spans_or_lances] if spans_or_lances else None
        return edit_pillar_section(_drv(), name, b_cm=bw_or_b_cm, h_cm=h_cm, lances=lances, recalculate=recalculate, apply=apply)
    raise ValueError("elem_type deve ser 'viga' ou 'pilar'.")


@mcp.tool()
def eberick_optimize_set_rebar(
    elem_type: str,
    name: str,
    new_value: str,
    floor: Optional[str] = None,
    target: str = "positiva",
    row_index: int = 0,
    apply: bool = False,
) -> Dict[str, Any]:
    """Troca a bitola adotada no ComboBox nativo do Eberick (viga: positiva|porta_estribo|negativa|estribo|ramos;
    pilar: armadura_B|armadura_H|estribo; laje: pos_X|pos_Y|negativa), aceitando SOMENTE bitolas permitidas
    pelo Eberick. Dry-run por padrão sem apply=True."""
    from eberick_agent.core.optimizer import set_element_rebar
    return set_element_rebar(
        _drv(),
        elem_type=elem_type,
        elem_name=name,
        new_value=new_value,
        floor_name=floor,
        target=target,
        row_index=row_index,
        apply=apply,
    )


@mcp.tool()
def eberick_optimize_evaluate(
    elem_type: str,
    name: str,
    floor: Optional[str] = None,
    pavimento_pilar: Optional[str] = None,
    materiais: str = "Aço e concreto",
    incluir_execucao: bool = True,
    otimizar_altura: bool = True,
    passo_altura_cm: float = 5.0,
    acrescimos_altura: int = 2,
    reducoes_altura: int = 2,
    otimizar_largura: bool = False,
    passo_largura_cm: float = 1.0,
    acrescimos_largura: int = 2,
    reducoes_largura: int = 1,
    project_dir: Optional[str] = None,
    apply_best: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """Aciona o avaliador nativo de custos do Eberick ('Avaliar seções de pilar/viga - Alt+J',
    usando guia 'Otimização seção' em pilares ou 'Otimização Alt+B' em vigas), configura
    materiais, altura/largura, múltiplos e tentativas, e parseia o relatório HTML de custos
    retornando todas as seções testadas + a seção de menor custo (em negrito no Eberick).
    Dry-run por padrão sem apply=True."""
    from eberick_agent.core.optimizer import (
        evaluate_sections_native,
        render_evaluation_report_md,
    )
    res = evaluate_sections_native(
        _drv(),
        elem_type=elem_type,
        elem_name=name,
        floor_name=floor,
        pavimento_pilar=pavimento_pilar,
        materiais=materiais,
        incluir_execucao=incluir_execucao,
        otimizar_altura=otimizar_altura,
        passo_altura_cm=passo_altura_cm,
        acrescimos_altura=acrescimos_altura,
        reducoes_altura=reducoes_altura,
        otimizar_largura=otimizar_largura,
        passo_largura_cm=passo_largura_cm,
        acrescimos_largura=acrescimos_largura,
        reducoes_largura=reducoes_largura,
        project_dir=project_dir,
        apply_best=apply_best,
        apply=apply,
    )
    res["markdown_report"] = render_evaluation_report_md(res)
    return res


@mcp.tool()
def eberick_optimize_native(
    target: str = "pilares",
    mode: str = "secao",
    scope: str = "all",
    floor: Optional[str] = None,
    name: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Aciona os otimizadores nativos do Eberick (`pilares`: mode='secao' ou 'uniformizacao';
    `vigas`: otimização de vigas do pavimento). Dry-run por padrão sem apply=True."""
    from eberick_agent.core.optimizer import run_native_optimizer
    return run_native_optimizer(
        _drv(),
        target=target,
        mode=mode,
        scope=scope,
        floor_name=floor,
        elem_name=name,
        apply_changes=apply,
    )


@mcp.tool()
def eberick_optimize_run(
    project_dir: Optional[str] = None,
    floors: Optional[List[str]] = None,
    only_ids: Optional[List[str]] = None,
    max_priority: int = 2,
    max_pillar_taxa_pct: float = 2.5,
    round_h_cm: float = 5.0,
    reprocess_preset: str = "completo",
    apply: bool = False,
) -> Dict[str, Any]:
    """Executa 1 iteração completa do ciclo interativo de otimização (Diagnóstico -> Aplicação seletiva
    de `only_ids` ou `prioridade <= max_priority` -> Reprocessamento -> Comparação Antes vs Depois).
    Dry-run por padrão sem apply=True."""
    from eberick_agent.core.optimizer import run_optimization_cycle
    return run_optimization_cycle(
        _drv(),
        project_dir=project_dir,
        floors=floors,
        max_priority=max_priority,
        only_ids=only_ids,
        max_pillar_taxa_pct=max_pillar_taxa_pct,
        round_h_cm=round_h_cm,
        reprocess_preset=reprocess_preset,
        apply=apply,
    )


@mcp.tool()
def eberick_cad_prompt(floor: Optional[str] = None, sublevel: Optional[str] = None) -> Dict[str, Any]:
    """Lê o texto atual exibido ao lado da caixa `Comando` no rodapé do Eberick
    (ex.: 'Comando', 'Linha-Primeiro ponto', 'Linha-Segundo ponto') + diálogos abertos."""
    from eberick_agent.core.cad_editor import read_cad_prompt
    return read_cad_prompt(_drv(), floor_name=floor, sublevel=sublevel)


@mcp.tool()
def eberick_cad_send(
    text: str = "",
    floor: Optional[str] = None,
    sublevel: Optional[str] = None,
    cancel_before: bool = False,
    expect_prompt: Optional[str] = None,
    end_esc: bool = False,
) -> Dict[str, Any]:
    """Envia QUALQUER comando, coordenada ('100,200') ou Enter vazio ('') para a barra de comandos
    CAD do Eberick SEM cancelar o comando em curso, retornando prompt_before, prompt_after,
    matched_expect e eventuais diálogos abertos."""
    from eberick_agent.core.cad_editor import send_cad_input
    return send_cad_input(
        _drv(),
        text=text,
        floor_name=floor,
        sublevel=sublevel,
        cancel_before=cancel_before,
        expect_prompt=expect_prompt,
        end_esc=end_esc,
    )


@mcp.tool()
def eberick_cad_locate(
    floor: Optional[str] = None,
    sublevel: Optional[str] = None,
    names: Optional[List[str]] = None,
    regex: Optional[str] = None,
    types: Optional[List[str]] = None,
    crq_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Localiza elementos no croqui e retorna coordenadas exatas (`pick_xy`) para seleção via
    linha de comando CAD (pilares no centro, vigas no ponto médio do eixo real com excentricidades,
    lajes no centroide interno). Funciona online ou offline via crq_path."""
    from eberick_agent.core.cad_editor import locate_elements_in_croqui
    return locate_elements_in_croqui(
        drv=None if crq_path else _drv(),
        floor_name=floor,
        sublevel=sublevel,
        names=names,
        regex=regex,
        elem_types=types,
        crq_path=crq_path,
    )


@mcp.tool()
def eberick_cad_delete(
    floor: str,
    names: Optional[List[str]] = None,
    regex: Optional[str] = None,
    types: Optional[List[str]] = None,
    coords: Optional[List[List[float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Deleta elementos no croqui usando o comando nativo `apagar` (por nome, regex, tipo ou coordenada).
    Dry-run por padrão sem apply=True."""
    from eberick_agent.core.cad_editor import delete_elements
    c_tuples = [(float(p[0]), float(p[1])) for p in coords] if coords else None
    return delete_elements(_drv(), floor, names=names, regex=regex, elem_types=types, coords=c_tuples, sublevel=sublevel, apply=apply)


@mcp.tool()
def eberick_cad_beam_to_bar(
    floor: str,
    beam_names: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Transforma uma ou mais vigas em barras de contorno (`convvb`). Dry-run sem apply=True."""
    from eberick_agent.core.cad_editor import beams_to_bars
    return beams_to_bars(_drv(), floor, beam_names, sublevel=sublevel, apply=apply)


@mcp.tool()
def eberick_cad_pillar_to_node(
    floor: str,
    pillar_names: List[str],
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Transforma um ou mais pilares em nós (`convpn`). Dry-run sem apply=True."""
    from eberick_agent.core.cad_editor import pillars_to_nodes
    return pillars_to_nodes(_drv(), floor, pillar_names, sublevel=sublevel, apply=apply)


@mcp.tool()
def eberick_cad_convert_pillar(
    floor: str,
    pillar_names: List[str],
    to_mode: str = "pilar_fundacao",
    apply: bool = False,
) -> Dict[str, Any]:
    """Converte pilar <-> fundação (`to_mode`: 'pilar_fundacao' [convpf] | 'fundacao' [convpff] | 'pilar' [convfp]).
    Dry-run sem apply=True."""
    from eberick_agent.core.cad_editor import pillars_to_foundations
    return pillars_to_foundations(_drv(), floor, pillar_names, mode=to_mode, apply=apply)


@mcp.tool()
def eberick_cad_remove_stack(
    floor: str,
    pillar_names: List[str],
    apply: bool = False,
) -> Dict[str, Any]:
    """Remove a prumada inteira de um ou mais pilares em todos os pavimentos (`elimprum`). Dry-run sem apply=True."""
    from eberick_agent.core.cad_editor import remove_pillar_stack
    return remove_pillar_stack(_drv(), floor, pillar_names, apply=apply)


@mcp.tool()
def eberick_cad_add_beam_span(
    floor: str,
    beam_name: str,
    to_node_name: Optional[str] = None,
    to_xy: Optional[List[float]] = None,
    via_points: Optional[List[List[float]]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Adiciona um novo trecho a uma viga existente (`aditrecho`) até outro pilar/nó (`to_node_name`)
    ou coordenada (`to_xy=[x,y]`). Dry-run sem apply=True."""
    from eberick_agent.core.cad_editor import add_beam_span
    return add_beam_span(
        _drv(),
        floor,
        beam_name,
        to_xy=(float(to_xy[0]), float(to_xy[1])) if to_xy else None,
        to_node_name=to_node_name,
        via_points=[(float(p[0]), float(p[1])) for p in via_points] if via_points else None,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_cad_fixity(
    floor: str,
    elem_type: str,
    names: List[str],
    mode: str = "rotular",
    node_name: Optional[str] = None,
    node_xy: Optional[List[float]] = None,
    end: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Aplica vínculo a vigas (`rotular`/`semirrigido`/`engastar`) ou pilares (`rotular`/`engastar`) no croqui.
    Para vigas com `rotular`/`semirrigido`, informe `node_name` (ex.: 'P5'), `node_xy` ou `end='inicio'|'fim'`.
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_editor import set_structural_fixity
    return set_structural_fixity(
        _drv(),
        floor_name=floor,
        elem_type=elem_type,
        names=names,
        fixity=mode,
        node_name=node_name,
        node_xy=(float(node_xy[0]), float(node_xy[1])) if node_xy else None,
        end=end,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_cad_links(
    floor: str,
    target: str,
    mode: str = "dialog",
    names: Optional[List[str]] = None,
    floors: Optional[List[str]] = None,
    slab_name: Optional[str] = None,
    link_type: str = "Rotulado",
    all_elements: bool = False,
    extremo_viga: str = "Não alterar",
    extremo_pilar: str = "Não alterar",
    interno_pilar: str = "Não alterar",
    dof_settings: Optional[Dict[str, List[Any]]] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Vínculos em lote para vigas (`target='vigas'`: `vinculos`/`engtodasvigas`/`rottodasvigas`),
    fundações (`target='fundacoes'`: `atribvinc`/`engfund`/`libfund`) ou
    lajes (`target='lajes'`: `englaje`/`liblaje`/`engasteredist`/`englajeviga`/`todasleng`/`todasllib`).
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_editor import apply_beam_links, set_foundation_links, set_slab_fixity
    t = target.strip().lower().replace("ç", "c").replace("õ", "o")
    if t.startswith("viga"):
        return apply_beam_links(
            _drv(), floor, mode=mode, extremo_viga=extremo_viga, extremo_pilar=extremo_pilar,
            interno_pilar=interno_pilar, beam_names=names, floors=floors, apply=apply,
        )
    if t.startswith("fund"):
        dofs = {k: (str(v[0]), float(v[1]) if len(v) > 1 and v[1] is not None else None) for k, v in dof_settings.items()} if dof_settings else None
        return set_foundation_links(
            _drv(), floor, link_type=link_type, foundation_names=names,
            all_foundations=all_elements, dof_settings=dofs, apply=apply,
        )
    if t.startswith("laj"):
        return set_slab_fixity(
            _drv(), floor, mode=mode, bar_names=names, slab_name=slab_name, apply=apply,
        )
    raise ValueError("target deve ser 'vigas', 'fundacoes' ou 'lajes'.")


@mcp.tool()
def eberick_cad_copy_data(
    floor: str,
    source_name: Optional[str] = None,
    source_xy: Optional[List[float]] = None,
    properties: Optional[List[str]] = None,
    target_names: Optional[List[str]] = None,
    target_floors: Optional[List[str]] = None,
    scope: Optional[str] = None,
    elem_type: Optional[str] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Executa `cpdados` (Copiar dados) de um elemento referência (ex.: laje L1, viga V2, pilar P1)
    para outros elementos (`target_names`) ou pavimentos inteiros (`target_floors`).
    Use `properties` com nomes parciais dos campos (ex.: ['geometria', 'grupo de carga', 'carga extra']) ou ['todos'].
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_editor import copy_data
    return copy_data(
        _drv(),
        floor_name=floor,
        source_name=source_name,
        source_xy=(float(source_xy[0]), float(source_xy[1])) if source_xy else None,
        properties=properties,
        target_names=target_names,
        target_floors=target_floors,
        scope=scope,
        elem_type=elem_type,
        sublevel=sublevel,
        apply=apply,
    )


@mcp.tool()
def eberick_cad_beam_ops(
    floor: str,
    action: str,
    beam_names: Optional[List[str]] = None,
    beam_name: Optional[str] = None,
    node_name: Optional[str] = None,
    point_xy: Optional[List[float]] = None,
    camber_cm: Optional[float] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Operações CAD de vigas: `action='unificar'` (`unif`), `action='dividir'` (`div`),
    ou `action='contraflecha'` (`cf`). Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_editor import add_camber, divide_beam, unify_beams
    a = action.strip().lower()
    if a in ("unificar", "unif"):
        return unify_beams(_drv(), floor, beam_names or [], sublevel=sublevel, apply=apply)
    if a in ("dividir", "div"):
        return divide_beam(
            _drv(), floor, beam_name or (beam_names[0] if beam_names else ""),
            point_xy=(float(point_xy[0]), float(point_xy[1])) if point_xy else None,
            node_name=node_name, sublevel=sublevel, apply=apply,
        )
    if a in ("contraflecha", "cf"):
        if camber_cm is None:
            raise ValueError("Informe `camber_cm` para contraflecha.")
        return add_camber(
            _drv(), floor, value_cm=camber_cm, beam_name=beam_name,
            point_xy=(float(point_xy[0]), float(point_xy[1])) if point_xy else None,
            sublevel=sublevel, apply=apply,
        )
    raise ValueError("action deve ser 'unificar', 'dividir' ou 'contraflecha'.")


@mcp.tool()
def eberick_cad_pillar_and_section(
    floor: str,
    action: str,
    name: str,
    elem_type: str = "pilar",
    angle: Optional[float] = None,
    face_xy: Optional[List[float]] = None,
    fix_at: Optional[str] = None,
    dest_xy: Optional[List[float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Operações CAD de pilares, fixação de seção e textos:
      - `action='girar'` (`girar`): gira pilar por `angle` graus
      - `action='fixar_secao'` (`fixarsec`/`fixviga`/`fixtrecho`): fixa seção (centro ou face/vértice)
      - `action='mover_texto'` (`postextopilar`/`posnome`): reposiciona texto de pilar ou laje para `dest_xy`
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_editor import fix_section, reposition_text, rotate_pillar
    a = action.strip().lower()
    if a == "girar":
        if angle is None:
            raise ValueError("Informe `angle` em graus.")
        return rotate_pillar(_drv(), floor, name, angle=angle, sublevel=sublevel, apply=apply)
    if a == "fixar_secao":
        return fix_section(
            _drv(), floor, elem_type=elem_type, name=name, center=(face_xy is None),
            face_or_vertex_xy=(float(face_xy[0]), float(face_xy[1])) if face_xy else None,
            fix_point_or_dist=fix_at, sublevel=sublevel, apply=apply,
        )
    if a == "mover_texto":
        if not dest_xy:
            raise ValueError("Informe `dest_xy=[x, y]`.")
        return reposition_text(
            _drv(), floor, elem_type=elem_type, name=name,
            dest_xy=(float(dest_xy[0]), float(dest_xy[1])), sublevel=sublevel, apply=apply,
        )
    raise ValueError("action deve ser 'girar', 'fixar_secao' ou 'mover_texto'.")


@mcp.tool()
def eberick_cad_node(
    floor: str,
    action: str,
    points: List[List[float]],
    bar_name: Optional[str] = None,
    new_xy: Optional[List[float]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Operações de nós: `criar` (`no`), `remover` (`elimno`), `unir` (`unirno`), `reposicionar` (`reposicionar`). Dry-run por padrão."""
    from eberick_agent.core.cad_editor import manage_nodes
    return manage_nodes(
        _drv(), floor, action=action,
        points=[(float(p[0]), float(p[1])) for p in points],
        bar_name=bar_name,
        new_xy=(float(new_xy[0]), float(new_xy[1])) if new_xy else None,
        sublevel=sublevel, apply=apply,
    )


@mcp.tool()
def eberick_cad_opening(
    floor: str,
    kind: str,
    point_xy: Optional[List[float]] = None,
    p2_xy: Optional[List[float]] = None,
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
    """Vazio (`vazio`), furos em laje (`furo_ret`/`furo_circ`), furo em viga (`furo_viga`) e remover furos (`remover`). Dry-run por padrão."""
    from eberick_agent.core.cad_editor import manage_openings
    return manage_openings(
        _drv(), floor, kind=kind,
        point_xy=(float(point_xy[0]), float(point_xy[1])) if point_xy else None,
        p2_xy=(float(p2_xy[0]), float(p2_xy[1])) if p2_xy else None,
        radius=radius, slab_name=slab_name, beam_name=beam_name,
        hole_orientation=hole_orientation, hole_shape=hole_shape,
        width_b=width_b, height_h=height_h, dist_top=dist_top, dist_face=dist_face,
        remove_elements=remove_elements, remove_floors=remove_floors,
        sublevel=sublevel, apply=apply,
    )


@mcp.tool()
def eberick_cad_load(
    floor: str,
    kind: str,
    action_type: str = "Adicional",
    value: float = 0.0,
    points: Optional[List[List[float]]] = None,
    target_names: Optional[List[str]] = None,
    fz_tf: float = 0.0,
    fx_tf: float = 0.0,
    fy_tf: float = 0.0,
    replace_existing: bool = False,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lança ou remove cargas no croqui: `linear`, `concentrada`, `area`, `remover`. Dry-run por padrão."""
    from eberick_agent.core.cad_editor import manage_loads
    return manage_loads(
        _drv(), floor, kind=kind, action_type=action_type, value=value,
        points=[(float(p[0]), float(p[1])) for p in points] if points else None,
        target_names=target_names, fx_tf=fx_tf, fy_tf=fy_tf, fz_tf=fz_tf,
        replace_existing=replace_existing, sublevel=sublevel, apply=apply,
    )


@mcp.tool()
def eberick_cad_cut(
    floor: str,
    kind: str = "projeto",
    label: str = "A",
    scale: str = "1:50",
    projection: str = "corrente",
    p1_xy: Optional[List[float]] = None,
    p2_xy: Optional[List[float]] = None,
    limit_xy: Optional[List[float]] = None,
    beam_names: Optional[List[str]] = None,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """Lança corte no projeto (`projeto`), corte na forma (`forma`/`remover_forma`) ou renumera cortes (`renumerar`). Dry-run por padrão."""
    from eberick_agent.core.cad_editor import manage_cuts
    return manage_cuts(
        _drv(), floor, kind=kind, label=label, scale=scale, projection=projection,
        p1_xy=(float(p1_xy[0]), float(p1_xy[1])) if p1_xy else None,
        p2_xy=(float(p2_xy[0]), float(p2_xy[1])) if p2_xy else None,
        limit_xy=(float(limit_xy[0]), float(limit_xy[1])) if limit_xy else None,
        beam_names=beam_names, sublevel=sublevel, apply=apply,
    )


@mcp.tool()
def eberick_cad_renumber(
    floor: str,
    scope: str = "pavimento",
    tolerance_cm: float = 50.0,
    select_all: bool = True,
    apply: bool = False,
) -> Dict[str, Any]:
    """Renumera elementos estruturais (`rentodos`: 'pavimento' ou 'projeto'). Dry-run por padrão."""
    from eberick_agent.core.cad_editor import renumber_elements
    return renumber_elements(_drv(), floor, scope=scope, tolerance_cm=tolerance_cm, select_all=select_all, apply=apply)


@mcp.tool()
def eberick_cad_check(floor: str, check: str = "lancamento") -> Dict[str, Any]:
    """Executa verificação CAD somente-leitura: `lancamento` (`veriflan`), `proximidades` (`verifprox`) ou `prumadas` (`verifprum`)."""
    from eberick_agent.core.cad_editor import check_model_cad
    return check_model_cad(_drv(), floor, check=check)


@mcp.tool()
def eberick_cad_measure(points: List[List[float]], floor: Optional[str] = None, sublevel: Optional[str] = None) -> Dict[str, Any]:
    """Mede distâncias/ângulos/perímetro no croqui (`medir`, somente-leitura) lendo a janela flutuante do Eberick."""
    from eberick_agent.core.cad_draw import measure_distance
    return measure_distance(_drv(), points=[(float(p[0]), float(p[1])) for p in points], floor_name=floor, sublevel=sublevel)


@mcp.tool()
def eberick_cad_draw(
    floor: str,
    kind: str,
    points: Optional[List[List[float]]] = None,
    text: Optional[str] = None,
    angle: float = 0.0,
    alignment: str = "início",
    layer: Optional[str] = None,
    radius: Optional[float] = None,
    width: float = 0.0,
    orientation: str = "horizontal",
    dim_mode: str = "cota",
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Desenha no croqui: `linha`, `poligonal`, `retangulo`, `circulo`, `arco`, `barra`, `brigida`,
    `texto` (usa `text` + `points[0]`), ou `cota` (usa `points=[p1, p2, pos]` + `orientation` + `dim_mode`).
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_draw import draw_dimension, draw_geometry, draw_text
    k = kind.strip().lower()
    pts = [(float(p[0]), float(p[1])) for p in (points or [])]
    if k == "texto":
        if not text or not pts:
            raise ValueError("'texto' exige `text` e `points=[[x, y]]`.")
        return draw_text(_drv(), floor, text=text, position_xy=pts[0], angle=angle, alignment=alignment, layer=layer, sublevel=sublevel, apply=apply)
    if k == "cota":
        if len(pts) < 3:
            raise ValueError("'cota' exige `points=[p1, p2, pos]`.")
        return draw_dimension(_drv(), floor, p1=pts[0], p2=pts[1], position_xy=pts[2], orientation=orientation, mode=dim_mode, extra_points=pts[3:] or None, sublevel=sublevel, apply=apply)
    return draw_geometry(_drv(), floor, kind=k, points=pts, radius=radius, width=width, sublevel=sublevel, apply=apply)


@mcp.tool()
def eberick_cad_line_tool(
    floor: str,
    tool: str,
    ref_xy: Optional[List[float]] = None,
    target_points: Optional[List[List[float]]] = None,
    names: Optional[List[str]] = None,
    side_xy: Optional[List[float]] = None,
    distance: Optional[float] = None,
    p1_xy: Optional[List[float]] = None,
    p2_xy: Optional[List[float]] = None,
    angle: Optional[float] = None,
    count: int = 1,
    sublevel: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Ferramentas CAD de linhas, transformações e undo/redo:
      - Linhas: `estender`, `ajustar`, `offset`, `cortar`, `unir`
      - Transformações: `mover`, `copiar`, `rotacionar`, `espelhar`, `alinhoriz`, `alinvert`
      - Histórico: `desfazer`, `refazer`
    Dry-run por padrão (`apply=False`).
    """
    from eberick_agent.core.cad_draw import line_tool, transform_elements
    from eberick_agent.core.cad_editor import undo_redo
    t = tool.strip().lower()
    if t in ("desfazer", "refazer", "undo", "redo"):
        return undo_redo(_drv(), floor_name=floor, action=t, count=count, apply=apply)
    if t in ("estender", "ajustar", "offset", "cortar", "unir"):
        if not ref_xy:
            raise ValueError(f"'{t}' exige `ref_xy=[x, y]`.")
        return line_tool(
            _drv(), floor, tool=t, ref_xy=(float(ref_xy[0]), float(ref_xy[1])),
            target_points=[(float(p[0]), float(p[1])) for p in target_points] if target_points else None,
            side_xy=(float(side_xy[0]), float(side_xy[1])) if side_xy else None,
            distance=distance,
            p1_xy=(float(p1_xy[0]), float(p1_xy[1])) if p1_xy else None,
            p2_xy=(float(p2_xy[0]), float(p2_xy[1])) if p2_xy else None,
            sublevel=sublevel, apply=apply,
        )
    if t in ("mover", "copiar", "rotacionar", "espelhar", "alinhoriz", "alinvert"):
        if not p1_xy:
            raise ValueError(f"'{t}' exige `p1_xy` como ponto base / pivô / eixo 1.")
        return transform_elements(
            _drv(), floor, action=t,
            select_points=[(float(p[0]), float(p[1])) for p in target_points] if target_points else None,
            names=names,
            base_xy=(float(p1_xy[0]), float(p1_xy[1])),
            dest_xy=(float(p2_xy[0]), float(p2_xy[1])) if p2_xy else None,
            angle=angle, sublevel=sublevel, apply=apply,
        )
    raise ValueError(f"tool inválido: '{tool}'.")


@mcp.tool()
def eberick_config_list() -> Dict[str, Any]:
    """[Offline] Lista todas as 41 janelas de configuração do Eberick com seus aliases curtos (materiais, vento, analise, els...)."""
    from eberick_agent.core.config_semantic import list_semantic_configs
    return list_semantic_configs()


@mcp.tool()
def eberick_config_read(
    target: str,
    item: Optional[str] = None,
    tab: Optional[str] = None,
    all_tabs: bool = False,
    include_subdialogs: bool = False,
    subdialog: Optional[str] = None,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Lê qualquer janela de configuração em JSON semântico hierárquico (100% read-only; fecha com Cancelar),
    incluindo tabelas `TGrid16` completas (ex.: Armadura/Barras com 11 colunas e 24 linhas, Etapas construtivas,
    Verificação dos parâmetros, Rigidez axial, etc.).
    Use `path` (ex.: `target='materiais', path='elementos.vigas.bitolas'` ou `path='barras'`) para inferir o
    subdiálogo automaticamente e retornar apenas o ramo desejado!
    """
    from eberick_agent.core.config_semantic import read_config_semantic
    return read_config_semantic(
        _drv(), target=target, item=item, tab=tab, all_tabs=all_tabs,
        include_subdialogs=include_subdialogs, subdialog=subdialog, path=path,
    )


@mcp.tool()
def eberick_config_write(
    target: str,
    updates: Dict[str, Any],
    item: Optional[str] = None,
    tab: Optional[str] = None,
    subdialog: Optional[str] = None,
    fix_norm_warnings: bool = False,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Altera configurações via caminhos semânticos pontuados (dry-run por padrão; `apply=True` salva com OK).
    Exemplos em `target='materiais'`:
      `{"aplicacao.escopo": "Projeto inteiro", "elementos.vigas.concreto": "C-25",
        "elementos.vigas.bitolas.longitudinais_mm": [8.0, 10.0, 12.5, 16.0]}`
    """
    from eberick_agent.core.config_semantic import write_config_semantic
    return write_config_semantic(
        _drv(), target=target, updates=updates, item=item, tab=tab,
        subdialog=subdialog, fix_norm_warnings=fix_norm_warnings, apply=apply,
    )


@mcp.tool()
def eberick_config_audit(
    sections: Optional[List[str]] = None,
    include_subdialogs: bool = True,
) -> Dict[str, Any]:
    """
    Auditoria normativa consolidada (100% read-only): varre as configurações de Projeto
    (padrão: materiais, analise, acoes, vento, els) e verifica conformidade NBR 6118:2023 / NBR 6123
    (CAA vs fck mínimo, cobrimento nominal, fissuração wk e bitolas mínimas).
    """
    from eberick_agent.core.config_semantic import audit_project_configs
    return audit_project_configs(_drv(), sections=sections, include_subdialogs=include_subdialogs)


@mcp.tool()
def eberick_dialog_cancel() -> Dict[str, Any]:
    """Fecha diálogos abertos e cancela qualquer comando CAD ativo no Eberick."""
    drv = _drv()
    drv.cancel_all()
    return {"status": "cancelled", "prompt": drv.get_prompt(), "open_dialogs": drv.list_dialogs()}


def main():
    mcp.run()


if __name__ == "__main__":
    main()
