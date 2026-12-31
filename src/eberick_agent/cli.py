#!/usr/bin/env python
"""
eberick-cli — Ponte de linha de comando para o AltoQi Eberick 2026.

Controla o Eberick sem depender de cliques frágeis na Ribbon:
  - Linha de comando CAD nativa (290 comandos + coordenadas X,Y no QLineEdit)
  - Leitura do prompt ao vivo no rodapé (Qtitan::RibbonStatusBar QLabel)
  - Navegação da árvore 'Edificação' (SysTreeView32) e abas de croqui (QTabBar)
  - Preenchimento declarativo de diálogos MFC (#32770) por DlgCtrlID ou rótulo
  - Consulta offline aos schemas mapeados (9.764 controles em 275 diálogos/sub-diálogos)

Parada de emergência a qualquer momento: Ctrl+Shift+Q, Ctrl+C ou mouse em (0, 0).
"""
import argparse
import json
import os
import sys

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
sys.path.insert(0, ROOT_DIR)


def _out(data, as_json=False):
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if isinstance(data, str):
        print(data)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def _parse_kv_list(kv_list):
    fields = {}
    for item in kv_list or []:
        if "=" not in item:
            raise ValueError(f"Formato inválido em --set '{item}'. Use CHAVE=VALOR (ex: b=20 ou 810=20).")
        k, v = item.split("=", 1)
        fields[k.strip()] = v.strip()
    return fields


def _parse_coord(cstr):
    parts = cstr.replace(";", ",").split(",")
    if len(parts) != 2:
        raise ValueError(f"Coordenada inválida '{cstr}'. Use X,Y (ex: 150.5,50.1).")
    return [float(parts[0].strip()), float(parts[1].strip())]


def _connect(quiet=True):
    from eberick_agent.core.driver import EberickDriver
    return EberickDriver().connect(quiet=quiet)


# ------------------------------------------------------------------
# Live Eberick Commands
# ------------------------------------------------------------------

def cmd_status(args):
    drv = _connect(quiet=True)
    tabs = [nm for nm, _ in drv.list_croqui_tabs()]
    dlgs = [{"hwnd": h, "title": t, "class": c} for h, t, c in drv.list_dialogs()]
    tree = drv.read_edificacao_tree()
    info = {
        "pid": drv.pid,
        "window_title": drv.get_window_title(),
        "project_open": drv.is_project_open(),
        "project_name": drv.get_project_name(),
        "prompt": drv.get_prompt(),
        "croqui_tabs": tabs,
        "open_dialogs": dlgs,
        "edificacao_nodes": len(tree),
    }
    if args.json:
        _out(info, True)
    else:
        print(f"Eberick PID     : {info['pid']}")
        print(f"Projeto aberto  : {info['project_name'] or '(nenhum)'}")
        print(f"Prompt rodapé   : '{info['prompt']}'")
        print(f"Abas abertas    : {info['croqui_tabs']}")
        print(f"Diálogos abertos: {[d['title'] for d in dlgs]}")
        print(f"Árvore Edif.    : {info['edificacao_nodes']} nós")


def cmd_tree(args):
    drv = _connect(quiet=True)
    drv.ensure_project_open()
    tree = drv.read_edificacao_tree()
    if args.json:
        _out(tree, True)
    else:
        for n in tree:
            print("  " * n["depth"] + f"- {n['text']}")


def cmd_tabs(args):
    drv = _connect(quiet=True)
    tabs = [nm for nm, _ in drv.list_croqui_tabs()]
    _out(tabs, True if args.json else False)


def cmd_croqui_open(args):
    drv = _connect(quiet=True)
    opened = drv.open_pavimento_croqui(args.pavimento)
    res = {"requested": args.pavimento, "active_tab": opened, "prompt": drv.get_prompt()}
    _out(res, True if args.json else False)


def cmd_project_open(args):
    drv = _connect(quiet=True)
    name = drv.open_project(os.path.abspath(args.prj_path))
    _out({"opened_project": name, "path": os.path.abspath(args.prj_path)}, True if args.json else False)


def _parse_floor_specs(floor_list):
    """
    Parse repeatable --floor entries (bottom-to-top):
      'Nome:Altura[:Repeticoes]'   e.g. 'Baldrame:150:1' or 'Pavimento Tipo:300:3'
      'Nome:@Nivel[:Repeticoes]'   e.g. 'Térreo:@300:1'
    """
    if not floor_list:
        return None
    out = []
    for raw in floor_list:
        parts = [p.strip() for p in raw.split(":")]
        if len(parts) < 2:
            raise ValueError(f"Formato inválido em --floor '{raw}'. Use 'Nome:Altura[:Repetições]' ou 'Nome:@Nível[:Repetições]'.")
        fl = {"name": parts[0], "repetitions": int(parts[2]) if len(parts) >= 3 and parts[2] else 1}
        val_tok = parts[1]
        if val_tok.startswith("@"):
            fl["level_cm"] = float(val_tok[1:].replace(",", "."))
        else:
            fl["height_cm"] = float(val_tok.replace(",", "."))
        out.append(fl)
    return out


def cmd_project_new(args):
    drv = _connect(quiet=True)
    res = drv.new_project(
        name=args.name,
        directory=args.dir,
        modelo=args.modelo,
        empreendimento=args.empreendimento,
        tipo=args.tipo,
        categoria=args.categoria,
        iniciativa=args.iniciativa,
        endereco=args.endereco,
        pais=args.pais,
        estado=args.estado,
        municipio=args.municipio,
        floors=_parse_floor_specs(args.floor),
        nivel_solo_cm=args.nivel_solo,
        save_current=args.save_current,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


# ------------------------------------------------------------------
# Edificação — Floor, Building & CRQ Import/Export Commands
# ------------------------------------------------------------------

def cmd_floors_list(args):
    from eberick_agent.core.element_query import list_floors_detailed
    drv = _connect(quiet=True)
    info = list_floors_detailed(drv)
    if args.json:
        _out(info, True)
    else:
        print(f"Projeto      : {info['projeto']}")
        print(f"Nível do solo: {info['nivel_solo_cm']} cm\n")
        print(f"{'Pavimento':18s} | {'Altura (cm)':>11s} | {'Nível (cm)':>10s} | {'Subníveis':24s} | {'Processado'}")
        print("-" * 92)
        for f in info["pavimentos"]:
            subs = ", ".join(f.get("subniveis") or []) or "-"
            cats = ", ".join(f.get("categorias_processadas") or []) or "não"
            print(f"{f['nome']:18s} | {f['altura_cm']:11.2f} | {f['nivel_cm']:10.2f} | {subs:24s} | {cats}")


def cmd_floors_building(args):
    drv = _connect(quiet=True)
    info = drv.get_building_properties()
    _out(info, True if args.json else False)


def cmd_floors_location(args):
    drv = _connect(quiet=True)
    info = drv.inspect_location_3d()
    _out(info, True if args.json else False)


def cmd_floors_add(args):
    drv = _connect(quiet=True)
    pos = "below" if args.below else "above"
    res = drv.add_floor(
        ref_floor=args.ref_floor,
        position=pos,
        name=args.name,
        height_cm=args.height,
        repetitions=args.repetitions,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_floors_edit(args):
    drv = _connect(quiet=True)
    res = drv.edit_floor(
        floor_name=args.floor,
        new_name=args.name,
        height_cm=args.height,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_floors_intermediate(args):
    drv = _connect(quiet=True)
    res = drv.add_intermediate_level(
        floor_name=args.floor,
        height_cm=args.height,
        copy_mode=args.copy,
        copy_drawing=not args.no_drawing,
        copy_starting_pillars=args.copy_starting_pillars,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_floors_copy(args):
    drv = _connect(quiet=True)
    res = drv.copy_croqui(
        source_floor=args.source_floor,
        dest_floors=args.to,
        copy_mode=args.mode,
        copy_drawing=args.drawing,
        keep_pillar_data=args.keep_pillars,
        intermediate=args.intermediate,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_floors_import_crq(args):
    drv = _connect(quiet=True)
    res = drv.import_croqui(args.floor, args.crq_path, apply=not args.dry_run)
    _out(res, True if args.json else False)


def cmd_floors_export_crq(args):
    drv = _connect(quiet=True)
    res = drv.export_croqui(args.floor, args.crq_path, apply=not args.dry_run)
    _out(res, True if args.json else False)


def _parse_segment(seg_str):
    if not seg_str:
        return None
    parts = seg_str.split(":")
    if len(parts) != 2:
        raise ValueError(f"Segmento inválido '{seg_str}'. Use 'X1,Y1:X2,Y2' (ex: '15,207.5:15,7.5').")
    return (_parse_coord(parts[0]), _parse_coord(parts[1]))


def cmd_stair_launch(args):
    drv = _connect(quiet=True)
    res = drv.launch_stair_flight(
        floor_top=args.floor_top,
        stair_name=args.stair,
        pt_apoio=_parse_coord(args.apoio),
        pt_lat1=_parse_coord(args.lat1) if args.lat1 else None,
        pt_lat2=_parse_coord(args.lat2) if args.lat2 else None,
        pt_base=_parse_coord(args.base),
        floor_base=args.floor_base,
        create_stair=args.create,
        flight_name=args.flight_name,
        grupo=args.grupo,
        tipo=args.tipo,
        espessura=args.espessura,
        piso=args.piso,
        espelho=args.espelho,
        primeira_face=args.primeira_face,
        revestimento=args.revestimento,
        acidental=args.acidental,
        clear_extra=args.clear_extra,
        clear_temp=args.clear_temp,
        lateral_width=args.lateral_width,
        adjust_steps=not args.no_adjust,
        guide_lat1=_parse_segment(args.guide_lat1),
        guide_lat2=_parse_segment(args.guide_lat2),
        cleanup_guides=not args.keep_guides,
    )
    _out(res, True if args.json else False)


def cmd_stair_landing(args):
    drv = _connect(quiet=True)
    res = drv.launch_stair_landing(
        floor=args.floor,
        stair_name=args.stair,
        pt_interior=_parse_coord(args.point),
        landing_name=args.name,
        grupo=args.grupo,
        espessura=args.espessura,
        elevacao=args.elevacao,
        revestimento=args.revestimento,
        acidental=args.acidental,
        clear_extra=args.clear_extra,
        clear_temp=args.clear_temp,
        create_stair=args.create,
    )
    _out(res, True if args.json else False)


def cmd_ramp_launch(args):
    from eberick_agent.core.inclined import launch_ramp
    drv = _connect(quiet=True)
    res = launch_ramp(
        drv,
        floor_top=args.floor_top,
        floor_base=args.floor_base,
        sublevel_top=args.sublevel_top,
        pt_apoio=_parse_coord(args.apoio),
        pt_lat1=_parse_coord(args.lat1) if args.lat1 else None,
        pt_lat2=_parse_coord(args.lat2) if args.lat2 else None,
        guide_lat1=_parse_segment(args.guide_lat1),
        guide_lat2=_parse_segment(args.guide_lat2),
        cleanup_guides=not args.keep_guides,
        pt_base=_parse_coord(args.base),
        name=args.name,
        tipo=args.tipo,
        ambiente=args.ambiente,
        grupo=args.grupo,
        acidental=args.acidental,
        revestimento=args.revestimento,
        espessura=args.espessura,
        ec=args.ec,
        ee=args.ee,
        enx=args.enx,
        eny=args.eny,
        enchimento_tipo=args.enchimento_tipo,
        enchimento_dim=args.enchimento_dim,
        vigota_tipo=args.vigota_tipo,
        vigota_arranjo=args.vigota_arranjo,
        vigota_altura=args.vigota_altura,
        clear_extra=args.clear_extra,
        clear_temp=args.clear_temp,
        lateral_width=args.lateral_width,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_inclined_beam(args):
    from eberick_agent.core.inclined import launch_inclined_beam
    drv = _connect(quiet=True)
    res = launch_inclined_beam(
        drv,
        floor_top=args.floor_top,
        floor_base=args.floor_base,
        from_node=args.from_node,
        from_xy=_parse_coord(args.from_xy) if args.from_xy else None,
        to_node=args.to_node,
        to_xy=_parse_coord(args.to_xy) if args.to_xy else None,
        sublevel_top=args.sublevel_top,
        sublevel_base=args.sublevel_base,
        kind=args.kind,
        name=args.name,
        ambiente=args.ambiente,
        secao_tipo=args.secao_tipo,
        bw=args.bw,
        h=args.h,
        bf=args.bf,
        hf=args.hf,
        material=args.material,
        classe=args.classe,
        familia=args.familia,
        grupo_perfil=args.grupo_perfil,
        secao_perfil=args.secao_perfil,
        rotacao=args.rotacao,
        elev_ini=args.elev_ini,
        elev_fim=args.elev_fim,
        carga_extra=args.carga_extra,
        clear_extra=args.clear_extra,
        clear_temp=args.clear_temp,
        side_xy=_parse_coord(args.side) if args.side else None,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_inclined_bar(args):
    from eberick_agent.core.inclined import launch_inclined_bar
    drv = _connect(quiet=True)
    res = launch_inclined_bar(
        drv,
        floor_top=args.floor_top,
        floor_base=args.floor_base,
        from_node=args.from_node,
        from_xy=_parse_coord(args.from_xy) if args.from_xy else None,
        to_node=args.to_node,
        to_xy=_parse_coord(args.to_xy) if args.to_xy else None,
        sublevel_top=args.sublevel_top,
        sublevel_base=args.sublevel_base,
        width=args.width,
        side_xy=_parse_coord(args.side) if args.side else None,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_pillar_verticality(args):
    from eberick_agent.core.inclined import set_pillar_verticality
    drv = _connect(quiet=True)
    names = _split_csv_list(args.name)
    res = set_pillar_verticality(
        drv,
        floor_name=args.floor,
        names=names,
        verticality=args.verticality,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_align_inclined_pillar(args):
    from eberick_agent.core.inclined import align_inclined_pillar
    drv = _connect(quiet=True)
    res = align_inclined_pillar(
        drv,
        floor_name=args.floor,
        pillar_name=args.name,
        target_floor=args.target_floor,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_crq_check_supports(args):
    from eberick_agent.core.support_audit import audit_beam_supports
    res = audit_beam_supports(
        crq_path=args.crq_path,
        short_span_cm=args.short_span,
        near_miss_cm=args.near_miss,
    )
    _out(res, True if args.json else False)


def cmd_cad_check_supports(args):
    from eberick_agent.core.support_audit import audit_beam_supports
    drv = _connect(quiet=True)
    res = audit_beam_supports(
        drv=drv,
        floor_name=args.floor,
        sublevel=args.sublevel,
        short_span_cm=args.short_span,
        near_miss_cm=args.near_miss,
    )
    _out(res, True if args.json else False)


def cmd_cad_layers_profile(args):
    from eberick_agent.core.layers import get_layer_profile, set_layer_profile
    drv = _connect(quiet=True)
    if args.profile:
        res = set_layer_profile(
            drv,
            profile_name=args.profile,
            floor_name=args.floor,
            sublevel=args.sublevel,
            window=args.window,
            apply=args.apply,
        )
    else:
        res = get_layer_profile(drv, floor_name=args.floor, sublevel=args.sublevel, window=args.window)
    _out(res, True if args.json else False)


def cmd_cad_layers_isolate(args):
    from eberick_agent.core.layers import isolate_element_layers
    drv = _connect(quiet=True)
    coords = [_parse_coord(c) for c in (args.coord or [])] or None
    res = isolate_element_layers(
        drv,
        floor_name=args.floor,
        names=_split_csv_list(args.name) if args.name else None,
        coords=coords,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_layers_hide(args):
    from eberick_agent.core.layers import hide_element_layers
    drv = _connect(quiet=True)
    coords = [_parse_coord(c) for c in (args.coord or [])] or None
    res = hide_element_layers(
        drv,
        floor_name=args.floor,
        names=_split_csv_list(args.name) if args.name else None,
        coords=coords,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_layers_list(args):
    from eberick_agent.core.layers import list_layers
    drv = _connect(quiet=True)
    res = list_layers(
        drv,
        floor_name=args.floor,
        sublevel=args.sublevel,
        window=args.window,
        in_use_only=not args.all,
    )
    _out(res, True if args.json else False)


def cmd_cad_layers_set(args):
    from eberick_agent.core.layers import set_layers
    drv = _connect(quiet=True)
    res = set_layers(
        drv,
        floor_name=args.floor,
        sublevel=args.sublevel,
        window=args.window,
        show=_split_csv_list(args.show) if args.show else None,
        hide=_split_csv_list(args.hide) if args.hide else None,
        activate=_split_csv_list(args.activate) if args.activate else None,
        deactivate=_split_csv_list(args.deactivate) if args.deactivate else None,
        current_layer=args.current,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_typical_load_list(args):
    from eberick_agent.core.typical_loads import list_typical_loads
    drv = _connect(quiet=True)
    res = list_typical_loads(
        drv,
        category=args.category,
        search=args.search,
        with_details=args.details,
        limit=args.limit,
    )
    _out(res, True if args.json else False)


def cmd_cad_typical_load_create(args):
    from eberick_agent.core.typical_loads import create_typical_load
    drv = _connect(quiet=True)
    res = create_typical_load(
        drv,
        category=args.category,
        name=args.name,
        acidental=args.acidental,
        parede_kgf_m2=args.parede_kgf_m2,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_typical_load_apply(args):
    from eberick_agent.core.typical_loads import apply_typical_load
    drv = _connect(quiet=True)
    res = apply_typical_load(
        drv,
        floor_name=args.floor,
        elem_type=args.type,
        group_name=args.group,
        targets=_split_csv_list([args.targets]),
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_crq_beams(args):
    from eberick_agent.core.crq_parser import parse_crq_beams
    res = parse_crq_beams(args.crq_path)
    if args.json:
        _out(res, True)
    else:
        print(f"Vigas/trechos com eixos geométricos reais ({len(res['beams'])} trechos):")
        for b in res["beams"]:
            print(f"  {b['beam']:6s} trecho {b['trecho_id']:3s} ({b['from_node']}->{b['to_node']}): {b['start']} -> {b['end']} | MID={b['midpoint']} | {b['bw']:.0f}x{b['h']:.0f}")


def cmd_ifc_list(args):
    drv = _connect(quiet=True)
    res = drv.list_ifc_models()
    _out(res, True if args.json else False)


def cmd_ifc_link(args):
    drv = _connect(quiet=True)
    res = drv.link_ifc(args.ifc_path, apply=not args.dry_run)
    _out(res, True if args.json else False)


def cmd_ifc_options(args):
    drv = _connect(quiet=True)
    res = drv.get_ifc_options()
    _out(res, True if args.json else False)


def cmd_ifc_export(args):
    drv = _connect(quiet=True)
    res = drv.export_ifc(
        name=args.name,
        destination_dir=args.dir,
        fmt=args.format,
        profile=args.profile,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_ifc_cut_plane(args):
    drv = _connect(quiet=True)
    cut_overrides = None
    if args.cut:
        cut_overrides = {}
        for spec in args.cut:
            parts = [p.strip() for p in spec.split(":")]
            if len(parts) < 2:
                raise ValueError(f"Formato inválido para --cut '{spec}'. Use 'Pavimento:Sup[:Inf]' (ex: 'Baldrame:150:-30' ou '*:150:-25').")
            fl = parts[0]
            ov = {}
            if parts[1] != "":
                ov["sup"] = float(parts[1].replace(",", "."))
            if len(parts) >= 3 and parts[2] != "":
                ov["inf"] = float(parts[2].replace(",", "."))
            cut_overrides[fl] = ov

    res = drv.ifc_cut_plane(
        model_name=args.model,
        scope=args.scope,
        groups=args.group,
        exclude_groups=args.exclude_group,
        floors=args.floor,
        cut_overrides=cut_overrides,
        inspect_only=args.inspect,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def _parse_coord_2_or_3(s):
    parts = [p.strip() for p in s.split(",")]
    if len(parts) not in (2, 3):
        raise ValueError(f"Coordenada inválida '{s}'. Use 'X,Y' ou 'X,Y,Z' (ex: '400,100' ou '400,100,0').")
    return tuple(float(p.replace(",", ".")) for p in parts)


def cmd_ifc_align(args):
    drv = _connect(quiet=True)
    res = drv.align_ifc(
        model_name=args.model,
        dx=args.dx,
        dy=args.dy,
        dz=args.dz,
        angle=args.angle,
        positioning=args.positioning,
        from_ifc=_parse_coord_2_or_3(args.from_ifc) if args.from_ifc else None,
        to_struct=_parse_coord_2_or_3(args.to_struct) if args.to_struct else None,
        from_ifc2=_parse_coord_2_or_3(args.from_ifc2) if args.from_ifc2 else None,
        to_struct2=_parse_coord_2_or_3(args.to_struct2) if args.to_struct2 else None,
        reset=args.reset,
        inspect_only=args.inspect,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_ifc_inspect(args):
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer
    an = IFCAnalyzer(args.ifc_path)
    res = an.inspect_summary()
    if args.json:
        _out(res, True)
    else:
        print(f"=== IFC: {os.path.basename(res['file'])} ({res['file_size_mb']} MB) ===")
        print(f"Schema: {res['schema']} | Unidade: {res['length_unit']} | Projeto: {res['project']} | Edificação: {res['building']}")
        print(f"\nPavimentos ({len(res['storeys'])}):")
        for s in res["storeys"]:
            c = s["counts"]
            hd = f"pé-direito={s['height_to_next_cm']}cm" if s["height_to_next_cm"] else "topo"
            print(f"  - {s['name']:18s} | Z={s['elevation_cm']:7.1f}cm ({s['elevation_m']:6.3f}m) | {hd:18s} | paredes={c['walls']} lajes={c['slabs']} vigas={c['beams']} pilares={c['columns']} portas={c['doors']} janelas={c['windows']} escadas={c['stairs']}")
        print("\nTop classes IFC:")
        for k, v in list(res["element_counts"].items())[:15]:
            print(f"  {k:28s}: {v}")


def cmd_ifc_storeys(args):
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer
    an = IFCAnalyzer(args.ifc_path)
    storeys = an.get_storeys()
    res = {"file": os.path.abspath(args.ifc_path), "storeys": storeys}
    if args.json:
        _out(res, True)
    else:
        for s in storeys:
            hd = f"{s['height_to_next_cm']:.1f}cm" if s["height_to_next_cm"] else "-"
            print(f"{s['index']+1}. {s['name']:18s} | Z={s['elevation_cm']:7.1f}cm ({s['elevation_m']:6.3f}m) | H_prox={hd:8s} | {s['counts']}")


def cmd_ifc_elements(args):
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer
    an = IFCAnalyzer(args.ifc_path)
    t = args.type.lower()
    if t == "all":
        res = an.extract_storey_plan_data(storey=args.storey, min_wall_thickness_cm=args.min_wall_thickness)
    elif t == "walls":
        items = an.extract_walls(storey=args.storey, min_thickness_cm=args.min_wall_thickness)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(items), "walls": items}
    elif t == "slabs":
        items = an.extract_slabs(storey=args.storey)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(items), "slabs": items}
    elif t in ("beams", "columns"):
        bc = an.extract_beams_and_columns(storey=args.storey)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(bc[t]), t: bc[t]}
    elif t == "stairs":
        items = an.extract_stairs(storey=args.storey)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(items), "stairs": items}
    elif t == "openings":
        items = an.extract_openings_standalone(storey=args.storey)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(items), "openings": items}
    elif t == "spaces":
        items = an.extract_spaces(storey=args.storey)
        res = {"file": an.ifc_path, "storey": args.storey, "count": len(items), "spaces": items}
    else:
        raise ValueError(f"Tipo inválido: {args.type}")

    if args.out_json:
        outp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(outp) or ".", exist_ok=True)
        with open(outp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res = {"saved_json": outp, "counts": res.get("counts") or {"count": res.get("count")}}
    _out(res, True if args.json else False)


def cmd_ifc_plan(args):
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer
    an = IFCAnalyzer(args.ifc_path)
    data = an.extract_storey_plan_data(storey=args.storey, min_wall_thickness_cm=args.min_wall_thickness)
    out = {"file": an.ifc_path, "storey": args.storey, "counts": data["counts"], "bbox_cm": data["bbox_cm"]}

    if args.out_dxf:
        out["dxf"] = an.export_floor_plan_dxf(
            args.out_dxf,
            storey=args.storey,
            min_wall_thickness_cm=args.min_wall_thickness,
            unit=args.unit,
            origin_zero=args.origin_zero,
            include_axes=(not args.no_axes),
            include_labels=args.labels,
            plan_data=data,
        )
    if args.out_png:
        out["png"] = an.export_floor_plan_png(
            args.out_png,
            storey=args.storey,
            min_wall_thickness_cm=args.min_wall_thickness,
            plan_data=data,
        )
    if args.out_json:
        outp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(outp) or ".", exist_ok=True)
        with open(outp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        out["json"] = outp
    _out(out, True if args.json else False)


# ------------------------------------------------------------------
# Desenho (Planta de arquitetura sob Croqui -> Forma -> Desenho)
# ------------------------------------------------------------------

def cmd_desenho_open(args):
    drv = _connect(quiet=True)
    tab = drv.open_pavimento_desenho(args.floor)
    _out({"floor": args.floor, "active_tab": tab, "prompt": drv.get_prompt()}, True if args.json else False)


def cmd_desenho_import_dxf(args):
    drv = _connect(quiet=True)
    origin_xy = _parse_coord(args.origin) if args.origin else None
    res = drv.import_dxf_to_desenho(
        floor_name=args.floor,
        dxf_path=args.dxf_path,
        scale_mode=args.scale_mode,
        orig_scale=args.orig_scale,
        orig_unit=args.orig_unit,
        layer_mode=args.layer_mode,
        target_layer=args.layer,
        import_hatches=args.hatches,
        origin_xy=origin_xy,
        apply=(not args.dry_run),
    )
    _out(res, True if args.json else False)


def cmd_desenho_origin(args):
    drv = _connect(quiet=True)
    res = drv.set_desenho_origin(args.floor, args.x, args.y)
    _out(res, True if args.json else False)


def cmd_desenho_from_ifc(args):
    from eberick_agent.core.ifc_analyzer import IFCAnalyzer
    an = IFCAnalyzer(args.ifc_path)
    st_ifc = args.storey or args.floor
    data = an.extract_storey_plan_data(storey=st_ifc, min_wall_thickness_cm=args.min_wall_thickness)
    if args.out_dxf:
        dxf_path = os.path.abspath(args.out_dxf)
    else:
        slug = "".join(c if c.isalnum() else "_" for c in st_ifc).strip("_") or "planta"
        dxf_path = os.path.join(os.path.dirname(os.path.abspath(args.ifc_path)), f"planta_{slug}.dxf")
    dxf_info = an.export_floor_plan_dxf(
        dxf_path,
        storey=st_ifc,
        min_wall_thickness_cm=args.min_wall_thickness,
        unit="cm",
        origin_zero=args.origin_zero,
        include_axes=(not args.no_axes),
        include_labels=args.labels,
        plan_data=data,
    )
    png_info = None
    if args.out_png:
        png_info = an.export_floor_plan_png(args.out_png, storey=st_ifc, min_wall_thickness_cm=args.min_wall_thickness, plan_data=data)

    drv = _connect(quiet=True)
    origin_xy = _parse_coord(args.origin) if args.origin else None
    imp_res = drv.import_dxf_to_desenho(
        floor_name=args.floor,
        dxf_path=dxf_path,
        scale_mode="auto",
        orig_scale="1:1",
        orig_unit="Centímetros",
        layer_mode=args.layer_mode,
        target_layer=args.layer,
        import_hatches=False,
        origin_xy=origin_xy,
        apply=(not args.dry_run),
    )
    _out({"ifc_extract": dxf_info, "png": png_info, "eberick_import": imp_res}, True if args.json else False)


def cmd_presize(args):
    from eberick_agent.core.presizer import (
        export_presized_model_to_crq,
        load_model_from_dxf,
        load_model_from_ifc,
        place_pillars_on_model,
        presize_model,
    )

    if args.ifc:
        model = load_model_from_ifc(
            args.ifc,
            storey_filter=args.storey,
            min_wall_thickness_cm=args.min_wall_thickness,
            default_live_load_kgf_m2=args.live_load,
            default_rev_load_kgf_m2=args.rev_load,
        )
    elif args.dxf:
        model = load_model_from_dxf(
            args.dxf,
            floor_names=args.floor_name,
            floor_height_cm=args.floor_height,
            unit=args.unit,
            default_live_load_kgf_m2=args.live_load,
            default_rev_load_kgf_m2=args.rev_load,
        )
    elif args.model_json:
        with open(args.model_json, "r", encoding="utf-8") as f:
            model = json.load(f)
    else:
        raise ValueError("Informe --ifc <arquivo.ifc>, --dxf <planta.dxf> ou --model-json <modelo.json>.")

    if not args.keep_pillars:
        place_pillars_on_model(
            model,
            target_span_cm=args.target_span,
            min_pillar_dist_cm=args.min_pillar_dist,
        )

    report = presize_model(
        model,
        mode=args.mode,
        target_span_cm=args.target_span,
        beam_ratio=args.beam_ratio,
        round_h_cm=args.round_h,
        fck_mpa=args.fck,
    )

    if args.out_crq_dir:
        report["exported_crq"] = export_presized_model_to_crq(model, args.out_crq_dir)

    if args.out_json:
        outp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(outp) or ".", exist_ok=True)
        with open(outp, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        report["saved_json"] = outp

    if args.json:
        _out(report, True)
    else:
        p = report["parameters"]
        print(f"=== Pré-Dimensionamento ({report['mode'].upper()}) | fonte={report['source_type']} | vão-alvo={p['target_span_cm']}cm | L/{p['beam_ratio']} | fck={p['fck_mpa']}MPa ===")
        for fl in report["floors"]:
            s = fl["summary"]
            print(f"\n[{fl['floor']}] Z={fl['elevation_cm']}cm | H={fl['height_cm']}cm | Pilares={s['pillars']} | Vigas={s['beams']} (h_max={s['max_beam_h_cm']}cm) | Lajes={s['slabs']} | N_d_max={s['max_pillar_Nd_tf']}tf")
            if s["low_effort_pillars"]:
                print(f"  [Candidatos à racionalização (<15% util.): {', '.join(s['low_effort_pillars'])}]")
            for b in fl["beams"][:8]:
                m_str = ""
                if b.get("efforts"):
                    m_max = max(e["M_max_d_kgfm"] for e in b["efforts"])
                    d_max = max(e["deflection_els_cm"] for e in b["efforts"])
                    m_str = f" | M_d={m_max:.0f}kgf.m | flecha={d_max:.2f}cm"
                print(f"  Viga {b['name']:5s}: {b['bw_cm']:.0f}x{b['h_cm']:.0f}cm | vãos={b['spans_cm']}{m_str}")
            if len(fl["beams"]) > 8:
                print(f"  ... (+{len(fl['beams']) - 8} vigas)")
            for pil in fl["pillars"][:8]:
                print(f"  Pilar {pil['name']:4s} ({pil['position_type']:7s}): {pil['b_cm']:.0f}x{pil['h_cm']:.0f}cm rot={pil['rot_deg']:.0f}° | Nd={pil['N_d_kgf']/1000:.1f}tf | util={pil['util_pct']}%")
            if len(fl["pillars"]) > 8:
                print(f"  ... (+{len(fl['pillars']) - 8} pilares)")
        if report.get("exported_crq"):
            print("\nArquivos .crq gerados:")
            for c in report["exported_crq"]:
                print(f"  - {c['floor']}: {c['crq_path']} ({c['pillars']} pilares, {c['vigas']} vigas)")


def cmd_analyze_process(args):
    drv = _connect(quiet=True)
    # Presets para otimizar tempo em projetos grandes:
    #   portico  -> só análise estática linear (integridade do pórtico)
    #   elu      -> análise estática + dimensionamento de elementos (sem flechas ELS)
    #   els      -> análise estática + deslocamentos pórtico e lajes (sem dimensionar)
    #   completo -> tudo (ELU + dimensionamento + redistribuição + flechas pórtico e lajes)
    preset = (args.preset or "completo").lower()
    if preset == "portico":
        do_elu, do_dim, do_redist, do_fp, do_fl = True, False, False, False, False
    elif preset == "elu":
        do_elu, do_dim, do_redist, do_fp, do_fl = True, True, False, False, False
    elif preset == "els":
        do_elu, do_dim, do_redist, do_fp, do_fl = True, False, False, True, True
    else:
        do_elu, do_dim, do_redist, do_fp, do_fl = True, True, True, True, True

    if args.no_elu:
        do_elu = False
    if args.no_dim:
        do_dim = False
    if args.no_redist:
        do_redist = False
    if args.no_flechas_portico:
        do_fp = False
    if args.no_flechas_lajes:
        do_fl = False

    res = drv.process_structure(
        analise_estatica=do_elu,
        etapas_construtivas=args.etapas,
        dimensionar=do_dim,
        verificar_redistribuicao=do_redist,
        flechas_portico=do_fp,
        flechas_portico_fissurada=(not args.rigidez_configurada),
        flechas_lajes=do_fl,
        flechas_lajes_fissurada=(not args.rigidez_configurada),
        dinamica_portico=args.dinamica_portico,
        dinamica_lajes=args.dinamica_lajes,
        generate_diagnostico=args.diagnostico,
        apply=args.apply,
    )
    res["preset"] = preset
    _out(res, True if args.json else False)


def cmd_analyze_errors(args):
    drv = _connect(quiet=True)
    res = drv.get_sizing_errors(close_after=(not args.keep_open))
    if args.json:
        _out(res, True)
    else:
        print(f"=== Erros de Dimensionamento ({res['total_elements_with_errors']} elemento(s)) ===")
        for e in res["errors"]:
            tag = f"{e['pavimento']} / {e['categoria']}" if e.get("categoria") and e["categoria"] != e["pavimento"] else e["pavimento"]
            print(f"  - [{tag}] {e['elemento']}: {e['erro']}")
            for d in e.get("detalhes") or []:
                print(f"      * {d}")


def cmd_analyze_report(args):
    from eberick_agent.core.report_parser import (
        find_project_docs_dir,
        parse_diagnostico_html,
        parse_mensagens_analise_html,
        render_executive_report_md,
    )

    sizing_errs = None
    if args.refresh or args.include_errors:
        drv = _connect(quiet=True)
        if args.refresh:
            drv.generate_eberick_report("diagnostico")
            drv.generate_eberick_report("analise", "Mensagens da análise")
        if args.include_errors:
            sizing_errs = drv.get_sizing_errors(close_after=True)

    target = os.path.abspath(args.path)
    diag = None
    mensagens = None
    if os.path.isfile(target) and target.lower().endswith(".html"):
        if "mensagens" in os.path.basename(target).lower():
            mensagens = parse_mensagens_analise_html(target)
        else:
            diag = parse_diagnostico_html(target)
    else:
        docs_dir = find_project_docs_dir(target)
        if not docs_dir:
            raise FileNotFoundError(
                f"Pasta 'Documentos\\Eberick' com relatórios HTML não encontrada a partir de: {target}"
            )
        dp = os.path.join(docs_dir, "Diagnostico_estrutura.html")
        mp = os.path.join(docs_dir, "Mensagens_da_analise.html")
        if os.path.exists(dp):
            diag = parse_diagnostico_html(dp)
        if os.path.exists(mp):
            mensagens = parse_mensagens_analise_html(mp)

    out = {"diagnostico": diag, "mensagens_analise": mensagens, "erros_dimensionamento": sizing_errs}
    md_text = render_executive_report_md(diag=diag, sizing_errors=sizing_errs)

    if args.out_md:
        mp_out = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp_out) or ".", exist_ok=True)
        with open(mp_out, "w", encoding="utf-8") as f:
            f.write(md_text)
        out["saved_md"] = mp_out
    if args.out_json:
        jp_out = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp_out) or ".", exist_ok=True)
        with open(jp_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp_out

    if args.json:
        _out(out, True)
    else:
        print(md_text)


def cmd_analyze_elements(args):
    from eberick_agent.core.element_extractor import (
        extract_all_elements,
        render_detailed_elements_md,
    )
    drv = _connect(quiet=True)
    types = [t.strip() for t in args.types.split(",") if t.strip()] if args.types else None
    out = extract_all_elements(
        drv,
        floors=args.floor,
        types=types,
        project_dir=args.project_dir,
        include_deflections=args.include_deflections,
    )
    md_text = render_detailed_elements_md(out)

    if args.out_md:
        mp_out = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp_out) or ".", exist_ok=True)
        with open(mp_out, "w", encoding="utf-8") as f:
            f.write(md_text)
        out["saved_md"] = mp_out
    if args.out_json:
        jp_out = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp_out) or ".", exist_ok=True)
        with open(jp_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp_out

    if args.json:
        _out(out, True)
    else:
        print(md_text)


def cmd_analyze_deflections(args):
    from eberick_agent.core.element_extractor import (
        extract_beam_deflections_floor,
        render_detailed_elements_md,
    )
    drv = _connect(quiet=True)
    floors = args.floor or [p["nome"] for p in drv.list_floors().get("pavimentos", [])]
    blocks = []
    for fl in floors:
        out_dxf = None
        if args.out_dxf_dir:
            os.makedirs(os.path.abspath(args.out_dxf_dir), exist_ok=True)
            safe_fl = "".join(c if c.isalnum() or c in "-_" else "_" for c in fl)
            out_dxf = os.path.join(os.path.abspath(args.out_dxf_dir), f"deslocamentos_{safe_fl}.dxf")
        blocks.append(extract_beam_deflections_floor(drv, fl, out_dxf=out_dxf))

    out = {"project": drv.get_project_name(), "floors": floors, "deslocamentos_vigas": blocks}
    md_text = render_detailed_elements_md(out)

    if args.out_md:
        mp_out = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp_out) or ".", exist_ok=True)
        with open(mp_out, "w", encoding="utf-8") as f:
            f.write(md_text)
        out["saved_md"] = mp_out
    if args.out_json:
        jp_out = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp_out) or ".", exist_ok=True)
        with open(jp_out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp_out

    if args.json:
        _out(out, True)
    else:
        print(md_text)


def _split_csv_list(vals):
    if not vals:
        return None
    out = []
    for v in vals:
        out.extend(x.strip() for x in v.split(",") if x.strip())
    return out or None


def cmd_elements_find(args):
    from eberick_agent.core.element_query import search_elements
    drv = None if args.crq else _connect(quiet=True)
    out = search_elements(
        drv=drv,
        floors=args.floor,
        sublevel=args.sublevel,
        include_sublevels=(not args.no_sublevels),
        name=args.name,
        regex=args.regex,
        elem_types=_split_csv_list(args.type),
        crq_files=args.crq,
    )
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp
    if args.json:
        _out(out, True)
    else:
        print(f"=== Elementos encontrados ({out['count']}) — {out['projeto']} ===")
        print(f"{'Pavimento':16s} | {'Subnível':22s} | {'Nome':10s} | {'Tipo':14s} | {'Proc.':5s} | Geometria")
        print("-" * 105)
        for el in out["elementos"]:
            sub = el.get("subnivel") or "-"
            proc = "sim" if el.get("processado") else "não"
            print(f"{(el.get('pavimento') or '-'):16s} | {sub:22s} | {el['nome']:10s} | {el['tipo']:14s} | {proc:5s} | {el.get('resumo_geometria','')}")
        if out.get("warnings"):
            print("\nAvisos:", "; ".join(out["warnings"]))


def cmd_elements_get(args):
    from eberick_agent.core.element_query import get_element_info
    drv = None if args.crq else _connect(quiet=True)
    out = get_element_info(
        drv=drv,
        name=args.name,
        regex=args.regex,
        floors=args.floor,
        sublevel=args.sublevel,
        include_sublevels=args.include_sublevels,
        elem_types=_split_csv_list(args.type),
        fields=_split_csv_list(args.fields),
        project_dir=args.project_dir,
        crq_files=args.crq,
    )
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["saved_json"] = jp
    _out(out, True if args.json else False)


def cmd_optimize_plan(args):
    from eberick_agent.core.optimizer import diagnose_and_plan, render_optimization_plan_md
    drv = _connect(quiet=True)
    plan = diagnose_and_plan(
        drv,
        project_dir=args.project_dir,
        floors=args.floor,
        max_pillar_taxa_pct=args.max_pillar_taxa,
        round_h_cm=args.round_h,
        include_rebar_tuning=(not args.no_rebar_tuning),
    )
    md_text = render_optimization_plan_md(plan)
    if args.out_md:
        mp = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp) or ".", exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            f.write(md_text)
        plan["saved_md"] = mp
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        plan["saved_json"] = jp
    if args.json:
        _out(plan, True)
    else:
        print(md_text)


def cmd_optimize_edit_section(args):
    from eberick_agent.core.optimizer import edit_beam_section, edit_pillar_section
    drv = _connect(quiet=True)
    et = args.elem_type.strip().lower()
    if et in ("viga", "vigas"):
        if not args.floor:
            raise ValueError("--floor é obrigatório para editar seção de viga.")
        spans = [int(x) for x in _split_csv_list(args.spans)] if args.spans else None
        res = edit_beam_section(
            drv,
            floor_name=args.floor,
            beam_name=args.name,
            bw_cm=args.bw if args.bw is not None else args.b,
            h_cm=args.h,
            span_indices=spans,
            recalculate=(not args.no_recalc),
            apply=args.apply,
        )
    elif et in ("pilar", "pilares"):
        lances = _split_csv_list(args.lances) if args.lances else None
        res = edit_pillar_section(
            drv,
            pillar_name=args.name,
            b_cm=args.b if args.b is not None else args.bw,
            h_cm=args.h,
            lances=lances,
            recalculate=(not args.no_recalc),
            apply=args.apply,
        )
    else:
        raise ValueError(f"Tipo inválido '{args.elem_type}'. Use 'viga' ou 'pilar'.")
    _out(res, True if args.json else False)


def cmd_optimize_set_rebar(args):
    from eberick_agent.core.optimizer import set_element_rebar
    drv = _connect(quiet=True)
    res = set_element_rebar(
        drv,
        elem_type=args.elem_type,
        elem_name=args.name,
        new_value=args.value,
        floor_name=args.floor,
        target=args.target,
        row_index=args.row,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_optimize_native(args):
    from eberick_agent.core.optimizer import run_native_optimizer
    drv = _connect(quiet=True)
    res = run_native_optimizer(
        drv,
        target=args.target,
        mode=args.mode,
        scope=args.scope,
        floor_name=args.floor,
        elem_name=args.name,
        apply_changes=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_optimize_evaluate(args):
    from eberick_agent.core.optimizer import (
        evaluate_sections_native,
        render_evaluation_report_md,
    )
    drv = _connect(quiet=True)
    res = evaluate_sections_native(
        drv,
        elem_type=args.elem_type,
        elem_name=args.name,
        floor_name=args.floor,
        pavimento_pilar=args.pavimento_pilar,
        materiais=args.materiais,
        incluir_execucao=(not args.sem_execucao),
        otimizar_altura=(not args.sem_altura),
        passo_altura_cm=args.passo_altura,
        acrescimos_altura=args.acrescimos_altura,
        reducoes_altura=args.reducoes_altura,
        otimizar_largura=args.otimizar_largura,
        passo_largura_cm=args.passo_largura,
        acrescimos_largura=args.acrescimos_largura,
        reducoes_largura=args.reducoes_largura,
        project_dir=args.project_dir,
        apply_best=args.apply_best,
        apply=args.apply,
    )
    md_text = render_evaluation_report_md(res)
    if args.out_md:
        mp = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp) or ".", exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            f.write(md_text)
        res["saved_md"] = mp
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res["saved_json"] = jp
    if args.json:
        _out(res, True)
    else:
        if res.get("resultado_custos"):
            print(md_text)
        else:
            _out(res, False)


def cmd_optimize_run(args):
    from eberick_agent.core.optimizer import run_optimization_cycle
    drv = _connect(quiet=True)
    only_ids = _split_csv_list(args.ids) if args.ids else None
    res = run_optimization_cycle(
        drv,
        project_dir=args.project_dir,
        floors=args.floor,
        max_priority=args.max_priority,
        only_ids=only_ids,
        max_pillar_taxa_pct=args.max_pillar_taxa,
        round_h_cm=args.round_h,
        reprocess_preset=args.reprocess_preset,
        apply=args.apply,
    )
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res["saved_json"] = jp
    if args.json:
        _out(res, True)
    else:
        if res.get("markdown_plan"):
            print(res["markdown_plan"])
        else:
            _out(res, False)


# ------------------------------------------------------------------
# CAD Interativo (Prompt/Send/Locate) & Edição Estrutural Básica
# ------------------------------------------------------------------

def cmd_cad_prompt(args):
    from eberick_agent.core.cad_editor import read_cad_prompt
    drv = _connect(quiet=True)
    res = read_cad_prompt(drv, floor_name=args.floor, sublevel=args.sublevel)
    if args.json:
        _out(res, True)
    else:
        print(f"Prompt: {res['prompt']!r}" + (f" | Aba: {res['active_tab']}" if res.get("active_tab") else ""))
        if res.get("open_dialogs"):
            print("Diálogos abertos:", res["open_dialogs"])


def cmd_cad_send(args):
    from eberick_agent.core.cad_editor import send_cad_input
    drv = _connect(quiet=True)
    res = send_cad_input(
        drv,
        text=args.text,
        floor_name=args.floor,
        sublevel=args.sublevel,
        cancel_before=args.cancel_before,
        expect_prompt=args.expect,
        end_esc=args.end_esc,
        wait_after=args.wait,
    )
    if args.json:
        _out(res, True)
    else:
        print(f"[{res['prompt_before']!r}] --({res['sent']!r})--> [{res['prompt_after']!r}]")
        if res.get("expect_prompt") is not None:
            print(f"Validação --expect {res['expect_prompt']!r}: {'OK' if res['matched_expect'] else 'FALHOU'}")
        if res.get("opened_dialog"):
            print(f"Diálogo aberto: {res['opened_dialog'].get('title')} ({res['opened_dialog'].get('controls_count', 0)} controles)")


def cmd_cad_run(args):
    from eberick_agent.core.cad_editor import run_cad_interactive
    drv = _connect(quiet=True)
    res = run_cad_interactive(
        drv,
        command=args.command,
        steps=args.step or [],
        floor_name=args.floor,
        sublevel=args.sublevel,
        cancel_before=(not args.keep_active),
        confirm_enter=args.confirm_enter,
        end_esc=args.end_esc,
        wait_after=args.wait,
    )
    if args.json:
        _out(res, True)
    else:
        for st in res["steps"]:
            print(f"  [{st['step']}] {st['prompt_before']!r} --({st['sent']!r})--> {st['prompt_after']!r}")
        print(f"Prompt final: {res['final_prompt']!r}")


def cmd_cad_locate(args):
    from eberick_agent.core.cad_editor import locate_elements_in_croqui
    drv = None if args.crq else _connect(quiet=True)
    res = locate_elements_in_croqui(
        drv=drv,
        floor_name=args.floor,
        sublevel=args.sublevel,
        names=_split_csv_list(args.name),
        regex=args.regex,
        elem_types=_split_csv_list(args.type),
        crq_path=args.crq,
    )
    if args.json:
        _out(res, True)
    else:
        print(f"=== Localização no Croqui ({res['count']}) — {res['pavimento']}" + (f" / {res['subnivel']}" if res.get("subnivel") else "") + " ===")
        print(f"{'Nome':10s} | {'Tipo':14s} | {'Pick XY (cm)':20s} | Detalhes")
        print("-" * 88)
        for el in res["elementos"]:
            pxy = f"{el['pick_xy'][0]:.2f}, {el['pick_xy'][1]:.2f}" if el.get("pick_xy") else "-"
            det = f"{len(el.get('trechos', []))} trecho(s) {el.get('secao_cm','')}" if el["tipo"] == "viga" else (el.get("secao_cm") or (f"h={el.get('espessura_cm')} cm" if el.get("espessura_cm") else ""))
            print(f"{el['nome']:10s} | {el['tipo']:14s} | {pxy:20s} | {det}")


def cmd_cad_delete(args):
    from eberick_agent.core.cad_editor import delete_elements
    drv = _connect(quiet=True)
    coords = [_parse_coord(c) for c in (args.coord or [])] or None
    res = delete_elements(
        drv,
        floor_name=args.floor,
        names=_split_csv_list(args.name),
        regex=args.regex,
        elem_types=_split_csv_list(args.type),
        coords=coords,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_beam_to_bar(args):
    from eberick_agent.core.cad_editor import beams_to_bars
    drv = _connect(quiet=True)
    res = beams_to_bars(drv, floor_name=args.floor, beam_names=_split_csv_list(args.name), sublevel=args.sublevel, apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_pillar_to_node(args):
    from eberick_agent.core.cad_editor import pillars_to_nodes
    drv = _connect(quiet=True)
    res = pillars_to_nodes(drv, floor_name=args.floor, pillar_names=_split_csv_list(args.name), sublevel=args.sublevel, apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_convert_pillar(args):
    from eberick_agent.core.cad_editor import pillars_to_foundations
    drv = _connect(quiet=True)
    res = pillars_to_foundations(drv, floor_name=args.floor, pillar_names=_split_csv_list(args.name), mode=args.to, apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_remove_stack(args):
    from eberick_agent.core.cad_editor import remove_pillar_stack
    drv = _connect(quiet=True)
    res = remove_pillar_stack(drv, floor_name=args.floor, pillar_names=_split_csv_list(args.name), apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_add_beam_span(args):
    from eberick_agent.core.cad_editor import add_beam_span
    drv = _connect(quiet=True)
    via = [_parse_coord(c) for c in (args.via or [])] or None
    res = add_beam_span(
        drv,
        floor_name=args.floor,
        beam_name=args.beam,
        to_xy=_parse_coord(args.to_coord) if args.to_coord else None,
        to_node_name=args.to_node,
        via_points=via,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_divide_beam(args):
    from eberick_agent.core.cad_editor import divide_beam
    drv = _connect(quiet=True)
    res = divide_beam(
        drv,
        floor_name=args.floor,
        beam_name=args.beam,
        point_xy=_parse_coord(args.at) if args.at else None,
        node_name=args.node,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_fixity(args):
    from eberick_agent.core.cad_editor import set_structural_fixity
    drv = _connect(quiet=True)
    res = set_structural_fixity(
        drv,
        floor_name=args.floor,
        elem_type=args.elem_type,
        names=_split_csv_list(args.name),
        fixity=args.mode,
        node_name=args.node,
        node_xy=_parse_coord(args.node_coord) if args.node_coord else None,
        end=args.end,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_beam_links(args):
    from eberick_agent.core.cad_editor import apply_beam_links
    drv = _connect(quiet=True)
    res = apply_beam_links(
        drv,
        floor_name=args.floor,
        mode=args.mode,
        extremo_viga=args.extremo_viga,
        extremo_pilar=args.extremo_pilar,
        interno_pilar=args.interno_pilar,
        extremo_parede=args.extremo_parede,
        interno_parede=args.interno_parede,
        beam_names=_split_csv_list(args.name),
        floors=_split_csv_list(args.floors),
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_foundation_links(args):
    from eberick_agent.core.cad_editor import set_foundation_links
    drv = _connect(quiet=True)
    dofs = None
    if args.dof:
        dofs = {}
        for entry in args.dof:
            # Format: dx=Fixo  OR  dz=Elástico:5000
            if "=" not in entry:
                raise ValueError(f"--dof inválido: '{entry}'. Use formato eixo=Modo[:K], ex.: dz=Elástico:5000")
            k, v = entry.split("=", 1)
            if ":" in v:
                m, kv = v.split(":", 1)
                dofs[k.strip()] = (m.strip(), float(kv.strip()))
            else:
                dofs[k.strip()] = (v.strip(), None)
    res = set_foundation_links(
        drv,
        floor_name=args.floor,
        link_type=args.link_type,
        foundation_names=_split_csv_list(args.name),
        all_foundations=args.all,
        dof_settings=dofs,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_slab_fixity(args):
    from eberick_agent.core.cad_editor import set_slab_fixity
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in (args.coord or [])] or None
    res = set_slab_fixity(
        drv,
        floor_name=args.floor,
        mode=args.mode,
        bar_names=_split_csv_list(args.bar),
        bar_points=pts,
        slab_name=args.slab,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_copy_data(args):
    from eberick_agent.core.cad_editor import copy_data
    drv = _connect(quiet=True)
    t_coords = [_parse_coord(c) for c in (args.to_coord or [])] or None
    res = copy_data(
        drv,
        floor_name=args.floor,
        source_name=args.source,
        source_xy=_parse_coord(args.from_coord) if args.from_coord else None,
        properties=_split_csv_list(args.props),
        target_names=_split_csv_list(args.to),
        target_coords=t_coords,
        target_floors=_split_csv_list(args.to_floors),
        scope=args.scope,
        elem_type=args.type,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_unify_beams(args):
    from eberick_agent.core.cad_editor import unify_beams
    drv = _connect(quiet=True)
    res = unify_beams(drv, floor_name=args.floor, beam_names=_split_csv_list(args.name), sublevel=args.sublevel, apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_rotate_pillar(args):
    from eberick_agent.core.cad_editor import rotate_pillar
    drv = _connect(quiet=True)
    res = rotate_pillar(
        drv,
        floor_name=args.floor,
        pillar_name=args.name,
        angle=args.angle,
        ref_xy=_parse_coord(args.ref) if args.ref else None,
        fix_vertex_xy=_parse_coord(args.fix_vertex) if args.fix_vertex else None,
        fix_point_xy=_parse_coord(args.fix_point) if args.fix_point else None,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_node(args):
    from eberick_agent.core.cad_editor import manage_nodes
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in (args.coord or [])]
    res = manage_nodes(
        drv,
        floor_name=args.floor,
        action=args.action,
        points=pts,
        bar_name=args.bar,
        bar_xy=_parse_coord(args.bar_coord) if args.bar_coord else None,
        new_xy=_parse_coord(args.to) if args.to else None,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_fix_section(args):
    from eberick_agent.core.cad_editor import fix_section
    drv = _connect(quiet=True)
    res = fix_section(
        drv,
        floor_name=args.floor,
        elem_type=args.elem_type,
        name=args.name,
        center=(not args.face),
        face_or_vertex_xy=_parse_coord(args.face) if args.face else None,
        fix_point_or_dist=args.fix_at,
        span_index=args.span,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_opening(args):
    from eberick_agent.core.cad_editor import manage_openings
    drv = _connect(quiet=True)
    res = manage_openings(
        drv,
        floor_name=args.floor,
        kind=args.kind,
        point_xy=_parse_coord(args.at) if args.at else None,
        p2_xy=_parse_coord(args.to) if args.to else None,
        radius=args.radius,
        slab_name=args.slab,
        beam_name=args.beam,
        hole_orientation=args.orientation,
        hole_shape=args.shape,
        width_b=args.b,
        height_h=args.h,
        dist_top=args.dist_top,
        dist_face=args.dist_face,
        remove_elements=args.remove_elements,
        remove_floors=_split_csv_list(args.floors),
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_camber(args):
    from eberick_agent.core.cad_editor import add_camber
    drv = _connect(quiet=True)
    res = add_camber(
        drv,
        floor_name=args.floor,
        value_cm=args.value,
        beam_name=args.beam,
        point_xy=_parse_coord(args.at) if args.at else None,
        label=args.label,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_load(args):
    from eberick_agent.core.cad_editor import manage_loads
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in (args.coord or [])] or None
    res = manage_loads(
        drv,
        floor_name=args.floor,
        kind=args.kind,
        action_type=args.action_type,
        value=args.value,
        points=pts,
        target_names=_split_csv_list(args.name),
        fx_tf=args.fx,
        fy_tf=args.fy,
        fz_tf=args.fz,
        mx_kgfm=args.mx,
        my_kgfm=args.my,
        mz_kgfm=args.mz,
        replace_existing=args.replace,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_cut(args):
    from eberick_agent.core.cad_editor import manage_cuts
    drv = _connect(quiet=True)
    res = manage_cuts(
        drv,
        floor_name=args.floor,
        kind=args.kind,
        label=args.label,
        scale=args.scale,
        planified=args.planified,
        projection=args.projection,
        projection_floors=_split_csv_list(args.floors),
        p1_xy=_parse_coord(args.p1) if args.p1 else None,
        p2_xy=_parse_coord(args.p2) if args.p2 else None,
        limit_xy=_parse_coord(args.limit) if args.limit else None,
        beam_names=_split_csv_list(args.beam),
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_renumber(args):
    from eberick_agent.core.cad_editor import renumber_elements
    drv = _connect(quiet=True)
    res = renumber_elements(
        drv,
        floor_name=args.floor,
        scope=args.scope,
        tolerance_cm=args.tolerance,
        select_all=(not args.keep_selection),
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_move_text(args):
    from eberick_agent.core.cad_editor import reposition_text
    drv = _connect(quiet=True)
    res = reposition_text(
        drv,
        floor_name=args.floor,
        elem_type=args.elem_type,
        name=args.name,
        dest_xy=_parse_coord(args.to),
        vertex_xy=_parse_coord(args.vertex) if args.vertex else None,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_check(args):
    from eberick_agent.core.cad_editor import check_model_cad
    drv = _connect(quiet=True)
    res = check_model_cad(drv, floor_name=args.floor, check=args.check)
    if args.json:
        _out(res, True)
    else:
        print(f"=== Verificação CAD ({res['native_command']}) — {res['pavimento']} ===")
        for m in res.get("mensagens") or []:
            print(f"  - {m}")


def cmd_cad_undo_redo(args):
    from eberick_agent.core.cad_editor import undo_redo
    drv = _connect(quiet=True)
    res = undo_redo(drv, floor_name=args.floor, action=args.action, count=args.count, apply=args.apply)
    _out(res, True if args.json else False)


def cmd_cad_measure(args):
    from eberick_agent.core.cad_draw import measure_distance
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in args.point]
    res = measure_distance(drv, points=pts, floor_name=args.floor, sublevel=args.sublevel)
    if args.json:
        _out(res, True)
    else:
        m = res.get("medicao") or {}
        print(f"=== Medição CAD ({len(pts)} pontos) ===")
        print(f"  dx={m.get('dx')} cm | dy={m.get('dy')} cm | parcial={m.get('parcial')} cm | ângulo={m.get('angulo')}° | total={m.get('total')} cm")


def cmd_cad_draw(args):
    from eberick_agent.core.cad_draw import draw_geometry
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in args.point]
    res = draw_geometry(
        drv,
        floor_name=args.floor,
        kind=args.kind,
        points=pts,
        radius=args.radius,
        width=args.width,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_text(args):
    from eberick_agent.core.cad_draw import draw_text
    drv = _connect(quiet=True)
    res = draw_text(
        drv,
        floor_name=args.floor,
        text=args.text,
        position_xy=_parse_coord(args.at),
        angle=args.angle,
        alignment=args.align,
        layer=args.layer,
        opaque_bg=args.opaque,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_dim(args):
    from eberick_agent.core.cad_draw import draw_dimension
    drv = _connect(quiet=True)
    extra = [_parse_coord(c) for c in (args.extra or [])] or None
    res = draw_dimension(
        drv,
        floor_name=args.floor,
        p1=_parse_coord(args.p1),
        p2=_parse_coord(args.p2),
        position_xy=_parse_coord(args.pos),
        orientation=args.orientation,
        mode=args.mode,
        extra_points=extra,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_line_tool(args):
    from eberick_agent.core.cad_draw import line_tool
    drv = _connect(quiet=True)
    targets = [_parse_coord(c) for c in (args.target or [])] or None
    res = line_tool(
        drv,
        floor_name=args.floor,
        tool=args.tool,
        ref_xy=_parse_coord(args.ref),
        target_points=targets,
        side_xy=_parse_coord(args.side) if args.side else None,
        distance=args.dist,
        p1_xy=_parse_coord(args.p1) if args.p1 else None,
        p2_xy=_parse_coord(args.p2) if args.p2 else None,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_cad_transform(args):
    from eberick_agent.core.cad_draw import transform_elements
    drv = _connect(quiet=True)
    pts = [_parse_coord(c) for c in (args.coord or [])] or None
    res = transform_elements(
        drv,
        floor_name=args.floor,
        action=args.action,
        select_points=pts,
        names=_split_csv_list(args.name),
        base_xy=_parse_coord(args.base),
        dest_xy=_parse_coord(args.to) if args.to else None,
        angle=args.angle,
        delete_original=args.delete_original,
        sublevel=args.sublevel,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_run_cad(args):
    drv = _connect(quiet=True)
    fields = _parse_kv_list(args.set) if args.set else None
    steps = []
    for c in args.coord or []:
        steps.append({"coord": _parse_coord(c)})
    for t in args.text or []:
        steps.append({"text": t})
    if args.enter:
        steps.append({"enter": True})

    # If user didn't pass --set/--coord/--confirm, just execute command and inspect what opened
    if fields is None and not steps and not args.confirm:
        drv.ensure_project_open()
        if not args.keep_open:
            drv.cancel_all()
        before = {h for h, _, _ in drv.list_dialogs()}
        drv.send_command(args.comando, wait_after=0.5)
        new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
        res = {
            "command": args.comando,
            "prompt": drv.get_prompt(),
            "dialog": None,
        }
        if new_dlgs:
            dh, dt, _ = new_dlgs[0]
            sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
            sc.pop("_subdialog_btn_hwnds", None)
            res["dialog"] = {"title": dt, "controls_count": len(sc["controls"]), "controls": sc["controls"]}
            if args.cancel:
                drv.close_dialog(dh)
        elif args.cancel:
            drv.cancel_all()
        _out(res, True if args.json else False)
        return

    res = drv.run_cad_sequence(
        args.comando,
        steps=steps,
        dialog_fields=fields if (fields is not None or args.confirm) else None,
        dialog_tab=args.tab,
        confirm_dialog=(args.confirm or bool(steps)),
        cancel_at_end=args.cancel,
    )
    _out(res, True if args.json else False)


def cmd_workflow(args):
    with open(args.workflow_json, "r", encoding="utf-8") as f:
        wf = json.load(f)
    drv = _connect(quiet=True)
    if wf.get("project") and not drv.is_project_open():
        drv.open_project(wf["project"])
    drv.ensure_project_open()
    if wf.get("pavimento"):
        drv.open_pavimento_croqui(wf["pavimento"])

    results = []
    for idx, act in enumerate(wf.get("actions", []), 1):
        if "pavimento" in act:
            tab = drv.open_pavimento_croqui(act["pavimento"])
            results.append({"action_index": idx, "type": "open_croqui", "active_tab": tab})
        elif "command" in act:
            r = drv.run_cad_sequence(
                act["command"],
                steps=act.get("steps", []),
                dialog_fields=act.get("dialog_fields"),
                dialog_tab=act.get("dialog_tab"),
                cancel_at_end=act.get("cancel_at_end", False),
            )
            r["action_index"] = idx
            results.append(r)
        elif "config" in act:
            cfg = act["config"]
            dh, dt, _ = drv.open_config_dialog(cfg["grupo"], cfg["item"])
            applied = drv.fill_dialog(dh, cfg.get("fields", {}), tab=cfg.get("tab"), confirm=cfg.get("apply", False))
            if not cfg.get("apply", False):
                drv.close_dialog(dh)
            results.append({"action_index": idx, "type": "config", "dialog": dt, "applied": applied})
    _out({"workflow": args.workflow_json, "results": results}, True if args.json else False)


def cmd_dialog_inspect(args):
    drv = _connect(quiet=True)
    dlgs = drv.list_dialogs()
    if not dlgs:
        _out({"open_dialogs": []}, True if args.json else False)
        return
    dh, dt, dc = dlgs[0]
    sc = drv.dump_dialog_schema(dh, crawl_tabs=args.all_tabs)
    sc.pop("_subdialog_btn_hwnds", None)
    _out(sc, True if args.json else False)


def cmd_dialog_fill(args):
    drv = _connect(quiet=True)
    dlgs = drv.list_dialogs()
    if not dlgs:
        raise RuntimeError("Nenhum diálogo aberto no Eberick no momento.")
    dh, dt, _ = dlgs[0]
    fields = _parse_kv_list(args.set)
    applied = drv.fill_dialog(dh, fields, tab=args.tab, confirm=args.confirm)
    if args.cancel and not args.confirm:
        drv.close_dialog(dh)
    _out({"dialog": dt, "applied": applied}, True if args.json else False)


def cmd_dialog_cancel(args):
    drv = _connect(quiet=True)
    drv.cancel_all()
    _out({"status": "cancelled", "prompt": drv.get_prompt(), "open_dialogs": drv.list_dialogs()}, True if args.json else False)


def cmd_config_get(args):
    drv = _connect(quiet=True)
    dh, dt, _ = drv.open_config_dialog(args.grupo, args.item)
    try:
        if args.tab:
            selected_tab = drv.select_dialog_tab(dh, args.tab)
            sc = drv.dump_dialog_schema(dh, crawl_tabs=False)
            sc["selected_tab"] = selected_tab
        else:
            sc = drv.dump_dialog_schema(dh, crawl_tabs=args.all_tabs)
        sc.pop("_subdialog_btn_hwnds", None)
    finally:
        drv.close_dialog(dh)
    _out(sc, True if args.json else False)


def cmd_config_set(args):
    drv = _connect(quiet=True)
    fields = _parse_kv_list(args.set)
    dh, dt, _ = drv.open_config_dialog(args.grupo, args.item)
    applied = drv.fill_dialog(dh, fields, tab=args.tab, confirm=args.apply)
    if not args.apply:
        drv.close_dialog(dh)
    _out({
        "grupo": args.grupo,
        "item": args.item,
        "dialog": dt,
        "applied_mode": "OK (salvo)" if args.apply else "dry-run (fechado com Cancelar; passe --apply para salvar)",
        "fields": applied,
    }, True if args.json else False)


def cmd_config_list(args):
    from eberick_agent.core.config_semantic import list_semantic_configs
    res = list_semantic_configs()
    if args.json:
        _out(res, True)
    else:
        print(f"=== Configurações Mapeadas ({res['total']}) ===")
        for g, items in res["grupos"].items():
            print(f"\n[{g}] ({len(items)}):")
            for it in items:
                al = f" (alias: {it['alias']})" if it.get("alias") else ""
                tabs = f" | abas={it['tabs']}" if it.get("tabs") else ""
                subs = f" | subdiálogos={it['subdialogs_count']}" if it.get("subdialogs_count") else ""
                print(f"  - {it['item']}{al}{tabs}{subs}")


def cmd_config_read(args):
    from eberick_agent.core.config_semantic import read_config_semantic
    drv = _connect(quiet=True)
    res = read_config_semantic(
        drv,
        target=args.target,
        item=args.item,
        tab=args.tab,
        all_tabs=args.all_tabs,
        include_subdialogs=args.include_subdialogs,
        subdialog=args.subdialog,
        path=args.path,
    )
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res["saved_json"] = jp
    _out(res, True)


def cmd_config_write(args):
    from eberick_agent.core.config_semantic import write_config_semantic
    drv = _connect(quiet=True)
    updates = _parse_kv_list(args.set) if args.set else {}
    res = write_config_semantic(
        drv,
        target=args.target,
        updates=updates,
        item=args.item,
        tab=args.tab,
        subdialog=args.subdialog,
        fix_norm_warnings=args.fix_norm_warnings,
        apply=args.apply,
    )
    _out(res, True if args.json else False)


def cmd_config_audit(args):
    from eberick_agent.core.config_semantic import audit_project_configs, render_config_audit_md
    drv = _connect(quiet=True)
    secs = _split_csv_list(args.section) if args.section else None
    res = audit_project_configs(drv, sections=secs, include_subdialogs=(not args.no_subdialogs))
    md = render_config_audit_md(res)
    if args.out_md:
        mp = os.path.abspath(args.out_md)
        os.makedirs(os.path.dirname(mp) or ".", exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            f.write(md)
        res["saved_md"] = mp
    if args.out_json:
        jp = os.path.abspath(args.out_json)
        os.makedirs(os.path.dirname(jp) or ".", exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        res["saved_json"] = jp
    if args.json:
        _out(res, True)
    else:
        print(md)


# ------------------------------------------------------------------
# Offline Schema Lookup Commands (zero Eberick interaction!)
# ------------------------------------------------------------------

def _load_schema(filename):
    path = os.path.join(SCHEMAS_DIR, filename)
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def cmd_schema_search(args):
    q = args.query.strip().lower()
    dialogs = _load_schema("dialogs_schema.json").get("comandos", [])
    configs = _load_schema("configs_schema.json").get("configuracoes", [])
    native = _load_schema("comandos_nativos_eberick.json").get("comandos", [])

    matches_cmds = []
    for c in dialogs:
        hay = f"{c.get('categoria','')} {c.get('comando','')} {c.get('descricao','')} {c.get('prompt_rodape','')} {(c.get('dialogo') or {}).get('title','')}".lower()
        if q in hay:
            matches_cmds.append({
                "comando": c["comando"],
                "categoria": c["categoria"],
                "descricao": c["descricao"],
                "tipo": c["tipo_resposta"],
                "dialogo": (c.get("dialogo") or {}).get("title"),
                "prompt": c.get("prompt_rodape"),
            })

    matches_cfgs = []
    for cfg in configs:
        dlg = cfg.get("dialogo") or {}
        tab_names = [t.get("name", "") for t in dlg.get("tabs", [])]
        sub_names = [s.get("dialogo", {}).get("title", "") for s in dlg.get("subdialogos", [])]
        for t in dlg.get("tabs", []):
            sub_names.extend([s.get("dialogo", {}).get("title", "") for s in t.get("subdialogos", [])])
        hay = f"{cfg.get('grupo','')} {cfg.get('item','')} {dlg.get('title','')} {' '.join(tab_names)} {' '.join(sub_names)}".lower()
        if q in hay:
            matches_cfgs.append({
                "grupo": cfg["grupo"],
                "item": cfg["item"],
                "dialogo": dlg.get("title"),
                "abas": tab_names,
                "subdialogos_count": len(sub_names),
            })

    matches_native = [
        {"categoria": n["categoria"], "comando": n["comando"], "linha_de_comando": n["linha_de_comando"], "abreviatura": n.get("abreviatura", "")}
        for n in native
        if q in f"{n.get('categoria','')} {n.get('comando','')} {n.get('linha_de_comando','')}".lower()
    ]

    res = {
        "query": args.query,
        "comandos_mapeados": matches_cmds[:25],
        "configuracoes_mapeadas": matches_cfgs[:25],
        "comandos_nativos_total": len(matches_native),
    }
    if args.json:
        _out(res, True)
    else:
        print(f"=== Busca offline por '{args.query}' ===")
        print(f"\nComandos CAD ({len(matches_cmds)}):")
        for m in matches_cmds[:20]:
            extra = f"Diálogo '{m['dialogo']}'" if m["dialogo"] else f"Prompt '{m['prompt']}'"
            print(f"  - {m['comando']:18s} [{m['categoria']}] {m['descricao']} -> {extra}")
        print(f"\nConfigurações ({len(matches_cfgs)}):")
        for m in matches_cfgs[:20]:
            tinfo = f" abas={m['abas']}" if m["abas"] else ""
            print(f"  - [{m['grupo']}] {m['item']:30s} -> '{m['dialogo']}'{tinfo}")


def _summarize_controls(controls):
    out = []
    for c in controls:
        clsl = (c.get("class") or "").lower()
        if clsl == "edit":
            out.append({"id": c["id"], "type": "Edit", "label": c.get("label", ""), "default": c.get("value", "")})
        elif clsl == "combobox":
            out.append({"id": c["id"], "type": "ComboBox", "label": c.get("label", ""), "items": c.get("items", [])})
        elif clsl == "button" and c.get("subtype") in ("CheckBox", "AutoCheckBox", "RadioButton", "AutoRadioButton"):
            out.append({"id": c["id"], "type": c["subtype"], "text": c.get("text", ""), "checked": c.get("checked")})
    return out


def cmd_schema_show(args):
    q = args.target.strip().lower()
    dialogs = _load_schema("dialogs_schema.json").get("comandos", [])
    configs = _load_schema("configs_schema.json").get("configuracoes", [])

    # Exact match on CAD command first
    for c in dialogs:
        if c["comando"].lower() == q or q == c["descricao"].lower():
            dlg = c.get("dialogo")
            res = {
                "source": "dialogs_schema.json",
                "comando": c["comando"],
                "categoria": c["categoria"],
                "descricao": c["descricao"],
                "tipo_resposta": c["tipo_resposta"],
                "prompt_rodape": c.get("prompt_rodape"),
            }
            if dlg:
                res["dialogo"] = dlg.get("title")
                res["fields"] = _summarize_controls(dlg.get("controls", []))
                if dlg.get("tabs"):
                    res["tabs"] = [{"name": t["name"], "fields": _summarize_controls(t.get("controls", []))} for t in dlg["tabs"]]
                if c.get("subdialogos"):
                    res["subdialogos"] = [
                        {"trigger": s["trigger_button"], "title": s["dialogo"].get("title"), "fields": _summarize_controls(s["dialogo"].get("controls", []))}
                        for s in c["subdialogos"]
                    ]
            _out(res, True if args.json else False)
            return

    # Match on Config item
    for cfg in configs:
        item_clean = cfg["item"].lower().rstrip(".")
        if q == item_clean or q in item_clean:
            dlg = cfg.get("dialogo") or {}
            res = {
                "source": "configs_schema.json",
                "grupo": cfg["grupo"],
                "item": cfg["item"],
                "dialogo": dlg.get("title"),
                "fields": _summarize_controls(dlg.get("controls", [])),
                "tabs": [],
                "subdialogos": [],
            }
            for t in dlg.get("tabs", []):
                if args.tab and args.tab.lower() not in t["name"].lower():
                    continue
                res["tabs"].append({
                    "name": t["name"],
                    "fields": _summarize_controls(t.get("controls", [])),
                    "subdialogos": [s["dialogo"].get("title") for s in t.get("subdialogos", [])],
                })
            for s in dlg.get("subdialogos", []):
                res["subdialogos"].append({
                    "trigger": s["trigger_button"],
                    "context": s.get("context_label", ""),
                    "title": s["dialogo"].get("title"),
                    "fields_count": len(_summarize_controls(s["dialogo"].get("controls", []))),
                })
            _out(res, True if args.json else False)
            return

    raise SystemExit(f"Alvo '{args.target}' não encontrado nos schemas. Use: eberick-cli schema search <termo>")


def build_parser():
    p = argparse.ArgumentParser(prog="eberick-cli", description="CLI oficial da ponte para AltoQi Eberick 2026")
    p.add_argument("--json", action="store_true", help="Saída estruturada em JSON (ideal para IA/scripts)")
    sub = p.add_subparsers(dest="subcmd", required=True)

    # status / tree / tabs
    sub.add_parser("status", help="Exibe estado atual do Eberick (projeto, prompt, abas, diálogos)").set_defaults(func=cmd_status)
    sub.add_parser("tree", help="Lista a árvore 'Edificação' do projeto aberto").set_defaults(func=cmd_tree)
    sub.add_parser("tabs", help="Lista abas de croqui/desenho abertas").set_defaults(func=cmd_tabs)

    # croqui
    p_crq = sub.add_parser("croqui", help="Navegação de croquis de pavimentos")
    sp_crq = p_crq.add_subparsers(dest="croqui_cmd", required=True)
    p_co = sp_crq.add_parser("open", help="Abre ou ativa o croqui de um pavimento (ex: 'Laje 1')")
    p_co.add_argument("pavimento", help="Nome do pavimento na árvore Edificação")
    p_co.set_defaults(func=cmd_croqui_open)

    # project
    p_prj = sub.add_parser("project", help="Operações com projeto .prj (abrir / criar nova edificação)")
    sp_prj = p_prj.add_subparsers(dest="prj_cmd", required=True)
    p_po = sp_prj.add_parser("open", help="Abre um arquivo .prj quando nenhum projeto está aberto")
    p_po.add_argument("prj_path", help="Caminho para o arquivo .prj")
    p_po.set_defaults(func=cmd_project_open)

    p_pn = sp_prj.add_parser("new", help="Cria uma nova edificação (assistente 3 passos; apenas --name é obrigatório)")
    p_pn.add_argument("name", help="Nome do novo projeto (único campo obrigatório)")
    p_pn.add_argument("--dir", help="Diretório onde salvar a edificação (padrão: pasta atual do Eberick)")
    p_pn.add_argument("--modelo", help="Critérios de projeto ('último' ou 'inicial')")
    p_pn.add_argument("--empreendimento", help="Nome do empreendimento (padrão: mesmo nome do projeto)")
    p_pn.add_argument("--tipo", default="Residencial", help="Tipo (padrão: Residencial)")
    p_pn.add_argument("--categoria", default="Multifamiliar/Condomínios", help="Categoria (padrão: Multifamiliar/Condomínios)")
    p_pn.add_argument("--iniciativa", default="Privada", help="Iniciativa (padrão: Privada)")
    p_pn.add_argument("--endereco", default="", help="Endereço (opcional; padrão: vazio)")
    p_pn.add_argument("--pais", default="Brasil", help="País (padrão: Brasil)")
    p_pn.add_argument("--estado", default="Acre (AC)", help="Estado no formato 'Estado (XX)' (padrão: Acre (AC))")
    p_pn.add_argument("--municipio", default="Acrelândia", help="Município (padrão: Acrelândia)")
    p_pn.add_argument(
        "--floor",
        action="append",
        help="Define pavimentos de baixo para cima: 'Nome:Altura[:Repetições]' ou 'Nome:@Nível[:Repetições]' (repetível; padrão: pavimento inicial do Eberick)",
    )
    p_pn.add_argument("--nivel-solo", type=float, default=None, help="Nível do solo em cm (opcional)")
    p_pn.add_argument("--save-current", action="store_true", help="Responder 'Sim' se o Eberick perguntar para salvar o projeto atual")
    p_pn.add_argument("--apply", action="store_true", help="Clicar em OK no Passo 3 e criar o projeto (sem --apply faz dry-run)")
    p_pn.set_defaults(func=cmd_project_new)

    # floors (Edificação management!)
    p_fl = sub.add_parser("floors", help="Gerencia pavimentos, níveis, níveis intermediários, cópia e importar/exportar CRQ")
    sp_fl = p_fl.add_subparsers(dest="floors_cmd", required=True)

    sp_fl.add_parser("list", help="Lista todos os pavimentos, alturas, níveis e nível do solo").set_defaults(func=cmd_floors_list)
    sp_fl.add_parser("building", help="Lê metadados de 'Propriedades da edificação'").set_defaults(func=cmd_floors_building)
    sp_fl.add_parser("location", help="Inspeciona o diálogo 'Localização' (deslocamento 3D global)").set_defaults(func=cmd_floors_location)

    p_fa = sp_fl.add_parser("add", help="Insere novo pavimento acima ou abaixo de um pavimento existente (dry-run sem --apply)")
    p_fa.add_argument("ref_floor", help="Pavimento de referência (ex: 'Laje 2', 'Baldrame')")
    grp_pos = p_fa.add_mutually_exclusive_group()
    grp_pos.add_argument("--above", action="store_true", help="Inserir acima do pavimento de referência (padrão)")
    grp_pos.add_argument("--below", action="store_true", help="Inserir abaixo do pavimento de referência")
    p_fa.add_argument("--name", required=True, help="Nome do novo pavimento (ex: 'Laje 3', 'Subsolo')")
    p_fa.add_argument("--height", type=float, default=300, help="Altura (pé-direito) em cm (padrão: 300)")
    p_fa.add_argument("--repetitions", type=int, default=1, help="Repetições (padrão: 1)")
    p_fa.add_argument("--apply", action="store_true", help="Confirmar com OK (sem --apply faz dry-run)")
    p_fa.set_defaults(func=cmd_floors_add)

    p_fe = sp_fl.add_parser("edit", help="Altera nome ou altura de um pavimento existente (dry-run sem --apply)")
    p_fe.add_argument("floor", help="Nome do pavimento a editar")
    p_fe.add_argument("--name", help="Novo nome")
    p_fe.add_argument("--height", type=float, help="Nova altura em cm")
    p_fe.add_argument("--apply", action="store_true", help="Confirmar com OK")
    p_fe.set_defaults(func=cmd_floors_edit)

    p_fi = sp_fl.add_parser("intermediate", help="Insere nível intermediário em um pavimento (Altura = distância abaixo do pavimento superior; ex: 150 cm em pé-direito de 200 cm fica 50 cm acima do pavimento inferior)")
    p_fi.add_argument("floor", help="Pavimento superior onde lançar o nível intermediário (ex: 'Laje 3')")
    p_fi.add_argument("--height", type=float, required=True, help="Distância em cm abaixo do pavimento superior (ex: 150 -> fica a H_pav - 150 acima do pavimento inferior)")
    p_fi.add_argument("--copy", default="pilares", choices=["pilares", "pilares_vigas"], help="O que copiar para o nível intermediário")
    p_fi.add_argument("--no-drawing", action="store_true", help="Não copiar elementos gráficos (desenho)")
    p_fi.add_argument("--copy-starting-pillars", action="store_true", help="Responder 'Sim' se houver pilares nascendo no pavimento (padrão: 'Não')")
    p_fi.add_argument("--apply", action="store_true", help="Confirmar com OK")
    p_fi.set_defaults(func=cmd_floors_intermediate)

    p_fc = sp_fl.add_parser("copy", help="Copia croqui (ou níveis intermediários) para outros pavimentos (dry-run sem --apply)")
    p_fc.add_argument("source_floor", help="Pavimento de origem")
    p_fc.add_argument("--to", action="append", required=True, help="Pavimento de destino (repetível)")
    p_fc.add_argument("--mode", default="toda", choices=["toda", "pilares", "pilares_vigas"], help="Escopo da cópia")
    p_fc.add_argument("--drawing", action="store_true", help="Copiar elementos gráficos (desenho)")
    p_fc.add_argument("--keep-pillars", action="store_true", help="Manter dados dos pilares")
    p_fc.add_argument("--intermediate", action="store_true", help="Copiar níveis intermediários em vez do croqui principal")
    p_fc.add_argument("--apply", action="store_true", help="Confirmar com OK")
    p_fc.set_defaults(func=cmd_floors_copy)

    p_fimp = sp_fl.add_parser("import-crq", help="Importa um arquivo .crq para o pavimento especificado")
    p_fimp.add_argument("floor", help="Pavimento de destino (ex: 'Laje 1')")
    p_fimp.add_argument("crq_path", help="Caminho para o arquivo .crq")
    p_fimp.add_argument("--dry-run", action="store_true", help="Abre e preenche o diálogo sem confirmar")
    p_fimp.set_defaults(func=cmd_floors_import_crq)

    p_fexp = sp_fl.add_parser("export-crq", help="Exporta o croqui do pavimento especificado para .crq")
    p_fexp.add_argument("floor", help="Pavimento de origem (ex: 'Laje 1')")
    p_fexp.add_argument("crq_path", help="Caminho de saída do arquivo .crq")
    p_fexp.add_argument("--dry-run", action="store_true", help="Abre e preenche o diálogo sem confirmar")
    p_fexp.set_defaults(func=cmd_floors_export_crq)

    # stair (high-level staircase launcher!)
    p_st = sub.add_parser("stair", help="Lançamento completo de escadas por coordenadas")
    sp_st = p_st.add_subparsers(dest="stair_cmd", required=True)
    p_sl = sp_st.add_parser("launch", help="Lança um lance de escada completo (cria escada via '+' se necessário, seleciona 3 linhas + base + Ajustar degraus)")
    p_sl.add_argument("--floor-top", required=True, help="Pavimento superior (ex: 'Cobertura', 'Térreo')")
    p_sl.add_argument("--floor-base", help="Pavimento inferior (ex: 'Térreo', 'Baldrame')")
    p_sl.add_argument("--stair", required=True, help="Nome da escada (ex: 'E1', 'E2')")
    p_sl.add_argument("--create", action="store_true", help="Forçar criação de nova escada pelo botão '+' (também cria automaticamente se não existir na lista)")
    p_sl.add_argument("--apoio", required=True, help="Coordenada X,Y da 1ª linha (viga de apoio superior)")
    p_sl.add_argument("--lat1", help="Coordenada X,Y da 2ª linha (lateral 1 — opcional se usar --guide-lat1)")
    p_sl.add_argument("--lat2", help="Coordenada X,Y da 3ª linha (lateral 2 — opcional se usar --guide-lat2)")
    p_sl.add_argument("--guide-lat1", help="Desenha linha guia temporária para a lateral 1 ('X1,Y1:X2,Y2') e apaga ao final")
    p_sl.add_argument("--guide-lat2", help="Desenha linha guia temporária para a lateral 2 ('X1,Y1:X2,Y2') e apaga ao final")
    p_sl.add_argument("--keep-guides", action="store_true", help="Manter as linhas guia após lançar a escada (padrão: apagar)")
    p_sl.add_argument("--base", required=True, help="Coordenada X,Y da barra/viga de base no pavimento inferior")
    p_sl.add_argument("--flight-name", help="Nome do lance (ex: 'LE1')")
    p_sl.add_argument("--grupo", help="Grupo NBR 6120 (opcional)")
    p_sl.add_argument("--tipo", help="Tipo de seção ('Rampa', 'Plissada', 'Fundo plano')")
    p_sl.add_argument("--espessura", type=float, help="Espessura em cm")
    p_sl.add_argument("--piso", type=float, help="Largura do piso do degrau em cm (ignorado se --tipo Rampa)")
    p_sl.add_argument("--espelho", type=float, help="Altura do espelho do degrau em cm (ignorado se --tipo Rampa)")
    p_sl.add_argument("--primeira-face", type=float, help="Primeira face em cm (ignorado se --tipo Rampa)")
    p_sl.add_argument("--revestimento", type=float, help="Carga permanente/revestimento em kgf/m²")
    p_sl.add_argument("--acidental", type=float, help="Carga acidental em kgf/m²")
    p_sl.add_argument("--clear-extra", action="store_true", help="Garantir remoção de carga extra (botão Remover)")
    p_sl.add_argument("--clear-temp", action="store_true", help="Garantir remoção de temperatura/retração (botão Remover)")
    p_sl.add_argument("--lateral-width", type=float, default=0, help="Largura das barras laterais em cm (padrão: 0)")
    p_sl.add_argument("--no-adjust", action="store_true", help="Não clicar no botão 'Ajustar' em Ajustar degraus")
    p_sl.set_defaults(func=cmd_stair_launch)

    p_sp = sp_st.add_parser("landing", help="Lança um patamar de escada ('patamar') em um ponto interior")
    p_sp.add_argument("--floor", required=True, help="Pavimento ou nível intermediário (ex: 'Reservatório (altura 100)')")
    p_sp.add_argument("--stair", required=True, help="Nome da escada (ex: 'E4')")
    p_sp.add_argument("--point", required=True, help="Coordenada X,Y de um ponto no interior do patamar")
    p_sp.add_argument("--name", help="Nome do patamar (ex: 'LE2')")
    p_sp.add_argument("--grupo", help="Grupo NBR 6120 (opcional)")
    p_sp.add_argument("--espessura", type=float, help="Espessura em cm")
    p_sp.add_argument("--elevacao", type=float, help="Elevação em cm")
    p_sp.add_argument("--revestimento", type=float, help="Revestimento/permanente em kgf/m²")
    p_sp.add_argument("--acidental", type=float, help="Carga acidental em kgf/m²")
    p_sp.add_argument("--clear-extra", action="store_true", help="Garantir remoção de carga extra")
    p_sp.add_argument("--clear-temp", action="store_true", help="Garantir remoção de temperatura/retração")
    p_sp.add_argument("--create", action="store_true", help="Criar escada via '+' se não existir")
    p_sp.set_defaults(func=cmd_stair_landing)

    # ramp (rampa estrutural independente — laje inclinada R1, R2...)
    p_rmp = sub.add_parser("ramp", help="Lançamento de rampas estruturais (lajes inclinadas R1, R2...)")
    sp_rmp = p_rmp.add_subparsers(dest="ramp_cmd", required=True)
    p_rl = sp_rmp.add_parser("launch", help="Lança uma rampa estrutural ('rampa') do pavimento superior até o inferior (dry-run sem --apply)")
    p_rl.add_argument("--floor-top", required=True, help="Pavimento superior (ex: 'Laje 1', 'Acima')")
    p_rl.add_argument("--floor-base", help="Pavimento inferior (ex: 'Baldrame', 'Intermediário (altura 150)')")
    p_rl.add_argument("--sublevel-top", help="Subnível opcional no pavimento superior (ex: 'Croqui (altura 150)')")
    p_rl.add_argument("--apoio", required=True, help="Coordenada X,Y da 1ª linha (apoio superior)")
    p_rl.add_argument("--lat1", help="Coordenada X,Y da 2ª linha (lateral 1 — opcional se usar --guide-lat1)")
    p_rl.add_argument("--lat2", help="Coordenada X,Y da 3ª linha (lateral 2 — opcional se usar --guide-lat2)")
    p_rl.add_argument("--guide-lat1", help="Linha guia temporária para a lateral 1 ('X1,Y1:X2,Y2'), apagada ao final")
    p_rl.add_argument("--guide-lat2", help="Linha guia temporária para a lateral 2 ('X1,Y1:X2,Y2'), apagada ao final")
    p_rl.add_argument("--keep-guides", action="store_true", help="Manter as linhas guia após lançar a rampa")
    p_rl.add_argument("--base", required=True, help="Coordenada X,Y da barra/viga de base no pavimento inferior")
    p_rl.add_argument("--name", help="Nome da rampa (ex: 'R1')")
    p_rl.add_argument("--tipo", default="Maciça", help="Tipo de laje da rampa (padrão: 'Maciça'; suporta todos os 13 tipos: Nervurada, Pré-moldada, Treliçada 1D/2D, Painel..., Vigota protendida, Alveolar)")
    p_rl.add_argument("--ambiente", help="Ambiente ('Externo', 'Contato com solo')")
    p_rl.add_argument("--grupo", help="Grupo de carga NBR 6120 (opcional; 'Nenhum' se informar acidental/revestimento)")
    p_rl.add_argument("--acidental", type=float, help="Carga acidental em kgf/m²")
    p_rl.add_argument("--revestimento", type=float, help="Carga permanente/revestimento em kgf/m²")
    p_rl.add_argument("--espessura", type=float, help="Espessura total em cm (ex: 12)")
    p_rl.add_argument("--ec", type=float, help="Espessura da capa ec em cm (lajes nervuradas/treliçadas)")
    p_rl.add_argument("--ee", type=float, help="Altura do enchimento ee em cm")
    p_rl.add_argument("--enx", type=float, help="Largura das nervuras enx em cm")
    p_rl.add_argument("--eny", type=float, help="Largura das nervuras eny em cm")
    p_rl.add_argument("--enchimento-tipo", help="Tipo de enchimento (ex: 'Bloco cerâmico', 'EPS')")
    p_rl.add_argument("--enchimento-dim", help="Dimensão do enchimento")
    p_rl.add_argument("--vigota-tipo", help="Tipo de vigota protendida")
    p_rl.add_argument("--vigota-arranjo", help="Arranjo da vigota protendida ('Simples', 'Dupla')")
    p_rl.add_argument("--vigota-altura", help="Altura da vigota protendida")
    p_rl.add_argument("--clear-extra", action="store_true", help="Garantir remoção de carga extra")
    p_rl.add_argument("--clear-temp", action="store_true", help="Garantir remoção de temperatura/retração")
    p_rl.add_argument("--lateral-width", type=float, default=0.0, help="Largura das barras laterais em cm (padrão: 0)")
    p_rl.add_argument("--apply", action="store_true", help="Executar lançamento ao vivo (sem --apply faz dry-run)")
    p_rl.set_defaults(func=cmd_ramp_launch)

    # inclined (vigas inclinadas e barras inclinadas!)
    p_inc = sub.add_parser("inclined", help="Elementos inclinados entre pavimentos: vigas inclinadas (concreto/genérica/metálica) e barras inclinadas")
    sp_inc = p_inc.add_subparsers(dest="inclined_cmd", required=True)

    p_ib = sp_inc.add_parser("beam", help="Lança uma viga inclinada ('vigaincl'|'vigagincl'|'vigamincl') conectando nós/pilares de dois pavimentos (dry-run sem --apply)")
    p_ib.add_argument("--floor-top", required=True, help="Pavimento superior de origem (ex: 'Laje 1', 'Acima')")
    p_ib.add_argument("--floor-base", required=True, help="Pavimento inferior de destino (ex: 'Baldrame', 'Intermediário (altura 150)')")
    p_ib.add_argument("--sublevel-top", help="Subnível opcional no pavimento superior")
    p_ib.add_argument("--sublevel-base", help="Subnível opcional no pavimento inferior")
    p_ib.add_argument("--from-node", help="Nome do pilar/elemento do nó superior (ex: 'P1') — resolvido automaticamente no croqui")
    p_ib.add_argument("--from-xy", help="Coordenada X,Y direta do nó superior (alternativa a --from-node)")
    p_ib.add_argument("--to-node", help="Nome do pilar/elemento do nó inferior (ex: 'P4') — resolvido automaticamente no croqui")
    p_ib.add_argument("--to-xy", help="Coordenada X,Y direta do nó inferior (alternativa a --to-node)")
    p_ib.add_argument("--kind", default="concreto", choices=["concreto", "generica", "metalica"], help="Tipo: concreto (vigaincl), generica (vigagincl) ou metalica (vigamincl)")
    p_ib.add_argument("--name", help="Nome da viga inclinada (ex: 'V10')")
    p_ib.add_argument("--ambiente", help="Ambiente ('Externo', 'Interno', 'Contato com solo') — apenas concreto")
    p_ib.add_argument("--secao-tipo", help="Tipo de seção de concreto ('retangular', 'seção T', 'seção I', 'seção L', 'seção L inv.', 'seção T inv.')")
    p_ib.add_argument("--bw", type=float, help="Largura bw em cm (concreto)")
    p_ib.add_argument("--h", type=float, help="Altura h em cm (concreto)")
    p_ib.add_argument("--bf", type=float, help="Largura da mesa bf em cm (seções T/I/L)")
    p_ib.add_argument("--hf", type=float, help="Altura da mesa hf em cm (seções T/I/L)")
    p_ib.add_argument("--material", help="Material (genérica/metálica, ex: 'Aço estrutural', 'Madeira', 'Concreto')")
    p_ib.add_argument("--classe", help="Classe do material (genérica/metálica, ex: 'ASTM - A36')")
    p_ib.add_argument("--familia", help="Família de perfil (ex: 'Família I', 'Família U')")
    p_ib.add_argument("--grupo-perfil", help="Grupo de perfil (ex: 'W - Laminado a quente')")
    p_ib.add_argument("--secao-perfil", help="Seção do perfil (ex: 'CE200x22')")
    p_ib.add_argument("--rotacao", type=float, help="Rotação da seção em graus (genérica/metálica)")
    p_ib.add_argument("--elev-ini", type=float, help="Elevação na extremidade superior em cm")
    p_ib.add_argument("--elev-fim", type=float, help="Elevação na extremidade inferior em cm")
    p_ib.add_argument("--carga-extra", type=float, help="Carga linear extra em kgf/m")
    p_ib.add_argument("--clear-extra", action="store_true", help="Remover carga extra")
    p_ib.add_argument("--clear-temp", action="store_true", help="Remover temperatura/retração")
    p_ib.add_argument("--side", help="Coordenada X,Y do lado da seção para fixar face (omita para centralizar com Enter)")
    p_ib.add_argument("--apply", action="store_true", help="Executar lançamento ao vivo (sem --apply faz dry-run)")
    p_ib.set_defaults(func=cmd_inclined_beam)

    p_ibar = sp_inc.add_parser("bar", help="Lança uma barra inclinada ('barraincl') entre nós/pilares de dois pavimentos (dry-run sem --apply)")
    p_ibar.add_argument("--floor-top", required=True, help="Pavimento superior de origem")
    p_ibar.add_argument("--floor-base", required=True, help="Pavimento inferior de destino")
    p_ibar.add_argument("--sublevel-top", help="Subnível opcional no pavimento superior")
    p_ibar.add_argument("--sublevel-base", help="Subnível opcional no pavimento inferior")
    p_ibar.add_argument("--from-node", help="Nome do pilar/elemento do nó superior (ex: 'P1')")
    p_ibar.add_argument("--from-xy", help="Coordenada X,Y direta do nó superior")
    p_ibar.add_argument("--to-node", help="Nome do pilar/elemento do nó inferior (ex: 'P4')")
    p_ibar.add_argument("--to-xy", help="Coordenada X,Y direta do nó inferior")
    p_ibar.add_argument("--width", type=float, default=0.0, help="Largura da barra em cm (0 = bordo livre sem deslocamento; padrão: 0)")
    p_ibar.add_argument("--side", help="Coordenada X,Y do lado do eixo (usado apenas se --width > 0; omita para centralizar)")
    p_ibar.add_argument("--apply", action="store_true", help="Executar lançamento ao vivo (sem --apply faz dry-run)")
    p_ibar.set_defaults(func=cmd_inclined_bar)

    p_ipv = sp_inc.add_parser("pillar-verticality", help="Lê ou altera a Verticalidade ('Automático'|'Vertical'|'Inclinado') de pilares existentes (dry-run sem --apply)")
    p_ipv.add_argument("--floor", required=True, help="Pavimento do croqui (ex: 'Laje 1', 'Acima')")
    p_ipv.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_ipv.add_argument("--name", action="append", required=True, help="Nome(s) do(s) pilar(es) (aceita vírgula ou repetição, ex: P1,P4)")
    p_ipv.add_argument("--verticality", help="Nova verticalidade: 'Automático', 'Vertical' (redução de seção sem inclinar) ou 'Inclinado' (omita para apenas ler)")
    p_ipv.add_argument("--apply", action="store_true", help="Aplicar alteração ao vivo no diálogo 'Pilar'")
    p_ipv.set_defaults(func=cmd_pillar_verticality)

    p_ial = sp_inc.add_parser("align-pillar", help="Alinha a prumada de um pilar inclinado nos pavimentos intermediários (`alincl`; dry-run sem --apply)")
    p_ial.add_argument("--floor", required=True, help="Pavimento superior do pilar inclinado")
    p_ial.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_ial.add_argument("--name", required=True, help="Nome do pilar (deve estar com Verticalidade='Inclinado')")
    p_ial.add_argument("--target-floor", help="Pavimento inferior de destino (base do alinhamento)")
    p_ial.add_argument("--apply", action="store_true", help="Executar ao vivo no Eberick")
    p_ial.set_defaults(func=cmd_align_inclined_pillar)

    # crq (exact geometry helper from exported CRQ files!)
    p_cq = sub.add_parser("crq", help="Utilitários geométricos sobre arquivos .crq (offline)")
    sp_cq = p_cq.add_subparsers(dest="crq_cmd", required=True)
    p_cb = sp_cq.add_parser("beams", help="Extrai os eixos geométricos reais e pontos médios das vigas (incluindo excentricidades 644..647)")
    p_cb.add_argument("crq_path", help="Caminho para o arquivo .crq")
    p_cb.set_defaults(func=cmd_crq_beams)

    p_ccs_off = sp_cq.add_parser("check-supports", help="Audita apoios de vigas em pilares/fundações ('nós grandes'): detecta eixos ligeiramente fora da face e mini-trechos de alto cisalhamento")
    p_ccs_off.add_argument("crq_path", help="Caminho para o arquivo .crq")
    p_ccs_off.add_argument("--short-span", type=float, default=35.0, help="Limite de trecho curto (cm, padrão: 35)")
    p_ccs_off.add_argument("--near-miss", type=float, default=30.0, help="Distância máxima até a face do pilar para alertar quase-apoio (cm, padrão: 30)")
    p_ccs_off.set_defaults(func=cmd_crq_check_supports)

    # ifc (BIM / Modelos 3D + Extração Python via IfcOpenShell/ezdxf!)
    p_ifc = sub.add_parser("ifc", help="Modelos 3D/IFC: vinculação no Eberick + extração Python de pavimentos, paredes, lajes e plantas DXF/PNG")
    sp_ifc = p_ifc.add_subparsers(dest="ifc_cmd", required=True)
    sp_ifc.add_parser("list", help="[Eberick] Lista os modelos 3D/IFC vinculados em 'Modelos 3D'").set_defaults(func=cmd_ifc_list)
    p_il = sp_ifc.add_parser("link", help="[Eberick] Vincula um arquivo .ifc ao projeto ('Vincular modelo 3D')")
    p_il.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_il.add_argument("--dry-run", action="store_true", help="Abre e preenche o diálogo sem confirmar")
    p_il.set_defaults(func=cmd_ifc_link)
    sp_ifc.add_parser("options", help="[Eberick] Lê os perfis e propriedades de 'Opções modelos 3D'").set_defaults(func=cmd_ifc_options)
    p_ie = sp_ifc.add_parser("export", help="[Eberick] Exporta o modelo estrutural 3D em IFC/OQ3D (dry-run sem --apply)")
    p_ie.add_argument("--name", help="Identificação do arquivo exportado")
    p_ie.add_argument("--dir", help="Pasta de destino")
    p_ie.add_argument("--format", default="IFC", choices=["IFC", "OQ3D"], help="Formato (padrão: IFC)")
    p_ie.add_argument("--profile", help="Perfil de exportação (ex: 'IFC4', 'Autodesk Revit', 'AltoQi Visus')")
    p_ie.add_argument("--apply", action="store_true", help="Clicar em 'Gerar' para exportar")
    p_ie.set_defaults(func=cmd_ifc_export)

    p_icp = sp_ifc.add_parser("cut-plane", help="[Eberick] Gera plantas de referência 2D nativas via 'Plano de corte...' do modelo IFC vinculado")
    p_icp.add_argument("--model", help="Nome (ou trecho) do modelo em 'Modelos 3D' (padrão: primeiro modelo vinculado)")
    p_icp.add_argument("--inspect", action="store_true", help="Somente leitura: lista grupos de elementos IFC ('Elementos 3D') e tabela de cortes atual")
    p_icp.add_argument("--scope", choices=["all", "groups"], help="Abrangência: 'all' (Todos os objetos) ou 'groups' (Apenas grupos definidos)")
    p_icp.add_argument("--group", action="append", help="Grupo IFC a incluir (repetível; ativa 'Personalizar...'. Ex: --group Parede --group Laje --group Porta --group Janela)")
    p_icp.add_argument("--exclude-group", action="append", help="Grupo IFC a excluir (repetível. Ex: --exclude-group 'Elemento de mobília' --exclude-group Terreno)")
    p_icp.add_argument("--floor", action="append", help="Pavimento a marcar em 'Seleção' (repetível; os demais são desmarcados)")
    p_icp.add_argument("--cut", action="append", help="Sobrescrever alturas de corte 'Pavimento:Sup[:Inf]' em cm (ex: 'Baldrame:150:-30' ou '*:150:-25')")
    p_icp.add_argument("--apply", action="store_true", help="Confirmar com OK e gerar as plantas de referência 2D (sem --apply faz dry-run)")
    p_icp.set_defaults(func=cmd_ifc_cut_plane)

    p_ial = sp_ifc.add_parser("align", help="[Eberick] Alinha um modelo IFC vinculado à estrutura via 'Localização' (X, Y, Z e Rotação — direto ou por 1/2 pontos de referência)")
    p_ial.add_argument("--model", help="Nome (ou trecho) do modelo externo IFC (padrão: primeiro modelo vinculado)")
    p_ial.add_argument("--inspect", action="store_true", help="Somente leitura: exibe posicionamento e deslocamentos (X, Y, Z, Rotação) atuais de todos os modelos")
    p_ial.add_argument("--dx", type=float, help="Deslocamento direto em X (cm)")
    p_ial.add_argument("--dy", type=float, help="Deslocamento direto em Y (cm)")
    p_ial.add_argument("--dz", type=float, help="Deslocamento direto em Z (cm)")
    p_ial.add_argument("--angle", type=float, help="Rotação em graus (°)")
    p_ial.add_argument("--from-ifc", help="Ponto de referência 1 no IFC 'X,Y' ou 'X,Y,Z' em cm (usado com --to-struct)")
    p_ial.add_argument("--to-struct", help="Ponto correspondente 1 na estrutura 'X,Y' ou 'X,Y,Z' em cm")
    p_ial.add_argument("--from-ifc2", help="Ponto de referência 2 no IFC 'X,Y' (calcula rotação + deslocamento automaticamente)")
    p_ial.add_argument("--to-struct2", help="Ponto correspondente 2 na estrutura 'X,Y'")
    p_ial.add_argument("--positioning", choices=["local", "global"], help="Posicionamento do projeto ('local' = Posição local e norte de projeto; 'global' = Posição global e norte verdadeiro)")
    p_ial.add_argument("--reset", action="store_true", help="Zerar X=0, Y=0, Z=0 e Rotação=0°")
    p_ial.add_argument("--apply", action="store_true", help="Confirmar com OK em 'Propriedades dos pavimentos' (sem --apply faz dry-run e cancela)")
    p_ial.set_defaults(func=cmd_ifc_align)

    p_ii = sp_ifc.add_parser("inspect", help="[Offline] Resumo completo de um arquivo .ifc (schema, unidades, pavimentos, contagem de elementos)")
    p_ii.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_ii.set_defaults(func=cmd_ifc_inspect)

    p_is = sp_ifc.add_parser("storeys", help="[Offline] Extrai níveis de pavimentos (m e cm) e pés-direitos de um arquivo .ifc")
    p_is.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_is.set_defaults(func=cmd_ifc_storeys)

    p_iel = sp_ifc.add_parser("elements", help="[Offline] Extrai dimensões, coordenadas (cm), espessuras, aberturas e cargas de paredes/lajes/vigas/escadas")
    p_iel.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_iel.add_argument("--storey", help="Filtrar por pavimento IFC (ex: 'Térreo', '2º Pavimento')")
    p_iel.add_argument("--type", default="all", choices=["all", "walls", "slabs", "beams", "columns", "stairs", "openings", "spaces"], help="Tipo de elemento (padrão: all)")
    p_iel.add_argument("--min-wall-thickness", type=float, default=7.0, help="Espessura mínima de parede em cm para filtrar gradis/box (padrão: 7.0; use 0 para incluir tudo)")
    p_iel.add_argument("--out-json", help="Salvar JSON completo em arquivo")
    p_iel.set_defaults(func=cmd_ifc_elements)

    p_ipl = sp_ifc.add_parser("plan", help="[Offline] Extrai planta baixa 2D limpa (.dxf compatível Eberick, .png e/ou .json) de um pavimento do .ifc")
    p_ipl.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_ipl.add_argument("--storey", help="Pavimento IFC (ex: 'Térreo', '2º Pavimento', 'Cobertura')")
    p_ipl.add_argument("--out-dxf", help="Caminho de saída da planta .dxf (R2007 com layers limpos)")
    p_ipl.add_argument("--out-png", help="Caminho de saída da prévia visual .png")
    p_ipl.add_argument("--out-json", help="Caminho de saída dos dados geométricos .json")
    p_ipl.add_argument("--unit", default="cm", choices=["cm", "m"], help="Unidade do DXF (padrão: cm -> 1:1 no Eberick com 'Não converter')")
    p_ipl.add_argument("--origin-zero", action="store_true", help="Deslocar origem da planta para (0,0) (desligado por padrão para preservar alinhamento entre pavimentos)")
    p_ipl.add_argument("--min-wall-thickness", type=float, default=7.0, help="Espessura mínima de parede em cm (padrão: 7.0)")
    p_ipl.add_argument("--no-axes", action="store_true", help="Não incluir layer ARQ_EIXOS_PAREDES no DXF")
    p_ipl.add_argument("--labels", action="store_true", help="Incluir textos de espessura de parede no DXF")
    p_ipl.set_defaults(func=cmd_ifc_plan)

    # desenho (Planta de referência sob Croqui -> Forma -> Desenho)
    p_des = sub.add_parser("desenho", help="Gerencia a janela 'Desenho' dos pavimentos (plantas arquitetônicas DWG/DXF sob a estrutura)")
    sp_des = p_des.add_subparsers(dest="des_cmd", required=True)
    p_do = sp_des.add_parser("open", help="Abre a janela 'Desenho-<pavimento>' (sob Croqui -> Forma -> Desenho)")
    p_do.add_argument("floor", help="Nome do pavimento no Eberick (ex: 'Baldrame', 'Térreo')")
    p_do.set_defaults(func=cmd_desenho_open)

    p_di2 = sp_des.add_parser("import-dxf", help="Importa um arquivo .dxf/.dwg na janela 'Desenho' do pavimento")
    p_di2.add_argument("floor", help="Pavimento de destino no Eberick (ex: 'Baldrame', 'Térreo')")
    p_di2.add_argument("dxf_path", help="Caminho para o arquivo .dxf ou .dwg")
    p_di2.add_argument("--scale-mode", default="auto", choices=["auto", "none", "after"], help="Escala: 'auto' (padrão: Converter automaticamente 1:1 cm -> 1:1 exato no Eberick), 'none' (aplica escala do croqui), 'after'")
    p_di2.add_argument("--orig-scale", default="1:1", help="Escala original quando --scale-mode=auto (ex: '1:100', '1:1')")
    p_di2.add_argument("--orig-unit", default="Centímetros", choices=["Metros", "Centímetros", "Milímetros"], help="Unidade original quando --scale-mode=auto")
    p_di2.add_argument("--layer-mode", default="keep", choices=["keep", "single"], help="'keep' (Manter do desenho original) ou 'single' (Inserir todos no nível)")
    p_di2.add_argument("--layer", default="Arquitetura", help="Nível de destino quando --layer-mode=single (padrão: Arquitetura)")
    p_di2.add_argument("--hatches", action="store_true", help="Importar hachuras")
    p_di2.add_argument("--origin", help="Coordenada X,Y para executar 'Posicionar origem' (origem) após importar")
    p_di2.add_argument("--dry-run", action="store_true", help="Preenche o diálogo DXF e fecha com Cancelar")
    p_di2.set_defaults(func=cmd_desenho_import_dxf)

    p_dor = sp_des.add_parser("origin", help="Posiciona a origem (0,0) na janela 'Desenho' do pavimento ('origem')")
    p_dor.add_argument("floor", help="Nome do pavimento no Eberick")
    p_dor.add_argument("x", type=float, help="Coordenada X do ponto de referência")
    p_dor.add_argument("y", type=float, help="Coordenada Y do ponto de referência")
    p_dor.set_defaults(func=cmd_desenho_origin)

    p_dfi = sp_des.add_parser("from-ifc", help="Fluxo completo: extrai planta limpa de um pavimento do .ifc em DXF (cm) e importa no 'Desenho' do Eberick")
    p_dfi.add_argument("floor", help="Pavimento de destino no Eberick (ex: 'Baldrame', 'Térreo')")
    p_dfi.add_argument("ifc_path", help="Caminho para o arquivo .ifc")
    p_dfi.add_argument("--storey", help="Pavimento dentro do .ifc (se omitido, usa o mesmo nome de floor)")
    p_dfi.add_argument("--out-dxf", help="Onde salvar o .dxf intermediário")
    p_dfi.add_argument("--out-png", help="Salvar também uma prévia .png da planta extraída")
    p_dfi.add_argument("--min-wall-thickness", type=float, default=7.0, help="Espessura mínima de parede em cm (padrão: 7.0)")
    p_dfi.add_argument("--origin-zero", action="store_true", help="Deslocar origem do DXF para (0,0)")
    p_dfi.add_argument("--no-axes", action="store_true", help="Não incluir layer ARQ_EIXOS_PAREDES")
    p_dfi.add_argument("--labels", action="store_true", help="Incluir rótulos de espessura de parede")
    p_dfi.add_argument("--layer-mode", default="keep", choices=["keep", "single"], help="Modo de layers no Eberick (padrão: keep)")
    p_dfi.add_argument("--layer", default="Arquitetura", help="Nível quando --layer-mode=single")
    p_dfi.add_argument("--origin", help="Coordenada X,Y para 'Posicionar origem' no Desenho após importar")
    p_dfi.add_argument("--dry-run", action="store_true", help="Extrai o DXF e abre o diálogo no Eberick sem confirmar")
    p_dfi.set_defaults(func=cmd_desenho_from_ifc)

    # presize (Motor modular de pré-dimensionamento offline — IFC, DXF ou JSON!)
    p_pre = sub.add_parser("presize", help="[Offline] Motor de pré-dimensionamento estrutural (a partir de .ifc, .dxf ou .json; modos 'frame' e 'ratio')")
    p_pre.add_argument("--ifc", help="Arquivo .ifc de entrada")
    p_pre.add_argument("--dxf", action="append", help="Arquivo(s) .dxf de planta baixa (repetível por pavimento, de baixo para cima)")
    p_pre.add_argument("--model-json", help="Arquivo .json com modelo estrutural já traçado (nós, vigas, lajes e cargas)")
    p_pre.add_argument("--mode", default="frame", choices=["frame", "ratio"], help="'frame' (pórtico/esforços diretos ELU+ELS NBR 6118) ou 'ratio' (relações rápidas L/10, L/12)")
    p_pre.add_argument("--beam-ratio", type=float, default=10.0, help="Relação L/h para vigas no modo 'ratio' (ex: 10 para 1/10, 12 para 1/12; padrão: 10)")
    p_pre.add_argument("--target-span", type=float, default=400.0, help="Vão usual desejado entre pilares em cm (ex: 300, 400, 500 ou 600; padrão: 400)")
    p_pre.add_argument("--min-pillar-dist", type=float, default=180.0, help="Distância mínima entre pilares em cm (padrão: 180)")
    p_pre.add_argument("--round-h", type=float, default=5.0, help="Passo de arredondamento da altura de vigas em cm (padrão: 5; use 10 p/ tábuas comerciais)")
    p_pre.add_argument("--fck", type=float, default=25.0, help="fck do concreto em MPa (padrão: 25)")
    p_pre.add_argument("--storey", help="Filtrar pavimento específico ao ler --ifc")
    p_pre.add_argument("--floor-name", action="append", help="Nome(s) de pavimento ao usar --dxf (repetível na mesma ordem)")
    p_pre.add_argument("--floor-height", type=float, default=300.0, help="Pé-direito padrão em cm para entrada --dxf (padrão: 300)")
    p_pre.add_argument("--unit", default="auto", choices=["auto", "cm", "m"], help="Unidade do DXF (padrão: auto)")
    p_pre.add_argument("--min-wall-thickness", type=float, default=7.0, help="Espessura mínima de parede em cm no IFC (padrão: 7.0)")
    p_pre.add_argument("--live-load", type=float, default=150.0, help="Carga acidental padrão das lajes em kgf/m² (padrão: 150)")
    p_pre.add_argument("--rev-load", type=float, default=100.0, help="Carga de revestimento padrão das lajes em kgf/m² (padrão: 100)")
    p_pre.add_argument("--keep-pillars", action="store_true", help="Manter pilares já existentes no --model-json sem relançar automaticamente")
    p_pre.add_argument("--out-json", help="Salvar memória de cálculo e dimensões em JSON")
    p_pre.add_argument("--out-crq-dir", help="Exportar arquivos .crq pré-dimensionados por pavimento nesta pasta")
    p_pre.set_defaults(func=cmd_presize)

    # analyze (Processamento estrutural, erros de dimensionamento ELU e relatórios/flechas ELS!)
    p_an = sub.add_parser("analyze", help="Processamento estrutural ('Processar'), erros de dimensionamento (ELU) e extração de diagnóstico/flechas (ELS)")
    sp_an = p_an.add_subparsers(dest="an_cmd", required=True)

    p_ap = sp_an.add_parser("process", help="[Eberick] Configura e dispara 'Análise -> Processar' e lê resultados/avisos (dry-run sem --apply)")
    p_ap.add_argument("--preset", default="completo", choices=["portico", "elu", "els", "completo"], help="Perfil rápido: 'portico' (só estática), 'elu' (+dimensionar), 'els' (+flechas), 'completo' (tudo)")
    p_ap.add_argument("--no-elu", action="store_true", help="Desmarcar 'Análise estática linear'")
    p_ap.add_argument("--etapas", action="store_true", help="Marcar 'Verificação das etapas construtivas'")
    p_ap.add_argument("--no-dim", action="store_true", help="Desmarcar 'Dimensionamento dos elementos'")
    p_ap.add_argument("--no-redist", action="store_true", help="Desmarcar 'Verificar limites de redistribuição em nós semirrígidos'")
    p_ap.add_argument("--no-flechas-portico", action="store_true", help="Desmarcar 'Determinação dos deslocamentos do pórtico' (ELS-DEF)")
    p_ap.add_argument("--no-flechas-lajes", action="store_true", help="Desmarcar 'Determinação dos deslocamentos das lajes' (ELS-DEF)")
    p_ap.add_argument("--rigidez-configurada", action="store_true", help="Adotar rigidez configurada em vez de calcular rigidez fissurada")
    p_ap.add_argument("--dinamica-portico", action="store_true", help="Marcar 'Análise dinâmica do pórtico' (ELS-VE)")
    p_ap.add_argument("--dinamica-lajes", action="store_true", help="Marcar 'Análise dinâmica das lajes' (ELS-VE)")
    p_ap.add_argument("--diagnostico", action="store_true", help="Gerar 'Diagnóstico da estrutura' automaticamente ao concluir")
    p_ap.add_argument("--apply", action="store_true", help="Confirmar OK e executar o processamento (sem --apply faz dry-run)")
    p_ap.set_defaults(func=cmd_analyze_process)

    p_ae = sp_an.add_parser("errors", help="[Eberick] Executa 'Dimensionar elementos' e extrai a árvore completa de erros (Erro Dxx + bitolas Axx)")
    p_ae.add_argument("--keep-open", action="store_true", help="Manter a janela 'Dimensionamento dos elementos' aberta ao final")
    p_ae.set_defaults(func=cmd_analyze_errors)

    p_ar = sp_an.add_parser("report", help="[Offline/Online] Extrai diagnóstico, flechas ELS e erros de dimensionamento em JSON e Markdown executivo")
    p_ar.add_argument("path", help="Pasta do projeto Eberick, arquivo .prj, ou caminho direto de 'Diagnostico_estrutura.html'")
    p_ar.add_argument("--refresh", action="store_true", help="[Eberick] Regerar 'Diagnóstico da estrutura' e 'Mensagens da análise' no Eberick antes de ler")
    p_ar.add_argument("--include-errors", action="store_true", help="[Eberick] Consultar também 'Dimensionar elementos' para listar erros Dxx/Axx individuais")
    p_ar.add_argument("--out-json", help="Salvar JSON estruturado")
    p_ar.add_argument("--out-md", help="Salvar relatório executivo em Markdown")
    p_ar.set_defaults(func=cmd_analyze_report)

    p_ael = sp_an.add_parser(
        "elements",
        help="[Eberick] Extrai esforços, taxas de aço, nº de barras e TODAS as bitolas permitidas por elemento (pilares, vigas, lajes, escadas, fundações)",
    )
    p_ael.add_argument("--floor", action="append", help="Pavimento(s) a extrair (repetível; padrão: todos os pavimentos da edificação)")
    p_ael.add_argument("--types", default="pilares,vigas,lajes,escadas,sapatas,blocos", help="Tipos separados por vírgula (padrão: pilares,vigas,lajes,escadas,sapatas,blocos)")
    p_ael.add_argument("--include-deflections", action="store_true", help="Incluir também a tabela completa de deslocamentos de vigas (Alt+X + GDWG DXF)")
    p_ael.add_argument("--project-dir", help="Pasta do projeto ou .prj para enriquecer vigas/lajes/fundações com HTMLs de cálculo e flechas ELS")
    p_ael.add_argument("--out-json", help="Salvar dados detalhados em JSON")
    p_ael.add_argument("--out-md", help="Salvar relatório detalhado em Markdown")
    p_ael.set_defaults(func=cmd_analyze_elements)

    p_adef = sp_an.add_parser(
        "deflections",
        help="[Eberick] Extrai via 'Deslocamentos (Alt+X)' + exportação 'GDWG' DXF a tabela completa de flechas de vigas (Imediata, Recalculada, Diferida, Total, Var. EI % e Excessivas)",
    )
    p_adef.add_argument("--floor", action="append", help="Pavimento(s) a exportar (repetível; padrão: todos os pavimentos)")
    p_adef.add_argument("--out-dxf-dir", help="Pasta opcional para manter os arquivos .dxf exportados via GDWG")
    p_adef.add_argument("--out-json", help="Salvar tabela consolidada em JSON")
    p_adef.add_argument("--out-md", help="Salvar tabela consolidada em Markdown")
    p_adef.set_defaults(func=cmd_analyze_deflections)

    # elements (Busca e leitura direcionada de elementos — rodados ou não, pavimentos e subníveis!)
    p_el = sub.add_parser("elements", help="Busca e consulta informações de elementos lançados (rodados ou não), por nome, regex, tipo, pavimento ou subnível")
    sp_el = p_el.add_subparsers(dest="el_cmd", required=True)

    p_ef = sp_el.add_parser("find", aliases=["search", "list"], help="Busca elementos em todos os pavimentos/subníveis ou filtrados (por nome, regex ou tipo; funciona rodado ou não)")
    p_ef.add_argument("--floor", action="append", help="Pavimento(s) a pesquisar (repetível; padrão: todos)")
    p_ef.add_argument("--sublevel", help="Filtrar subnível específico (ex.: '158.8' ou 'Croqui (altura 158.8)')")
    p_ef.add_argument("--no-sublevels", action="store_true", help="Não exportar/varrer subníveis intermediários")
    p_ef.add_argument("--name", help="Nome exato ou parcial do elemento (ex.: V7, P14)")
    p_ef.add_argument("--regex", help="Expressão regular para o nome (ex.: '^V1[0-9]$', '^P[1-5]$')")
    p_ef.add_argument("--type", action="append", help="Tipo(s): viga, pilar, pilar_fundacao, laje, escada, bloco, sapata, fundacao, barra (repetível ou CSV)")
    p_ef.add_argument("--crq", action="append", help="[Offline] Ler diretamente de arquivo(s) .crq sem precisar do Eberick aberto")
    p_ef.add_argument("--out-json", help="Salvar lista encontrada em JSON")
    p_ef.set_defaults(func=cmd_elements_find)

    p_eg = sp_el.add_parser("get", help="Lê dados detalhados de um elemento pelo nome (ou todos de um pavimento/subnível), escolhendo os campos desejados")
    p_eg.add_argument("name", nargs="?", help="Nome do elemento (ex.: V7, P14, L11, LE2). Omita para listar todos do pavimento/subnível")
    p_eg.add_argument("--regex", help="Filtrar por expressão regular (ex.: '^V(7|17)$')")
    p_eg.add_argument("--floor", action="append", help="Pavimento(s) alvo (repetível; padrão: todos)")
    p_eg.add_argument("--sublevel", help="Consultar um subnível específico (ex.: '158.8')")
    p_eg.add_argument("--include-sublevels", action="store_true", help="Incluir subníveis intermediários ao consultar pavimentos")
    p_eg.add_argument("--type", action="append", help="Filtrar tipo(s): viga, pilar, laje, escada, bloco, sapata, fundacao, barra")
    p_eg.add_argument(
        "--fields",
        action="append",
        help="Campos desejados (CSV ou repetível): geometria, cargas, barras, bitolas, taxa_armadura, esforco_max, flechas, flecha_imediata_max, flecha_diferida_max, flecha_total_max, erro, all (padrão: all)",
    )
    p_eg.add_argument("--project-dir", help="Pasta do projeto ou .prj para enriquecer com HTMLs de cálculo e Diagnóstico ELS")
    p_eg.add_argument("--crq", action="append", help="[Offline] Ler geometria/cargas diretamente de .crq sem Eberick aberto")
    p_eg.add_argument("--out-json", help="Salvar resultado em JSON")
    p_eg.set_defaults(func=cmd_elements_get)

    # optimize (Otimização iterativa/interativa de armaduras e seções — dry-run por padrão!)
    p_opt = sub.add_parser("optimize", help="[Eberick] Otimização interativa de armaduras e seções (diagnóstico, edição de seção, troca segura de bitolas e loop iterativo)")
    sp_opt = p_opt.add_subparsers(dest="opt_cmd", required=True)

    p_op = sp_opt.add_parser("plan", aliases=["diagnose"], help="[Somente leitura] Diagnostica erros ELU, flechas ELS e taxas de aço e gera plano priorizado de otimização")
    p_op.add_argument("--project-dir", help="Pasta do projeto ou .prj para ler Diagnostico_estrutura.html (flechas ELS)")
    p_op.add_argument("--floor", action="append", help="Pavimento(s) alvo (repetível; padrão: todos)")
    p_op.add_argument("--max-pillar-taxa", type=float, default=2.5, help="Taxa de armadura (%) acima da qual propor aumento de seção de pilar (padrão: 2.5)")
    p_op.add_argument("--round-h", type=float, default=5.0, help="Passo de arredondamento da altura de vigas em cm (padrão: 5; use 10 p/ múltiplos de 10)")
    p_op.add_argument("--no-rebar-tuning", action="store_true", help="Não incluir sugestões P4 de descongestionamento de bitolas")
    p_op.add_argument("--out-md", help="Salvar plano priorizado em Markdown")
    p_op.add_argument("--out-json", help="Salvar plano em JSON")
    p_op.set_defaults(func=cmd_optimize_plan)

    p_oes = sp_opt.add_parser("edit-section", help="Edita bw/h de uma viga ou b/h de um pilar (protege b <= h contra Erro L24; dry-run sem --apply)")
    p_oes.add_argument("elem_type", choices=["viga", "pilar"], help="Tipo do elemento: viga ou pilar")
    p_oes.add_argument("name", help="Nome do elemento (ex.: V7, P14)")
    p_oes.add_argument("--floor", help="Pavimento (obrigatório para viga)")
    p_oes.add_argument("--bw", type=float, help="Nova largura bw da viga em cm")
    p_oes.add_argument("--b", type=float, help="Nova menor dimensão b do pilar em cm (deve respeitar b <= h)")
    p_oes.add_argument("--h", type=float, help="Nova altura h da viga ou maior dimensão h do pilar em cm")
    p_oes.add_argument("--spans", action="append", help="Trechos 1-based da viga (CSV ou repetível; padrão: todos)")
    p_oes.add_argument("--lances", action="append", help="Lances do pilar (ex.: L2,L1; padrão: toda a prumada)")
    p_oes.add_argument("--no-recalc", action="store_true", help="Não clicar em Calcular após editar")
    p_oes.add_argument("--apply", action="store_true", help="Aplicar alteração no Eberick (sem --apply faz dry-run)")
    p_oes.set_defaults(func=cmd_optimize_edit_section)

    p_osr = sp_opt.add_parser("set-rebar", help="Troca a bitola adotada no ComboBox (aceita SOMENTE bitolas permitidas pelo Eberick; dry-run sem --apply)")
    p_osr.add_argument("elem_type", choices=["viga", "pilar", "laje"], help="Tipo do elemento")
    p_osr.add_argument("name", help="Nome do elemento (ex.: V1, P14, L1)")
    p_osr.add_argument("--value", required=True, help="Nova bitola exata ou trecho (ex.: '3 ø 10.0', '4 ø 12.5', 'ø 6.3 c/20')")
    p_osr.add_argument("--floor", help="Pavimento (obrigatório para viga/laje)")
    p_osr.add_argument("--target", default="positiva", help="Alvo: viga (positiva|porta_estribo|negativa|estribo|ramos), pilar (armadura_B|armadura_H|estribo), laje (pos_X|pos_Y|negativa)")
    p_osr.add_argument("--row", type=int, default=0, help="Índice 0-based do trecho/apoio/lance (padrão: 0)")
    p_osr.add_argument("--apply", action="store_true", help="Aplicar seleção no Eberick (sem --apply faz dry-run)")
    p_osr.set_defaults(func=cmd_optimize_set_rebar)

    p_on = sp_opt.add_parser("native", help="Aciona os otimizadores nativos do Eberick (Otimização seção / Uniformização armadura de pilares ou Otimizar vigas)")
    p_on.add_argument("target", choices=["pilares", "vigas"], help="Alvo: pilares ou vigas")
    p_on.add_argument("--mode", default="secao", choices=["secao", "uniformizacao"], help="Modo para pilares: secao ou uniformizacao")
    p_on.add_argument("--scope", default="all", choices=["all", "single"], help="Escopo: all (todos) ou single (elemento específico)")
    p_on.add_argument("--floor", help="Pavimento (obrigatório para vigas)")
    p_on.add_argument("--name", help="Nome do elemento (quando --scope single)")
    p_on.add_argument("--apply", action="store_true", help="Executar e aplicar a otimização no Eberick (sem --apply faz dry-run)")
    p_on.set_defaults(func=cmd_optimize_native)

    p_oev = sp_opt.add_parser(
        "evaluate",
        help="Aciona 'Avaliar seções (Alt+J)' nativo (Pilares->Otimização seção ou Vigas->Otimização Alt+B), configura variações e lê a tabela HTML de custos + seção vencedora em negrito",
    )
    p_oev.add_argument("elem_type", choices=["pilar", "viga"], help="Tipo do elemento: pilar ou viga")
    p_oev.add_argument("name", help="Nome do elemento (ex.: P14, V6)")
    p_oev.add_argument("--floor", help="Pavimento da viga (obrigatório quando elem_type=viga)")
    p_oev.add_argument("--pavimento-pilar", help="Pavimento/lance específico no ListBox de 'Avaliar seções do pilar' (opcional)")
    p_oev.add_argument("--materiais", default="Aço e concreto", help="Materiais considerados: 'Aço e concreto' | 'Aço, concreto e forma' | 'Aço'")
    p_oev.add_argument("--sem-execucao", action="store_true", help="Desmarcar 'Incluir custo de execução'")
    p_oev.add_argument("--sem-altura", action="store_true", help="Desmarcar 'Otimizar altura'")
    p_oev.add_argument("--passo-altura", type=float, default=5.0, help="Altura: variação múltipla de X cm (padrão: 5.0)")
    p_oev.add_argument("--acrescimos-altura", type=int, default=2, help="Altura: nº de tentativas de acréscimo (padrão: 2)")
    p_oev.add_argument("--reducoes-altura", type=int, default=2, help="Altura: nº de tentativas de redução (padrão: 2)")
    p_oev.add_argument("--otimizar-largura", action="store_true", help="Marcar 'Otimizar largura'")
    p_oev.add_argument("--passo-largura", type=float, default=1.0, help="Largura: variação múltipla de X cm (padrão: 1.0)")
    p_oev.add_argument("--acrescimos-largura", type=int, default=2, help="Largura: nº de tentativas de acréscimo (padrão: 2)")
    p_oev.add_argument("--reducoes-largura", type=int, default=1, help="Largura: nº de tentativas de redução (padrão: 1)")
    p_oev.add_argument("--project-dir", help="Pasta do projeto ou .prj para localizar e parsear o HTML de custos gerado")
    p_oev.add_argument("--apply-best", action="store_true", help="Após gerar o relatório, aplicar automaticamente a seção de menor custo (requer --apply)")
    p_oev.add_argument("--out-md", help="Salvar tabela de custos em Markdown")
    p_oev.add_argument("--out-json", help="Salvar resultado completo em JSON")
    p_oev.add_argument("--apply", action="store_true", help="Confirmar OK no diálogo e calcular custos (sem --apply faz dry-run)")
    p_oev.set_defaults(func=cmd_optimize_evaluate)

    p_or = sp_opt.add_parser("run", help="Executa 1 iteração completa do ciclo interativo (Diagnóstico -> Aplicação seletiva -> Processar -> Antes vs Depois)")
    p_or.add_argument("--project-dir", help="Pasta do projeto ou .prj")
    p_or.add_argument("--floor", action="append", help="Pavimento(s) alvo")
    p_or.add_argument("--ids", action="append", help="IDs específicos do plano a aplicar (ex.: A1,A2,A5)")
    p_or.add_argument("--max-priority", type=int, default=2, help="Prioridade máxima a aplicar quando --ids não é informado (1=ELU, 2=ELS, 3=Taxa, 4=Bitola; padrão: 2)")
    p_or.add_argument("--max-pillar-taxa", type=float, default=2.5, help="Limite de taxa de armadura (%) em pilares (padrão: 2.5)")
    p_or.add_argument("--round-h", type=float, default=5.0, help="Passo de arredondamento da altura de vigas em cm (padrão: 5)")
    p_or.add_argument("--reprocess-preset", default="completo", choices=["completo", "elu", "els", "portico", "none"], help="Preset de Processar após editar (padrão: completo)")
    p_or.add_argument("--out-json", help="Salvar relatório da iteração em JSON")
    p_or.add_argument("--apply", action="store_true", help="Aplicar alterações e reprocessar (sem --apply faz preview dry-run)")
    p_or.set_defaults(func=cmd_optimize_run)

    # cad (Barra de comandos interativa com leitura do prompt, localizador no croqui e edição estrutural CAD!)
    p_cad = sub.add_parser("cad", help="[Eberick] Controle interativo da barra de comandos CAD (prompt/send/run), localizador no croqui e edições estruturais (apagar, convvb, convpn, convpf, aditrecho, etc.)")
    sp_cad = p_cad.add_subparsers(dest="cad_cmd", required=True)

    p_cp = sp_cad.add_parser("prompt", help="Lê o texto atual exibido ao lado da barra de comandos CAD (ex.: 'Comando', 'Linha-Primeiro ponto')")
    p_cp.add_argument("--floor", help="Opcional: abrir/ativar o croqui deste pavimento antes de ler")
    p_cp.add_argument("--sublevel", help="Opcional: subnível intermediário (ex.: '158.8')")
    p_cp.set_defaults(func=cmd_cad_prompt)

    p_cs = sp_cad.add_parser("send", help="Envia QUALQUER comando, coordenada ('100,200') ou Enter vazio ('') e retorna prompt ANTES e DEPOIS para validação passo a passo")
    p_cs.add_argument("text", nargs="?", default="", help="Comando, coordenada ou resposta a digitar (omita ou '' para Enter)")
    p_cs.add_argument("--floor", help="Opcional: abrir/ativar o croqui deste pavimento antes de enviar")
    p_cs.add_argument("--sublevel", help="Opcional: subnível intermediário")
    p_cs.add_argument("--cancel-before", action="store_true", help="Enviar ESC antes para limpar comando anterior")
    p_cs.add_argument("--expect", help="Trecho esperado no prompt após enviar (ex.: 'primeiro ponto', 'segundo ponto')")
    p_cs.add_argument("--end-esc", action="store_true", help="Cancelar com ESC após ler o prompt resultante")
    p_cs.add_argument("--wait", type=float, default=0.35, help="Tempo de espera em segundos após enviar (padrão: 0.35)")
    p_cs.set_defaults(func=cmd_cad_send)

    p_cr = sp_cad.add_parser("run", help="Executa um comando CAD seguido de múltiplos passos/coordenadas registrando o prompt de cada etapa")
    p_cr.add_argument("command", help="Comando CAD nativo (ex.: linha, apagar, convvb, no)")
    p_cr.add_argument("--step", action="append", help="Resposta/coordenada para cada prompt subsequente (repetível, ex.: --step 100,200 --step 300,200)")
    p_cr.add_argument("--floor", help="Pavimento do croqui")
    p_cr.add_argument("--sublevel", help="Subnível intermediário")
    p_cr.add_argument("--keep-active", action="store_true", help="Não enviar ESC antes de iniciar")
    p_cr.add_argument("--confirm-enter", action="store_true", help="Enviar um Enter vazio extra ao final para confirmar seleção")
    p_cr.add_argument("--end-esc", action="store_true", help="Enviar ESC ao final")
    p_cr.add_argument("--wait", type=float, default=0.35, help="Espera entre passos (padrão: 0.35s)")
    p_cr.set_defaults(func=cmd_cad_run)

    p_cl = sp_cad.add_parser("locate", help="Localiza elementos no croqui e retorna coordenadas exatas (`pick_xy`) prontas para comandos CAD (online ou --crq offline)")
    p_cl.add_argument("--floor", help="Pavimento do croqui (obrigatório online)")
    p_cl.add_argument("--sublevel", help="Subnível intermediário (ex.: '158.8')")
    p_cl.add_argument("--name", action="append", help="Nome(s) exato(s) do(s) elemento(s) (CSV ou repetível, ex.: V7,P14)")
    p_cl.add_argument("--regex", help="Regex para nome (ex.: '^V1[0-5]$')")
    p_cl.add_argument("--type", action="append", help="Tipo(s): viga, pilar, pilar_fundacao, laje, barra")
    p_cl.add_argument("--crq", help="[Offline] Arquivo .crq local sem precisar do Eberick aberto")
    p_cl.set_defaults(func=cmd_cad_locate)

    p_cd = sp_cad.add_parser("delete", help="Deleta elementos no croqui (`apagar`) por nome, regex, tipo ou coordenada (dry-run sem --apply)")
    p_cd.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cd.add_argument("--sublevel", help="Subnível intermediário")
    p_cd.add_argument("--name", action="append", help="Nome(s) do(s) elemento(s) (CSV ou repetível)")
    p_cd.add_argument("--regex", help="Regex de nomes")
    p_cd.add_argument("--type", action="append", help="Tipo(s) de elementos")
    p_cd.add_argument("--coord", action="append", help="Coordenada(s) X,Y direta(s) para apagar (repetível)")
    p_cd.add_argument("--apply", action="store_true", help="Executar exclusão no Eberick (sem --apply faz dry-run)")
    p_cd.set_defaults(func=cmd_cad_delete)

    p_cb = sp_cad.add_parser("beam-to-bar", help="Transforma viga(s) em barra(s) de contorno (`convvb`, dry-run sem --apply)")
    p_cb.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cb.add_argument("--sublevel", help="Subnível intermediário")
    p_cb.add_argument("--name", action="append", required=True, help="Nome(s) da(s) viga(s) (CSV ou repetível, ex.: V7,V8)")
    p_cb.add_argument("--apply", action="store_true", help="Executar conversão no Eberick")
    p_cb.set_defaults(func=cmd_cad_beam_to_bar)

    p_cpn = sp_cad.add_parser("pillar-to-node", help="Transforma pilar(es) em nó(s) (`convpn`, dry-run sem --apply)")
    p_cpn.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cpn.add_argument("--sublevel", help="Subnível intermediário")
    p_cpn.add_argument("--name", action="append", required=True, help="Nome(s) do(s) pilar(es) (CSV ou repetível, ex.: P5,P6)")
    p_cpn.add_argument("--apply", action="store_true", help="Executar conversão no Eberick")
    p_cpn.set_defaults(func=cmd_cad_pillar_to_node)

    p_ccf = sp_cad.add_parser("convert-pillar", help="Converte pilar <-> fundação (`convpff`) / pilar de fundação (`convpf`) / pilar (`convfp`) (dry-run sem --apply)")
    p_ccf.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ccf.add_argument("--name", action="append", required=True, help="Nome(s) do(s) pilar(es) (CSV ou repetível)")
    p_ccf.add_argument("--to", required=True, choices=["pilar_fundacao", "fundacao", "pilar"], help="Destino da conversão")
    p_ccf.add_argument("--apply", action="store_true", help="Executar conversão no Eberick")
    p_ccf.set_defaults(func=cmd_cad_convert_pillar)

    p_crs = sp_cad.add_parser("remove-stack", help="Remove a prumada inteira de pilar(es) em todos os pavimentos (`elimprum`, dry-run sem --apply)")
    p_crs.add_argument("--floor", required=True, help="Pavimento onde selecionar o(s) pilar(es)")
    p_crs.add_argument("--name", action="append", required=True, help="Nome(s) do(s) pilar(es)")
    p_crs.add_argument("--apply", action="store_true", help="Executar remoção da prumada no Eberick")
    p_crs.set_defaults(func=cmd_cad_remove_stack)

    p_cas = sp_cad.add_parser("add-beam-span", help="Adiciona trecho a uma viga existente (`aditrecho`, dry-run sem --apply)")
    p_cas.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cas.add_argument("--sublevel", help="Subnível intermediário")
    p_cas.add_argument("--beam", required=True, help="Nome da viga existente (ex.: V7)")
    p_cas.add_argument("--to-node", help="Nome do pilar/nó destino (localizado automaticamente no croqui)")
    p_cas.add_argument("--to-coord", help="Coordenada destino X,Y em cm (ex.: 500,200)")
    p_cas.add_argument("--via", action="append", help="Ponto(s) intermediário(s) X,Y opcionais (repetível)")
    p_cas.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cas.set_defaults(func=cmd_cad_add_beam_span)

    p_cdv = sp_cad.add_parser("divide-beam", help="Divide uma viga existente em um nó (`div`, dry-run sem --apply)")
    p_cdv.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cdv.add_argument("--sublevel", help="Subnível intermediário")
    p_cdv.add_argument("--beam", required=True, help="Nome da viga")
    p_cdv.add_argument("--node", help="Nome do pilar/nó na viga onde dividir (ex.: P5)")
    p_cdv.add_argument("--at", help="Coordenada X,Y do nó na viga em cm")
    p_cdv.add_argument("--apply", action="store_true", help="Executar divisão no Eberick")
    p_cdv.set_defaults(func=cmd_cad_divide_beam)

    p_cfx = sp_cad.add_parser("fixity", help="Aplica vínculo (rotular, semirrigido ou engastar) a viga(s) ou pilar(es)")
    p_cfx.add_argument("elem_type", choices=["viga", "pilar"], help="Tipo: viga ou pilar")
    p_cfx.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cfx.add_argument("--sublevel", help="Subnível intermediário")
    p_cfx.add_argument("--name", action="append", required=True, help="Nome(s) do(s) elemento(s)")
    p_cfx.add_argument("--mode", required=True, choices=["rotular", "semirrigido", "engastar"], help="Vínculo a aplicar (semirrigido apenas para vigas)")
    p_cfx.add_argument("--node", help="Para viga: nome do apoio/pilar do nó (ex.: P5)")
    p_cfx.add_argument("--node-coord", help="Para viga: coordenada X,Y do nó/apoio")
    p_cfx.add_argument("--end", choices=["inicio", "fim"], help="Para viga sem --node: escolher extremidade inicio ou fim")
    p_cfx.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cfx.set_defaults(func=cmd_cad_fixity)

    p_cbl = sp_cad.add_parser("beam-links", help="Aplica vínculos em lote em vigas (`vinculos`, `engtodasvigas`, `rottodasvigas`)")
    p_cbl.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cbl.add_argument("--mode", default="dialog", choices=["dialog", "engastar_todas", "rotular_todas"], help="Modo de aplicação (padrão: dialog)")
    p_cbl.add_argument("--extremo-viga", default="Não alterar", help="Nó extremo em viga: Rotular|Engastar|Semirrígido|Não alterar")
    p_cbl.add_argument("--extremo-pilar", default="Não alterar", help="Nó extremo em pilar: Rotular|Engastar|Semirrígido|Não alterar")
    p_cbl.add_argument("--interno-pilar", default="Não alterar", help="Nó interno em pilar: Engastar|Semirrígido|Não alterar")
    p_cbl.add_argument("--extremo-parede", default="Não alterar", help="Nó extremo em parede: Rotular|Engastar|Semirrígido|Não alterar")
    p_cbl.add_argument("--interno-parede", default="Não alterar", help="Nó interno em parede: Engastar|Semirrígido|Não alterar")
    p_cbl.add_argument("--name", action="append", help="Vigas específicas (seleção)")
    p_cbl.add_argument("--floors", action="append", help="Pavimentos inteiros (CSV ou repetível)")
    p_cbl.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cbl.set_defaults(func=cmd_cad_beam_links)

    p_cfl = sp_cad.add_parser("foundation-links", help="Altera vínculos das fundações (`atribvinc`, `engfund`, `libfund`)")
    p_cfl.add_argument("--floor", required=True, help="Pavimento das fundações (ex.: Baldrame)")
    p_cfl.add_argument("--type", dest="link_type", default="Rotulado", help="Rotulado|Engastado|Deslizante|Elástico padrão|Personalizado")
    p_cfl.add_argument("--name", action="append", help="Nome(s) da(s) fundação(ões) (CSV ou repetível)")
    p_cfl.add_argument("--all", action="store_true", help="Aplicar a todas as fundações do pavimento (`engfund`/`libfund`)")
    p_cfl.add_argument("--dof", action="append", help="Para Personalizado: eixo=Modo[:K] (ex.: --dof dz=Elástico:5000 --dof rx=Livre)")
    p_cfl.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cfl.set_defaults(func=cmd_cad_foundation_links)

    p_csf = sp_cad.add_parser("slab-fixity", help="Vínculos de lajes (`englaje`, `liblaje`, `engasteredist`, `englajeviga`, `todasleng`, `todasllib`)")
    p_csf.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_csf.add_argument("--sublevel", help="Subnível intermediário")
    p_csf.add_argument("--mode", required=True, choices=["engastar", "rotular", "redistribuicao", "engastar_viga", "engastar_lance", "engastar_todas", "rotular_todas"])
    p_csf.add_argument("--bar", action="append", help="Nome(s) da(s) viga(s)/barra(s) de bordo")
    p_csf.add_argument("--coord", action="append", help="Coordenada(s) X,Y da(s) barra(s)")
    p_csf.add_argument("--slab", help="Nome da laje (obrigatório em --mode engastar_viga)")
    p_csf.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_csf.set_defaults(func=cmd_cad_slab_fixity)

    p_ccp = sp_cad.add_parser("copy-data", help="Copiar dados (`cpdados`) de um elemento referência para outros elementos ou pavimentos inteiros")
    p_ccp.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ccp.add_argument("--sublevel", help="Subnível intermediário")
    p_ccp.add_argument("--from", dest="source", help="Nome do elemento referência (ex.: L1, V2, P1)")
    p_ccp.add_argument("--from-coord", help="Coordenada X,Y do elemento referência")
    p_ccp.add_argument("--props", action="append", help="Propriedades a copiar por rótulo parcial (ex.: geometria,grupo de carga,carga extra ou todos)")
    p_ccp.add_argument("--to", action="append", help="Nome(s) do(s) elemento(s) destino (CSV ou repetível, ex.: L2,L3,L4)")
    p_ccp.add_argument("--to-coord", action="append", help="Coordenada(s) X,Y de destino")
    p_ccp.add_argument("--to-floors", action="append", help="Aplicar a TODOS do mesmo tipo nestes pavimentos ('Aplicar para')")
    p_ccp.add_argument("--scope", choices=["selecao", "inteira"], help="Para vigas/pilares: selecao ou inteira (Viga inteira / Prumada inteira)")
    p_ccp.add_argument("--type", help="Tipo opcional para desambiguação (laje|viga|pilar|pilar_fundacao|barra)")
    p_ccp.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_ccp.set_defaults(func=cmd_cad_copy_data)

    p_cun = sp_cad.add_parser("unify-beams", help="Unifica 2 ou mais vigas em uma única (`unif`)")
    p_cun.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cun.add_argument("--sublevel", help="Subnível intermediário")
    p_cun.add_argument("--name", action="append", required=True, help="Nomes das vigas em ordem (ex.: V1,V2)")
    p_cun.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cun.set_defaults(func=cmd_cad_unify_beams)

    p_crp = sp_cad.add_parser("rotate-pillar", help="Rotaciona um pilar sem deslocar as vigas (`girar`)")
    p_crp.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_crp.add_argument("--sublevel", help="Subnível intermediário")
    p_crp.add_argument("--name", required=True, help="Nome do pilar (ex.: P2)")
    p_crp.add_argument("--angle", type=float, required=True, help="Ângulo de rotação em graus (ex.: 90)")
    p_crp.add_argument("--ref", help="Ponto de referência X,Y opcional (omita para ponto fixo atual)")
    p_crp.add_argument("--fix-vertex", help="Vértice X,Y para fixar seção após girar (omita para centro)")
    p_crp.add_argument("--fix-point", help="Ponto fixo X,Y após girar")
    p_crp.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_crp.set_defaults(func=cmd_cad_rotate_pillar)

    p_cno = sp_cad.add_parser("node", help="Operações de nós: criar (`no`), remover (`elimno`), unir (`unirno`), reposicionar (`reposicionar`)")
    p_cno.add_argument("action", choices=["criar", "remover", "unir", "reposicionar"])
    p_cno.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cno.add_argument("--sublevel", help="Subnível intermediário")
    p_cno.add_argument("--coord", action="append", required=True, help="Coordenada(s) X,Y do(s) nó(s) (repetível)")
    p_cno.add_argument("--bar", help="Para reposicionar: nome da viga/barra")
    p_cno.add_argument("--bar-coord", help="Para reposicionar: ponto X,Y sobre a barra")
    p_cno.add_argument("--to", help="Para reposicionar: nova coordenada X,Y")
    p_cno.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cno.set_defaults(func=cmd_cad_node)

    p_cfs = sp_cad.add_parser("fix-section", help="Fixa seção de pilar (`fixarsec`), viga (`fixviga`) ou trecho de viga (`fixtrecho`)")
    p_cfs.add_argument("elem_type", choices=["pilar", "viga", "viga_trecho"])
    p_cfs.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cfs.add_argument("--sublevel", help="Subnível intermediário")
    p_cfs.add_argument("--name", required=True, help="Nome do pilar ou viga")
    p_cfs.add_argument("--face", help="Coordenada X,Y da face/vértice a fixar (omita para centrar)")
    p_cfs.add_argument("--fix-at", help="Ponto fixo X,Y ou distância do eixo (cm)")
    p_cfs.add_argument("--span", type=int, default=0, help="Índice do trecho da viga (0-based, padrão: 0)")
    p_cfs.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cfs.set_defaults(func=cmd_cad_fix_section)

    p_cop = sp_cad.add_parser("opening", help="Vazio (`vazio`), furos em laje (`furo_ret`/`furo_circ`), furo em viga (`furo_viga`) e remover furos (`remover`)")
    p_cop.add_argument("kind", choices=["vazio", "furo_ret", "furo_circ", "furo_viga", "remover"])
    p_cop.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cop.add_argument("--sublevel", help="Subnível intermediário")
    p_cop.add_argument("--at", help="Ponto inicial / centro X,Y")
    p_cop.add_argument("--to", help="Ponto final (furo_ret) ou tangente (furo_circ) X,Y")
    p_cop.add_argument("--radius", type=float, help="Raio em cm (furo_circ)")
    p_cop.add_argument("--slab", help="Nome da laje (para vazio)")
    p_cop.add_argument("--beam", help="Nome da viga (para furo_viga)")
    p_cop.add_argument("--orientation", default="Horizontal", help="furo_viga: Horizontal|Vertical")
    p_cop.add_argument("--shape", default="Circular", help="furo_viga: Circular|Retangular")
    p_cop.add_argument("--b", type=float, default=10.0, help="furo_viga: Base/Diâmetro B (cm)")
    p_cop.add_argument("--h", type=float, default=10.0, help="furo_viga: Altura H (cm, se Retangular)")
    p_cop.add_argument("--dist-top", type=float, default=10.0, help="furo_viga: Distância ao topo d (cm)")
    p_cop.add_argument("--dist-face", type=float, default=10.0, help="furo_viga: Distância à face f (cm)")
    p_cop.add_argument("--remove-elements", default="Vigas e lajes", help="remover: Vigas|Lajes|Vigas e lajes")
    p_cop.add_argument("--floors", action="append", help="remover: pavimentos alvo")
    p_cop.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cop.set_defaults(func=cmd_cad_opening)

    p_ccf2 = sp_cad.add_parser("camber", help="Insere contraflecha em viga (`cf`)")
    p_ccf2.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ccf2.add_argument("--sublevel", help="Subnível intermediário")
    p_ccf2.add_argument("--beam", help="Nome da viga (usa ponto médio do 1º trecho)")
    p_ccf2.add_argument("--at", help="Coordenada X,Y sobre o eixo da viga")
    p_ccf2.add_argument("--value", type=float, required=True, help="Valor da contraflecha em cm (ex.: 1.5)")
    p_ccf2.add_argument("--label", default="C.F.", help="Indicação (padrão: C.F.)")
    p_ccf2.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_ccf2.set_defaults(func=cmd_cad_camber)

    p_cld = sp_cad.add_parser("load", help="Lança/remove cargas: `linear`, `concentrada`, `area`, `remover`")
    p_cld.add_argument("kind", choices=["linear", "concentrada", "area", "remover"])
    p_cld.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cld.add_argument("--sublevel", help="Subnível intermediário")
    p_cld.add_argument("--action-type", default="Adicional", help="Ação: Adicional|Solo|Acidental|Água|Subpressão")
    p_cld.add_argument("--value", type=float, default=0.0, help="Valor da carga (kgf/m para linear, kgf/m² para area)")
    p_cld.add_argument("--coord", action="append", help="Coordenada(s) X,Y (repetível)")
    p_cld.add_argument("--name", action="append", help="Elemento(s) alvo por nome")
    p_cld.add_argument("--fx", type=float, default=0.0, help="Concentrada Fx (tf)")
    p_cld.add_argument("--fy", type=float, default=0.0, help="Concentrada Fy (tf)")
    p_cld.add_argument("--fz", type=float, default=0.0, help="Concentrada Fz (tf)")
    p_cld.add_argument("--mx", type=float, default=0.0, help="Concentrada Mx (kgf.m)")
    p_cld.add_argument("--my", type=float, default=0.0, help="Concentrada My (kgf.m)")
    p_cld.add_argument("--mz", type=float, default=0.0, help="Concentrada Mz (kgf.m)")
    p_cld.add_argument("--replace", action="store_true", help="Concentrada: substituir carga existente em vez de somar")
    p_cld.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cld.set_defaults(func=cmd_cad_load)

    p_cct = sp_cad.add_parser("cut", help="Cortes no projeto (`projeto`), cortes na forma (`forma`/`remover_forma`) e renumerar cortes (`renumerar`)")
    p_cct.add_argument("kind", choices=["projeto", "forma", "remover_forma", "renumerar"])
    p_cct.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cct.add_argument("--sublevel", help="Subnível intermediário")
    p_cct.add_argument("--label", default="A", help="projeto: Indicação do corte (padrão: A)")
    p_cct.add_argument("--scale", default="1:50", help="projeto: Escala (padrão: 1:50)")
    p_cct.add_argument("--planified", action="store_true", help="projeto: Gerar corte planificado")
    p_cct.add_argument("--projection", default="corrente", choices=["corrente", "todos", "selecionados"], help="projeto: Projeção do corte")
    p_cct.add_argument("--floors", action="append", help="projeto: Pavimentos se --projection selecionados")
    p_cct.add_argument("--p1", help="projeto: Ponto inicial da linha de corte X,Y")
    p_cct.add_argument("--p2", help="projeto: Ponto final da linha de corte X,Y")
    p_cct.add_argument("--limit", help="projeto: Ponto limite / lado de visualização X,Y")
    p_cct.add_argument("--beam", action="append", help="forma/remover_forma: Nome(s) da(s) viga(s)")
    p_cct.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cct.set_defaults(func=cmd_cad_cut)

    p_crn = sp_cad.add_parser("renumber", help="Renumera elementos estruturais (`rentodos`)")
    p_crn.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_crn.add_argument("--scope", default="pavimento", choices=["pavimento", "projeto"], help="Pavimento corrente ou Projeto inteiro")
    p_crn.add_argument("--tolerance", type=float, default=50.0, help="Tolerância de alinhamento em cm (padrão: 50)")
    p_crn.add_argument("--keep-selection", action="store_true", help="Manter seleção atual da grade em vez de clicar em 'Todos'")
    p_crn.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_crn.set_defaults(func=cmd_cad_renumber)

    p_cmt = sp_cad.add_parser("move-text", help="Reposiciona texto de pilar (`postextopilar`) ou laje (`posnome`)")
    p_cmt.add_argument("elem_type", choices=["pilar", "laje"])
    p_cmt.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cmt.add_argument("--sublevel", help="Subnível intermediário")
    p_cmt.add_argument("--name", required=True, help="Nome do pilar ou laje")
    p_cmt.add_argument("--to", required=True, help="Nova posição X,Y do texto em cm")
    p_cmt.add_argument("--vertex", help="Para pilar: coordenada X,Y do vértice de referência (omita para centro)")
    p_cmt.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cmt.set_defaults(func=cmd_cad_move_text)

    p_cck = sp_cad.add_parser("check", help="Executa verificação CAD somente-leitura (`veriflan`, `verifprox`, `verifprum`)")
    p_cck.add_argument("check", choices=["lancamento", "proximidades", "prumadas"])
    p_cck.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cck.set_defaults(func=cmd_cad_check)

    p_ccsup = sp_cad.add_parser("check-supports", help="Audita ao vivo apoios de vigas em pilares/fundações ('nós grandes'): detecta quase-apoios fora da face e mini-trechos de alto cisalhamento")
    p_ccsup.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ccsup.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_ccsup.add_argument("--short-span", type=float, default=35.0, help="Limite de trecho curto (cm, padrão: 35)")
    p_ccsup.add_argument("--near-miss", type=float, default=30.0, help="Distância máxima até a face do pilar para alertar quase-apoio (cm, padrão: 30)")
    p_ccsup.set_defaults(func=cmd_cad_check_supports)

    p_clay = sp_cad.add_parser("layers", help="Controle de níveis (layers), isolamento (`isonivel`/`deslnivel`) e perfis de níveis (`Geral`, `Personalizado`, etc.) na guia Desenho")
    sp_clay = p_clay.add_subparsers(dest="layers_cmd", required=True)

    p_clp = sp_clay.add_parser("profile", help="Lê o perfil de níveis atual/disponíveis ou alterna para outro perfil (ex.: `Geral` para encerrar isolamento)")
    p_clp.add_argument("profile", nargs="?", help="Nome do perfil desejado (ex.: 'Geral', 'Croqui', 'Forma' — omita para apenas ler)")
    p_clp.add_argument("--floor", help="Opcional: abre/ativa este pavimento antes (se omitido, atua na janela CAD já aberta — Croqui, Desenho ou Forma)")
    p_clp.add_argument("--window", default="croqui", choices=["croqui", "desenho", "forma"], help="Tipo de janela CAD ao informar --floor (padrão: croqui)")
    p_clp.add_argument("--sublevel", help="Subnível intermediário opcional (usado com --floor)")
    p_clp.add_argument("--apply", action="store_true", help="Aplicar troca de perfil no Eberick (sem --apply faz dry-run)")
    p_clp.set_defaults(func=cmd_cad_layers_profile)

    p_cli = sp_clay.add_parser("isolate", help="Isola (`isonivel`) apenas os níveis dos elementos selecionados (muda perfil para Personalizado)")
    p_cli.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cli.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_cli.add_argument("--name", action="append", help="Nome(s) de elemento(s) cujos níveis devem ficar visíveis (ex.: V2,P1)")
    p_cli.add_argument("--coord", action="append", help="Coordenada(s) X,Y alternativa(s) a --name")
    p_cli.add_argument("--apply", action="store_true", help="Executar isolamento ao vivo")
    p_cli.set_defaults(func=cmd_cad_layers_isolate)

    p_clh = sp_clay.add_parser("hide", help="Desliga (`deslnivel`) os níveis dos elementos selecionados")
    p_clh.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_clh.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_clh.add_argument("--name", action="append", help="Nome(s) de elemento(s) cujos níveis devem ser desligados (ex.: V2)")
    p_clh.add_argument("--coord", action="append", help="Coordenada(s) X,Y alternativa(s) a --name")
    p_clh.add_argument("--apply", action="store_true", help="Desligar níveis ao vivo")
    p_clh.set_defaults(func=cmd_cad_layers_hide)

    p_cll = sp_clay.add_parser("list", help="Lista os níveis em uso na janela (com Visível/Ativo) ou todos os níveis do projeto (`DESENHO -> Níveis`)")
    p_cll.add_argument("--floor", help="Opcional: abre/ativa este pavimento antes (se omitido, atua na janela CAD já aberta)")
    p_cll.add_argument("--window", default="croqui", choices=["croqui", "desenho", "forma"], help="Tipo de janela CAD ao informar --floor (padrão: croqui)")
    p_cll.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_cll.add_argument("--all", action="store_true", help="Listar todos os ~700 níveis cadastrados no projeto (padrão: apenas em uso na janela)")
    p_cll.set_defaults(func=cmd_cad_layers_list)

    p_cls = sp_clay.add_parser("set", help="Liga/desliga (`--show`/`--hide`), ativa/desativa (`--activate`/`--deactivate`) ou muda o nível atual na janela `Níveis`")
    p_cls.add_argument("--floor", help="Opcional: abre/ativa este pavimento antes (se omitido, atua na janela CAD já aberta)")
    p_cls.add_argument("--window", default="croqui", choices=["croqui", "desenho", "forma"], help="Tipo de janela CAD ao informar --floor (padrão: croqui)")
    p_cls.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_cls.add_argument("--show", action="append", help="Nível(is) a tornar Visível (ex.: CR-Vigas,CR-Lajes)")
    p_cls.add_argument("--hide", action="append", help="Nível(is) a ocultar (Visível=False)")
    p_cls.add_argument("--activate", action="append", help="Nível(is) a marcar como Ativo (selecionável)")
    p_cls.add_argument("--deactivate", action="append", help="Nível(is) a desmarcar como Ativo (visível mas bloqueado)")
    p_cls.add_argument("--current", help="Definir 'Nível atual da janela corrente'")
    p_cls.add_argument("--apply", action="store_true", help="Confirmar alterações em 'Níveis'")
    p_cls.set_defaults(func=cmd_cad_layers_set)

    p_ctl = sp_cad.add_parser("typical-load", help="Cargas Típicas (NBR 6120:2019): listar/criar grupos e aplicar em lote via cpdados")
    sp_ctl = p_ctl.add_subparsers(dest="tl_cmd", required=True)

    p_tll = sp_ctl.add_parser("list", help="Lista grupos cadastrados em Sistema -> Cargas típicas (Lajes, Paredes, etc.)")
    p_tll.add_argument("--category", default="Lajes", help="Aba: Lajes|Patamares|Lances|Rampas|Paredes (padrão: Lajes)")
    p_tll.add_argument("--search", help="Filtro por trecho do nome (ex.: 'Dormitórios', '18cm')")
    p_tll.add_argument("--details", action="store_true", help="Ler também os valores de carga e camadas de revestimento")
    p_tll.add_argument("--limit", type=int, default=40, help="Limite de grupos retornados (padrão: 40)")
    p_tll.set_defaults(func=cmd_cad_typical_load_list)

    p_tlc = sp_ctl.add_parser("create", help="Cadastra um novo grupo em Sistema -> Cargas típicas")
    p_tlc.add_argument("--category", default="Lajes", help="Aba: Lajes|Patamares|Lances|Rampas|Paredes")
    p_tlc.add_argument("--name", required=True, help="Nome do novo grupo de carga típica")
    p_tlc.add_argument("--acidental", type=float, help="Carga acidental (kgf/m²) para Lajes/Patamares/Rampas")
    p_tlc.add_argument("--parede-kgf-m2", type=float, help="Carga direta de parede (kgf/m²) para aba Paredes")
    p_tlc.add_argument("--apply", action="store_true", help="Confirmar e gravar (sem --apply faz dry-run)")
    p_tlc.set_defaults(func=cmd_cad_typical_load_create)

    p_tla = sp_ctl.add_parser("apply", help="Aplica grupo típico no 1º elemento e replica em lote nos demais via cpdados")
    p_tla.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_tla.add_argument("--sublevel", help="Subnível intermediário opcional")
    p_tla.add_argument("--type", required=True, choices=["laje", "viga"], help="Tipo de elemento: laje ou viga (parede)")
    p_tla.add_argument("--group", required=True, help="Nome (ou trecho) do grupo típico (ex.: '008 - Residencial - Dormitórios')")
    p_tla.add_argument("--targets", required=True, help="Lista CSV de elementos alvo (ex.: 'L202,L203,L204')")
    p_tla.add_argument("--apply", action="store_true", help="Aplicar ao vivo (sem --apply faz dry-run)")
    p_tla.set_defaults(func=cmd_cad_typical_load_apply)

    p_cur = sp_cad.add_parser("undo", help="Desfaz (`desfazer`) ou refaz (`refazer`) ações no croqui")
    p_cur.add_argument("--floor", help="Pavimento opcional")
    p_cur.add_argument("--action", default="desfazer", choices=["desfazer", "refazer"])
    p_cur.add_argument("--count", type=int, default=1, help="Quantidade de passos (padrão: 1)")
    p_cur.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cur.set_defaults(func=cmd_cad_undo_redo)

    p_cms = sp_cad.add_parser("measure", help="Mede distância, dx, dy, ângulo e perímetro no croqui (`medir`, somente-leitura!)")
    p_cms.add_argument("--floor", help="Pavimento do croqui")
    p_cms.add_argument("--sublevel", help="Subnível intermediário")
    p_cms.add_argument("--point", action="append", required=True, help="Ponto X,Y (informe 2 ou mais vezes)")
    p_cms.set_defaults(func=cmd_cad_measure)

    p_cdr = sp_cad.add_parser("draw", help="Desenha 2D ou barras (`linha`, `poligonal`, `retangulo`, `circulo`, `arco`, `barra`, `brigida`)")
    p_cdr.add_argument("kind", choices=["linha", "poligonal", "retangulo", "circulo", "arco", "barra", "brigida"])
    p_cdr.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cdr.add_argument("--sublevel", help="Subnível intermediário")
    p_cdr.add_argument("--point", action="append", required=True, help="Ponto X,Y (repetível)")
    p_cdr.add_argument("--radius", type=float, help="Raio em cm (para circulo com 1 ponto)")
    p_cdr.add_argument("--width", type=float, default=0.0, help="Largura em cm (para barra; 0 = bordo livre)")
    p_cdr.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cdr.set_defaults(func=cmd_cad_draw)

    p_ctx = sp_cad.add_parser("text", help="Insere texto no croqui (`texto`)")
    p_ctx.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ctx.add_argument("--sublevel", help="Subnível intermediário")
    p_ctx.add_argument("--text", required=True, help="Conteúdo do texto")
    p_ctx.add_argument("--at", required=True, help="Posição X,Y em cm")
    p_ctx.add_argument("--angle", type=float, default=0.0, help="Ângulo em graus (padrão: 0)")
    p_ctx.add_argument("--align", default="início", choices=["início", "inicio", "centro", "fim"])
    p_ctx.add_argument("--layer", help="Nível/layer opcional (ex.: CR-Indicações)")
    p_ctx.add_argument("--opaque", action="store_true", help="Marcar 'Fundo opaco'")
    p_ctx.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_ctx.set_defaults(func=cmd_cad_text)

    p_cdm = sp_cad.add_parser("dim", help="Insere cotas (`cotahoriz`/`cotavert`/`cotaalin`, linha de cota ou cota para forma)")
    p_cdm.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_cdm.add_argument("--sublevel", help="Subnível intermediário")
    p_cdm.add_argument("--p1", required=True, help="Ponto inicial X,Y")
    p_cdm.add_argument("--p2", required=True, help="Ponto final X,Y")
    p_cdm.add_argument("--pos", required=True, help="Posição da linha de cota X,Y")
    p_cdm.add_argument("--orientation", default="horizontal", choices=["horizontal", "vertical", "alinhada"])
    p_cdm.add_argument("--mode", default="cota", choices=["cota", "linha", "forma"])
    p_cdm.add_argument("--extra", action="append", help="Pontos extras em cadeia X,Y")
    p_cdm.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_cdm.set_defaults(func=cmd_cad_dim)

    p_clt = sp_cad.add_parser("line-tool", help="Ferramentas CAD de linha: `estender`, `ajustar`, `offset`, `cortar`, `unir`")
    p_clt.add_argument("tool", choices=["estender", "ajustar", "offset", "cortar", "unir"])
    p_clt.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_clt.add_argument("--sublevel", help="Subnível intermediário")
    p_clt.add_argument("--ref", required=True, help="Elemento referência / principal X,Y")
    p_clt.add_argument("--target", action="append", help="Elemento(s) alvo X,Y (estender, ajustar, unir)")
    p_clt.add_argument("--side", help="offset: ponto X,Y indicando o lado da cópia")
    p_clt.add_argument("--dist", type=float, help="offset: distância em cm")
    p_clt.add_argument("--p1", help="cortar: primeiro ponto de corte X,Y")
    p_clt.add_argument("--p2", help="cortar: segundo ponto X,Y (omita para dividir em p1)")
    p_clt.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_clt.set_defaults(func=cmd_cad_line_tool)

    p_ctr = sp_cad.add_parser("transform", help="Transformações CAD: `mover`, `copiar`, `rotacionar`, `espelhar`, `alinhoriz`, `alinvert`")
    p_ctr.add_argument("action", choices=["mover", "copiar", "rotacionar", "espelhar", "alinhoriz", "alinvert"])
    p_ctr.add_argument("--floor", required=True, help="Pavimento do croqui")
    p_ctr.add_argument("--sublevel", help="Subnível intermediário")
    p_ctr.add_argument("--coord", action="append", help="Coordenada(s) X,Y do(s) elemento(s) a selecionar")
    p_ctr.add_argument("--name", action="append", help="Nome(s) do(s) elemento(s) a selecionar")
    p_ctr.add_argument("--base", required=True, help="Ponto base / pivô / eixo 1 X,Y")
    p_ctr.add_argument("--to", help="Ponto destino / eixo 2 X,Y (mover, copiar, espelhar)")
    p_ctr.add_argument("--angle", type=float, help="rotacionar: ângulo em graus")
    p_ctr.add_argument("--delete-original", action="store_true", help="espelhar: apagar elementos originais")
    p_ctr.add_argument("--apply", action="store_true", help="Executar no Eberick")
    p_ctr.set_defaults(func=cmd_cad_transform)

    # cmd (native CAD command)
    p_cmd = sub.add_parser("cmd", help="Executa qualquer comando CAD nativo na barra de comandos")
    p_cmd.add_argument("comando", help="Comando nativo (ex: pilar, viga, laje, lance, patamar, no, veriflan)")
    p_cmd.add_argument("--set", action="append", help="Preencher campo no diálogo aberto (CHAVE=VALOR, por ID ou rótulo)")
    p_cmd.add_argument("--tab", help="Selecionar aba antes de preencher o diálogo")
    p_cmd.add_argument("--coord", action="append", help="Coordenada X,Y a enviar após o comando/diálogo (repetível)")
    p_cmd.add_argument("--text", action="append", help="Texto/valor adicional a enviar no prompt (repetível)")
    p_cmd.add_argument("--enter", action="store_true", help="Enviar Enter ao final")
    p_cmd.add_argument("--confirm", action="store_true", help="Confirmar (OK) o diálogo aberto")
    p_cmd.add_argument("--cancel", action="store_true", help="Cancelar/fechar ao final")
    p_cmd.add_argument("--keep-open", action="store_true", help="Não limpar estado anterior antes de enviar")
    p_cmd.set_defaults(func=cmd_run_cad)

    # workflow
    p_wf = sub.add_parser("workflow", help="Executa uma sequência completa definida em arquivo JSON")
    p_wf.add_argument("workflow_json", help="Caminho para arquivo .json de workflow")
    p_wf.set_defaults(func=cmd_workflow)

    # dialog
    p_dlg = sub.add_parser("dialog", help="Inspeciona, preenche ou fecha o diálogo aberto atualmente")
    sp_dlg = p_dlg.add_subparsers(dest="dlg_cmd", required=True)
    p_di = sp_dlg.add_parser("inspect", help="Extrai controles do diálogo aberto")
    p_di.add_argument("--all-tabs", action="store_true", help="Percorre todas as abas internas do diálogo")
    p_di.set_defaults(func=cmd_dialog_inspect)
    p_df = sp_dlg.add_parser("fill", help="Preenche campos no diálogo aberto")
    p_df.add_argument("--set", action="append", required=True, help="CHAVE=VALOR (por DlgCtrlID ou rótulo)")
    p_df.add_argument("--tab", help="Aba interna a selecionar antes de preencher")
    p_df.add_argument("--confirm", action="store_true", help="Clicar em OK após preencher")
    p_df.add_argument("--cancel", action="store_true", help="Fechar via Cancelar após preencher")
    p_df.set_defaults(func=cmd_dialog_fill)
    sp_dlg.add_parser("cancel", help="Fecha diálogos abertos e cancela o comando CAD ativo").set_defaults(func=cmd_dialog_cancel)

    # config
    p_cfg = sub.add_parser("config", help="Lê, altera ou audita Configurações (camada semântica JSON, subdiálogos de Bitolas e conferência NBR 6118)")
    sp_cfg = p_cfg.add_subparsers(dest="cfg_cmd", required=True)

    p_clst = sp_cfg.add_parser("list", help="[Offline] Lista todas as 41 janelas de configuração e seus aliases curtos (materiais, vento, analise, els...)")
    p_clst.set_defaults(func=cmd_config_list)

    p_crd = sp_cfg.add_parser("read", help="Lê uma janela de configuração em JSON semântico hierárquico (100% read-only; suporta subdiálogos como Bitolas)")
    p_crd.add_argument("target", help="Alias curto (materiais, analise, acoes, vento, els, dimensionamento, detalhamento, incendio, sismo) OU Grupo (Projeto|Desenho|Sistema)")
    p_crd.add_argument("item", nargs="?", default=None, help="Nome da janela (obrigatório apenas se target for o Grupo)")
    p_crd.add_argument("--tab", help="Ler apenas uma aba específica (ex.: Vigas, Lajes, Combinações)")
    p_crd.add_argument("--all-tabs", action="store_true", help="Ler todas as abas internas da janela")
    p_crd.add_argument("--include-subdialogs", action="store_true", help="Entrar nos subdiálogos (ex.: Bitolas de todos os elementos, Etapas, Fluência, Barras, Detalhes)")
    p_crd.add_argument("--subdialog", help="Ler apenas um subdiálogo específico (ex.: bitolas_vigas, fluencia, etapas, barras, detalhes)")
    p_crd.add_argument("--path", help="Filtrar retorno para um ramo pontuado específico (infere subdiálogo automaticamente! Ex.: elementos.vigas.bitolas ou barras)")
    p_crd.add_argument("--out-json", help="Salvar JSON semântico em arquivo")
    p_crd.set_defaults(func=cmd_config_read)

    p_cwr = sp_cfg.add_parser("write", help="Altera configurações via caminhos semânticos pontuados (ex.: elementos.vigas.concreto=C-25; dry-run sem --apply)")
    p_cwr.add_argument("target", help="Alias curto (ex.: materiais, vento, analise, els) OU Grupo")
    p_cwr.add_argument("item", nargs="?", default=None, help="Nome da janela (se target for Grupo)")
    p_cwr.add_argument("--set", action="append", help="caminho.campo=VALOR (repetível, ex.: --set aplicacao.escopo='Projeto inteiro' --set elementos.vigas.concreto=C-25 --set elementos.vigas.bitolas.longitudinais_mm=8.0,10.0,12.5,16.0)")
    p_cwr.add_argument("--tab", help="Aba interna opcional")
    p_cwr.add_argument("--subdialog", help="Subdiálogo opcional (para janelas genéricas)")
    p_cwr.add_argument("--fix-norm-warnings", action="store_true", help="Em Materiais: acionar 'Detalhes... -> Corrigir' para ajustar avisos normativos automaticamente")
    p_cwr.add_argument("--apply", action="store_true", help="Salvar com OK (sem --apply faz dry-run e cancela)")
    p_cwr.set_defaults(func=cmd_config_write)

    p_cau = sp_cfg.add_parser("audit", help="Auditoria normativa completa (100% read-only): lê configurações de Projeto e verifica NBR 6118:2023 / NBR 6123")
    p_cau.add_argument("--section", action="append", help="Seção(ões) a auditar (CSV ou repetível; padrão: materiais,analise,acoes,vento,els)")
    p_cau.add_argument("--no-subdialogs", action="store_true", help="Não entrar nos subdiálogos (leitura mais rápida)")
    p_cau.add_argument("--out-md", help="Salvar relatório Markdown da auditoria")
    p_cau.add_argument("--out-json", help="Salvar snapshot semântico + achados em JSON")
    p_cau.set_defaults(func=cmd_config_audit)

    p_cg = sp_cfg.add_parser("get", help="[Avançado] Lê controles Win32 crus de uma janela de configuração e fecha com Cancelar")
    p_cg.add_argument("grupo", help="Projeto | Desenho | Sistema | Analise")
    p_cg.add_argument("item", help="Nome (ou trecho) do item (ex: Vento, Dimensionamento, Análise, Materiais, Processar)")
    p_cg.add_argument("--tab", help="Ler apenas uma aba específica (ex: Vigas, Lajes, Combinações)")
    p_cg.add_argument("--all-tabs", action="store_true", help="Ler todas as abas do diálogo")
    p_cg.set_defaults(func=cmd_config_get)

    p_cs = sp_cfg.add_parser("set", help="[Avançado] Edita campos por DlgCtrlID ou rótulo cru (dry-run por padrão; use --apply para salvar)")
    p_cs.add_argument("grupo", help="Projeto | Desenho | Sistema | Analise")
    p_cs.add_argument("item", help="Nome do item de configuração")
    p_cs.add_argument("--tab", help="Aba interna (se aplicável)")
    p_cs.add_argument("--set", action="append", required=True, help="CHAVE=VALOR (por DlgCtrlID ou rótulo)")
    p_cs.add_argument("--apply", action="store_true", help="Confirmar com OK (sem --apply faz dry-run e cancela)")
    p_cs.set_defaults(func=cmd_config_set)

    # schema (offline!)
    p_sch = sub.add_parser("schema", help="Consulta OFFLINE aos 9.764 controles e 290 comandos mapeados")
    sp_sch = p_sch.add_subparsers(dest="sch_cmd", required=True)
    p_ss = sp_sch.add_parser("search", help="Busca por palavra-chave em comandos CAD e configurações")
    p_ss.add_argument("query", help="Termo de busca (ex: escada, pilar, vento, estribo, renumerar)")
    p_ss.set_defaults(func=cmd_schema_search)
    p_sh = sp_sch.add_parser("show", help="Mostra DlgCtrlIDs, rótulos e opções de ComboBox de um comando ou configuração")
    p_sh.add_argument("target", help="Comando nativo (ex: lance, pilar, viga) ou configuração (ex: Dimensionamento, Vento)")
    p_sh.add_argument("--tab", help="Filtrar por aba específica")
    p_sh.set_defaults(func=cmd_schema_show)

    return p


def _preprocess_negative_coords(argv):
    """Permite passar coordenadas/números negativos sem '=' após flags (ex.: --coord -132.5,-42.5)."""
    import re as _re
    out = []
    i = 0
    neg_val = _re.compile(r"^-\d+(\.\d+)?(,-?\d+(\.\d+)?)*$")
    while i < len(argv):
        tok = argv[i]
        if tok.startswith("--") and "=" not in tok and (i + 1) < len(argv) and neg_val.match(argv[i + 1]):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
        else:
            out.append(tok)
            i += 1
    return out


def main():
    parser = build_parser()
    argv = _preprocess_negative_coords(sys.argv[1:])
    if argv and argv[0].lower() == "help":
        argv = argv[1:] + ["--help"]
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": type(e).__name__, "message": str(e)}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERRO] {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
