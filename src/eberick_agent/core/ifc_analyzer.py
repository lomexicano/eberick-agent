# -*- coding: utf-8 -*-
"""
core/ifc_analyzer.py - Extração completa de informações estruturais e plantas 2D
de arquivos .ifc (IFC2X3 / IFC4 — Archicad, Revit, Eberick, etc.) via IfcOpenShell + ezdxf.

Todas as coordenadas e dimensões lineares retornadas em JSON/dict são padronizadas em
CENTÍMETROS (cm) — mesma unidade nativa do AltoQi Eberick e dos arquivos .CRQ — com
valores auxiliares em metros (m) e m² quando conveniente.
"""
import collections
import math
import os
import re
import numpy as np
import ifcopenshell
import ifcopenshell.geom as ifc_geom
import ifcopenshell.util.element as ifc_el
import ifcopenshell.util.placement as ifc_place
import ifcopenshell.util.unit as ifc_unit


# ---------------------------------------------------------------------------
# Helpers geométricos (transformações 2D/3D, extração de perfis e contornos)
# ---------------------------------------------------------------------------

def _round(v, nd=2):
    if v is None:
        return None
    try:
        val = float(v)
        if math.isnan(val) or math.isinf(val):
            return None
        return round(val, nd)
    except Exception:
        return None


def _to_cm(val, to_cm_factor):
    if val is None:
        return None
    try:
        return float(val) * to_cm_factor
    except Exception:
        return None


def _mat4_apply(mat, pt):
    """Apply 4x4 homogeneous matrix to 2D or 3D point."""
    x = float(pt[0])
    y = float(pt[1])
    z = float(pt[2]) if len(pt) > 2 else 0.0
    v = mat @ np.array([x, y, z, 1.0], dtype=float)
    return (float(v[0]), float(v[1]), float(v[2]))


def _axis2_placement_matrix(placement):
    """Convert IfcAxis2Placement3D or IfcAxis2Placement2D to 4x4 numpy matrix (in IFC file units)."""
    if placement is None:
        return np.eye(4, dtype=float)
    if placement.is_a("IfcAxis2Placement3D"):
        return ifc_place.get_axis2placement(placement)
    if placement.is_a("IfcAxis2Placement2D"):
        loc = placement.Location.Coordinates
        ox, oy = float(loc[0]), float(loc[1])
        if placement.RefDirection:
            rx, ry = float(placement.RefDirection.DirectionRatios[0]), float(placement.RefDirection.DirectionRatios[1])
            n = math.hypot(rx, ry) or 1.0
            rx, ry = rx / n, ry / n
        else:
            rx, ry = 1.0, 0.0
        m = np.eye(4, dtype=float)
        m[0, 0], m[0, 1], m[0, 3] = rx, -ry, ox
        m[1, 0], m[1, 1], m[1, 3] = ry, rx, oy
        return m
    return np.eye(4, dtype=float)


def _extract_curve_pts_2d(curve):
    """Extract ordered 2D points [(x, y), ...] from an IFC curve (Polyline, IndexedPolyCurve, CompositeCurve, TrimmedCurve)."""
    if curve is None:
        return []
    if curve.is_a("IfcPolyline"):
        return [(float(p.Coordinates[0]), float(p.Coordinates[1])) for p in (curve.Points or [])]
    if curve.is_a("IfcIndexedPolyCurve"):
        pts_list = curve.Points.CoordList
        if not curve.Segments:
            return [(float(p[0]), float(p[1])) for p in pts_list]
        out = []
        for seg in curve.Segments:
            idxs = seg.wrappedValue
            for i in idxs:
                p = pts_list[i - 1]
                pt = (float(p[0]), float(p[1]))
                if not out or math.hypot(pt[0] - out[-1][0], pt[1] - out[-1][1]) > 1e-6:
                    out.append(pt)
        return out
    if curve.is_a("IfcCompositeCurve"):
        out = []
        for seg in (curve.Segments or []):
            sub = _extract_curve_pts_2d(seg.ParentCurve)
            if seg.SameSense is False:
                sub = list(reversed(sub))
            for pt in sub:
                if not out or math.hypot(pt[0] - out[-1][0], pt[1] - out[-1][1]) > 1e-6:
                    out.append(pt)
        return out
    if curve.is_a("IfcTrimmedCurve"):
        basis = curve.BasisCurve
        if basis and basis.is_a("IfcLine"):
            # Try Trim1 / Trim2 cartesian points
            pts = []
            for tr in (curve.Trim1, curve.Trim2):
                for item in (tr or []):
                    if hasattr(item, "is_a") and item.is_a("IfcCartesianPoint"):
                        pts.append((float(item.Coordinates[0]), float(item.Coordinates[1])))
            if len(pts) == 2:
                return pts
        if basis and basis.is_a("IfcCircle"):
            # Approximate circle arc with 16 segments
            m = _axis2_placement_matrix(basis.Position)
            r = float(basis.Radius)
            # Extract parameter angles if available
            angs = []
            for tr in (curve.Trim1, curve.Trim2):
                for item in (tr or []):
                    if hasattr(item, "is_a") and item.is_a("IfcParameterValue"):
                        angs.append(float(item.wrappedValue))
                    elif hasattr(item, "is_a") and item.is_a("IfcCartesianPoint"):
                        p = (float(item.Coordinates[0]) - m[0, 3], float(item.Coordinates[1]) - m[1, 3])
                        angs.append(math.degrees(math.atan2(p[1], p[0])))
            if len(angs) == 2:
                a1, a2 = math.radians(angs[0]), math.radians(angs[1])
                if curve.SenseAgreement is False:
                    if a2 > a1:
                        a2 -= 2 * math.pi
                else:
                    if a2 < a1:
                        a2 += 2 * math.pi
                out = []
                for k in range(13):
                    a = a1 + (a2 - a1) * (k / 12.0)
                    px, py, _ = _mat4_apply(m, (r * math.cos(a), r * math.sin(a), 0.0))
                    out.append((px, py))
                return out
    return []


def _extract_profile_loops_2d(profile):
    """
    Extract (outer_loop, inner_holes) from an IfcProfileDef in profile local 2D coords.
    Each loop is [(x, y), ...] (closed).
    """
    if profile is None:
        return [], []
    if profile.is_a("IfcRectangleProfileDef"):
        hx = float(profile.XDim) / 2.0
        hy = float(profile.YDim) / 2.0
        m = _axis2_placement_matrix(profile.Position)
        raw = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy), (-hx, -hy)]
        outer = [(_mat4_apply(m, p)[0], _mat4_apply(m, p)[1]) for p in raw]
        return outer, []
    if profile.is_a("IfcCircleProfileDef"):
        r = float(profile.Radius)
        m = _axis2_placement_matrix(profile.Position)
        outer = []
        for k in range(25):
            a = 2 * math.pi * k / 24.0
            p = _mat4_apply(m, (r * math.cos(a), r * math.sin(a), 0.0))
            outer.append((p[0], p[1]))
        return outer, []
    if profile.is_a("IfcArbitraryProfileDefWithVoids"):
        outer = _extract_curve_pts_2d(profile.OuterCurve)
        holes = [_extract_curve_pts_2d(c) for c in (profile.InnerCurves or [])]
        holes = [h for h in holes if len(h) >= 3]
        return outer, holes
    if profile.is_a("IfcArbitraryClosedProfileDef"):
        outer = _extract_curve_pts_2d(profile.OuterCurve)
        return outer, []
    return [], []


def _close_loop(pts):
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 1e-4:
        return list(pts) + [pts[0]]
    return list(pts)


def _polygon_area_2d(pts):
    if len(pts) < 3:
        return 0.0
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return abs(a) * 0.5


def _extract_swept_footprint(el, to_cm):
    """
    Fast analytic extraction of 2D footprint loops (outer, holes) and extrusion depth
    for elements represented by IfcExtrudedAreaSolid (walls, slabs, columns, etc.).
    Returns dict or None.
    """
    rep = getattr(el, "Representation", None)
    if not rep:
        return None
    obj_mat = ifc_place.get_local_placement(el.ObjectPlacement) if getattr(el, "ObjectPlacement", None) else np.eye(4)

    def _walk_items(items):
        for it in (items or []):
            if it.is_a("IfcExtrudedAreaSolid"):
                yield it
            elif it.is_a("IfcBooleanClippingResult") or it.is_a("IfcBooleanResult"):
                yield from _walk_items([it.FirstOperand])
            elif it.is_a("IfcMappedItem"):
                src = it.MappingSource
                if src and src.MappedRepresentation:
                    yield from _walk_items(src.MappedRepresentation.Items)

    for r in (rep.Representations or []):
        if r.RepresentationIdentifier not in ("Body", "FootPrint", None):
            continue
        for solid in _walk_items(r.Items):
            # Check extrusion direction is mostly vertical (|dz| > 0.7) for 2D plan footprint
            ed = solid.ExtrudedDirection.DirectionRatios
            pos_mat = _axis2_placement_matrix(solid.Position)
            full_mat = obj_mat @ pos_mat
            # World extrusion direction
            w_dir = full_mat[:3, :3] @ np.array([float(ed[0]), float(ed[1]), float(ed[2])])
            w_norm = float(np.linalg.norm(w_dir)) or 1.0
            w_dir = w_dir / w_norm
            if abs(w_dir[2]) < 0.7:
                continue  # horizontal extrusion (e.g. beam), let geom fallback handle
            outer_loc, holes_loc = _extract_profile_loops_2d(solid.SweptArea)
            if len(outer_loc) < 3:
                continue
            outer_w = []
            z_vals = []
            for p in outer_loc:
                wx, wy, wz = _mat4_apply(full_mat, (p[0], p[1], 0.0))
                outer_w.append((_round(wx * to_cm), _round(wy * to_cm)))
                z_vals.append(wz * to_cm)
            holes_w = []
            for h in holes_loc:
                hw = []
                for p in h:
                    wx, wy, _ = _mat4_apply(full_mat, (p[0], p[1], 0.0))
                    hw.append((_round(wx * to_cm), _round(wy * to_cm)))
                holes_w.append(_close_loop(hw))
            depth_cm = float(solid.Depth) * to_cm * (1.0 if w_dir[2] >= 0 else -1.0)
            z0 = float(np.mean(z_vals))
            z1 = z0 + depth_cm
            return {
                "outer": _close_loop(outer_w),
                "holes": holes_w,
                "z_min_cm": _round(min(z0, z1)),
                "z_max_cm": _round(max(z0, z1)),
                "depth_cm": _round(abs(depth_cm)),
            }
    return None


def _extract_wall_axis(el, to_cm):
    """Extract exact wall centerline [(x1, y1), (x2, y2), ...] in cm from 'Axis' representation."""
    rep = getattr(el, "Representation", None)
    if not rep:
        return None
    obj_mat = ifc_place.get_local_placement(el.ObjectPlacement) if getattr(el, "ObjectPlacement", None) else np.eye(4)
    for r in (rep.Representations or []):
        if r.RepresentationIdentifier == "Axis":
            for it in (r.Items or []):
                pts = _extract_curve_pts_2d(it)
                if len(pts) >= 2:
                    out = []
                    for p in pts:
                        wx, wy, _ = _mat4_apply(obj_mat, (p[0], p[1], 0.0))
                        out.append((_round(wx * to_cm), _round(wy * to_cm)))
                    return out
    return None


def _extract_geom_footprint_loops(el, geom_settings):
    """
    Universal 3D->2D footprint extractor using ifcopenshell.geom (works for Brep, CSG,
    horizontal beams, complex stairs, etc.).
    Note: ifcopenshell.geom ALWAYS outputs vertices in METERS! Multiply by 100 for cm.
    Returns dict {outer, holes, bbox_cm, z_min_cm, z_max_cm} or None.
    """
    try:
        sh = ifc_geom.create_shape(geom_settings, el)
        verts = np.array(sh.geometry.verts, dtype=float).reshape(-1, 3) * 100.0  # m -> cm
        faces = np.array(sh.geometry.faces, dtype=int).reshape(-1, 3)
        if len(verts) == 0:
            return None
    except Exception:
        return None

    mn = verts.min(axis=0)
    mx = verts.max(axis=0)
    bbox = {
        "x_min": _round(mn[0]), "y_min": _round(mn[1]), "z_min": _round(mn[2]),
        "x_max": _round(mx[0]), "y_max": _round(mx[1]), "z_max": _round(mx[2]),
    }

    # Try extracting exact horizontal bottom/top face boundary edges
    loops = []
    if len(faces) > 0:
        v0 = verts[faces[:, 0]]
        v1 = verts[faces[:, 1]]
        v2 = verts[faces[:, 2]]
        normals = np.cross(v1 - v0, v2 - v0)
        nlen = np.linalg.norm(normals, axis=1)
        valid = nlen > 1e-6
        nz = np.zeros(len(faces))
        nz[valid] = normals[valid, 2] / nlen[valid]

        # Pick largest horizontal plane (top or bottom)
        horiz_mask = np.abs(nz) > 0.95
        if np.any(horiz_mask):
            h_faces = faces[horiz_mask]
            # Cluster by mean Z (rounded to 1 cm) and pick the plane with largest total area
            plane_areas = collections.defaultdict(float)
            plane_faces = collections.defaultdict(list)
            for fi, ftri in zip(np.where(horiz_mask)[0], h_faces):
                zm = round(float(verts[ftri, 2].mean()), 0)
                area = float(nlen[fi]) * 0.5
                plane_areas[zm] += area
                plane_faces[zm].append(ftri)
            best_z = max(plane_areas, key=plane_areas.get)
            # Boundary edges appear exactly once (ignoring orientation)
            edge_count = collections.Counter()
            directed_edges = {}
            def _qpt(idx):
                return (round(float(verts[idx, 0]), 1), round(float(verts[idx, 1]), 1))
            for a, b, c in plane_faces[best_z]:
                pa, pb, pc = _qpt(a), _qpt(b), _qpt(c)
                for u, v in ((pa, pb), (pb, pc), (pc, pa)):
                    if u == v:
                        continue
                    key = (u, v) if u < v else (v, u)
                    edge_count[key] += 1
                    directed_edges[key] = (u, v)
            b_edges = [directed_edges[k] for k, cnt in edge_count.items() if cnt == 1]
            # Stitch boundary edges into closed loops
            adj = collections.defaultdict(list)
            for u, v in b_edges:
                adj[u].append(v)
                adj[v].append(u)
            visited_edges = set()
            for start in list(adj.keys()):
                for nxt in adj[start]:
                    ek = (start, nxt) if start < nxt else (nxt, start)
                    if ek in visited_edges:
                        continue
                    loop = [start]
                    cur, prev = nxt, start
                    visited_edges.add(ek)
                    guard = 0
                    while cur != start and guard < 2000:
                        guard += 1
                        loop.append(cur)
                        cands = [w for w in adj[cur] if w != prev]
                        chosen = None
                        for w in cands:
                            ek2 = (cur, w) if cur < w else (w, cur)
                            if ek2 not in visited_edges:
                                chosen = w
                                visited_edges.add(ek2)
                                break
                        if chosen is None:
                            break
                        prev, cur = cur, chosen
                    if len(loop) >= 3:
                        loops.append(_close_loop(loop))

    if loops:
        loops.sort(key=_polygon_area_2d, reverse=True)
        outer = loops[0]
        holes = loops[1:]
    else:
        # Fallback: 2D bounding box rectangle
        outer = [
            (_round(mn[0]), _round(mn[1])),
            (_round(mx[0]), _round(mn[1])),
            (_round(mx[0]), _round(mx[1])),
            (_round(mn[0]), _round(mx[1])),
            (_round(mn[0]), _round(mn[1])),
        ]
        holes = []

    return {
        "outer": outer,
        "holes": holes,
        "bbox_cm": bbox,
        "z_min_cm": _round(mn[2]),
        "z_max_cm": _round(mx[2]),
    }


def _extract_materials_and_mass(el, psets):
    """Extract material layer names, thicknesses (cm), and total mass (kg) if available."""
    layers = []
    total_mass_kg = 0.0

    # 1. Archicad / IFC Component Quantities (very rich: exact thickness + mass per layer!)
    cq = psets.get("Component Quantities")
    if isinstance(cq, dict):
        for comp_name, comp_val in cq.items():
            if comp_name == "id" or not isinstance(comp_val, dict):
                continue
            props = comp_val.get("properties", {})
            mass = props.get("Massa") or props.get("Mass")
            thick = props.get("Espessura do Componente") or props.get("Thickness")
            if isinstance(mass, (int, float)):
                total_mass_kg += float(mass)
            layers.append({
                "name": comp_name,
                "thickness_raw": _round(thick, 2) if isinstance(thick, (int, float)) else None,
                "mass_kg": _round(mass, 1) if isinstance(mass, (int, float)) else None,
            })

    # 2. Standard IFC IfcMaterialLayerSet / IfcMaterial
    if not layers:
        mat = ifc_el.get_material(el)
        if mat:
            if mat.is_a("IfcMaterialLayerSetUsage") and mat.ForLayerSet:
                for ml in (mat.ForLayerSet.MaterialLayers or []):
                    layers.append({
                        "name": ml.Material.Name if ml.Material else "?",
                        "thickness_raw": _round(ml.LayerThickness, 2),
                        "mass_kg": None,
                    })
            elif mat.is_a("IfcMaterialLayerSet"):
                for ml in (mat.MaterialLayers or []):
                    layers.append({
                        "name": ml.Material.Name if ml.Material else "?",
                        "thickness_raw": _round(ml.LayerThickness, 2),
                        "mass_kg": None,
                    })
            elif mat.is_a("IfcMaterial"):
                layers.append({"name": mat.Name, "thickness_raw": None, "mass_kg": None})

    return layers, (_round(total_mass_kg, 1) if total_mass_kg > 0 else None)


# ---------------------------------------------------------------------------
# Classe Principal: IFCAnalyzer
# ---------------------------------------------------------------------------

class IFCAnalyzer:
    """Analisador de modelos .ifc voltado para engenharia estrutural / AltoQi Eberick."""

    def __init__(self, ifc_path):
        self.ifc_path = os.path.abspath(ifc_path)
        if not os.path.exists(self.ifc_path):
            raise FileNotFoundError(f"Arquivo IFC não encontrado: {self.ifc_path}")
        self.model = ifcopenshell.open(self.ifc_path)
        self.unit_to_m = float(ifc_unit.calculate_unit_scale(self.model))
        self.unit_to_cm = self.unit_to_m * 100.0
        self._geom_settings = ifc_geom.settings()
        self._geom_settings.set(self._geom_settings.USE_WORLD_COORDS, True)
        self._geom_settings.set(self._geom_settings.DISABLE_OPENING_SUBTRACTIONS, True)

    # ------------------------------------------------------------------
    # 1. Resumo Geral & Pavimentos
    # ------------------------------------------------------------------

    def get_storeys(self):
        """Retorna lista ordenada de pavimentos (IfcBuildingStorey) com níveis em m e cm e pé-direito."""
        raw = sorted(self.model.by_type("IfcBuildingStorey"), key=lambda s: float(s.Elevation or 0.0))
        out = []
        for idx, s in enumerate(raw):
            elev_m = float(s.Elevation or 0.0) * self.unit_to_m
            elev_cm = elev_m * 100.0
            elems = ifc_el.get_decomposition(s)
            counts = collections.Counter(e.is_a() for e in elems)
            walls_n = counts.get("IfcWall", 0) + counts.get("IfcWallStandardCase", 0)
            slabs_n = counts.get("IfcSlab", 0)
            beams_n = counts.get("IfcBeam", 0)
            cols_n = counts.get("IfcColumn", 0)
            doors_n = counts.get("IfcDoor", 0)
            wins_n = counts.get("IfcWindow", 0)
            stairs_n = counts.get("IfcStair", 0) + counts.get("IfcStairFlight", 0)
            spaces_n = counts.get("IfcSpace", 0)
            out.append({
                "index": idx,
                "name": s.Name or f"Pavimento {idx + 1}",
                "global_id": s.GlobalId,
                "elevation_m": _round(elev_m, 3),
                "elevation_cm": _round(elev_cm, 1),
                "height_to_next_cm": None,
                "total_elements": len(elems),
                "counts": {
                    "walls": walls_n,
                    "slabs": slabs_n,
                    "beams": beams_n,
                    "columns": cols_n,
                    "doors": doors_n,
                    "windows": wins_n,
                    "stairs": stairs_n,
                    "spaces": spaces_n,
                },
            })
        # Compute floor-to-floor heights (distance to next strictly higher storey)
        for i in range(len(out)):
            cur_z = out[i]["elevation_cm"]
            for j in range(i + 1, len(out)):
                dz = out[j]["elevation_cm"] - cur_z
                if dz > 1.0:
                    out[i]["height_to_next_cm"] = _round(dz, 1)
                    break
        return out

    def inspect_summary(self):
        """Resumo completo do arquivo IFC (schema, unidades, projeto, pavimentos, contagem de classes)."""
        projs = self.model.by_type("IfcProject")
        bldgs = self.model.by_type("IfcBuilding")
        all_types = collections.Counter(e.is_a() for e in self.model.by_type("IfcProduct"))
        unit_name = "mm" if abs(self.unit_to_m - 0.001) < 1e-6 else ("cm" if abs(self.unit_to_m - 0.01) < 1e-6 else "m")
        return {
            "file": self.ifc_path,
            "file_size_mb": _round(os.path.getsize(self.ifc_path) / (1024 * 1024), 2),
            "schema": self.model.schema,
            "length_unit": unit_name,
            "unit_to_cm": self.unit_to_cm,
            "project": projs[0].Name if projs else None,
            "building": bldgs[0].Name if bldgs else None,
            "storeys": self.get_storeys(),
            "element_counts": dict(all_types.most_common(30)),
        }

    def _match_storey(self, el, storey_filter):
        st = ifc_el.get_container(el)
        st_name = st.Name if st else None
        if not storey_filter:
            return True, st_name, (float(st.Elevation or 0.0) * self.unit_to_cm if st else 0.0)
        if st_name and storey_filter.strip().lower() in st_name.strip().lower():
            return True, st_name, float(st.Elevation or 0.0) * self.unit_to_cm
        return False, st_name, 0.0

    # ------------------------------------------------------------------
    # 2. Extração de Elementos (Paredes, Lajes, Aberturas, Vigas, Pilares, Escadas, Ambientes)
    # ------------------------------------------------------------------

    def extract_walls(self, storey=None, min_thickness_cm=0.0):
        """Extrai paredes (IfcWall + IfcWallStandardCase) com eixo, contorno 2D, espessura, altura, aberturas e materiais."""
        results = []
        for w in self.model.by_type("IfcWall"):
            ok, st_name, st_z_cm = self._match_storey(w, storey)
            if not ok:
                continue
            psets = ifc_el.get_psets(w)
            bq = psets.get("BaseQuantities", {}) or psets.get("Qto_WallBaseQuantities", {})
            wc = psets.get("Pset_WallCommon", {})

            thick_cm = _to_cm(bq.get("Width"), self.unit_to_cm)
            length_cm = _to_cm(bq.get("Length"), self.unit_to_cm)
            height_cm = _to_cm(bq.get("Height"), self.unit_to_cm)
            gross_area_m2 = bq.get("GrossSideArea")
            net_area_m2 = bq.get("NetSideArea")

            axis = _extract_wall_axis(w, self.unit_to_cm)
            fp = _extract_swept_footprint(w, self.unit_to_cm)
            if fp is None:
                fp = _extract_geom_footprint_loops(w, self._geom_settings)

            outer = fp["outer"] if fp else []
            z_min_cm = fp.get("z_min_cm") if fp else None
            z_max_cm = fp.get("z_max_cm") if fp else None

            # Infer missing dimensions from geometry
            if height_cm is None and z_min_cm is not None and z_max_cm is not None:
                height_cm = abs(z_max_cm - z_min_cm)
            if axis and len(axis) >= 2 and length_cm is None:
                length_cm = sum(
                    math.hypot(axis[i + 1][0] - axis[i][0], axis[i + 1][1] - axis[i][1])
                    for i in range(len(axis) - 1)
                )
            if not axis and len(outer) >= 4:
                # Approximate axis from oriented/bbox longest span of outer polygon
                xs = [p[0] for p in outer]
                ys = [p[1] for p in outer]
                dx, dy = max(xs) - min(xs), max(ys) - min(ys)
                if dx >= dy:
                    ym = _round((min(ys) + max(ys)) / 2.0)
                    axis = [(_round(min(xs)), ym), (_round(max(xs)), ym)]
                    if thick_cm is None:
                        thick_cm = dy
                    if length_cm is None:
                        length_cm = dx
                else:
                    xm = _round((min(xs) + max(xs)) / 2.0)
                    axis = [(xm, _round(min(ys))), (xm, _round(max(ys)))]
                    if thick_cm is None:
                        thick_cm = dx
                    if length_cm is None:
                        length_cm = dy

            if min_thickness_cm > 0 and (thick_cm is None or thick_cm < min_thickness_cm):
                continue

            # Angle of primary axis segment
            angle_deg = None
            if axis and len(axis) >= 2:
                angle_deg = _round(math.degrees(math.atan2(axis[-1][1] - axis[0][1], axis[-1][0] - axis[0][0])), 1)

            # Hosted openings (doors & windows)
            openings = []
            for rel in getattr(w, "HasOpenings", []) or []:
                op = rel.RelatedOpeningElement
                if not op:
                    continue
                op_q = ifc_el.get_psets(op, qtos_only=True)
                op_bq = op_q.get("BaseQuantities", {}) or op_q.get("Qto_OpeningElementBaseQuantities", {})
                op_fp = _extract_swept_footprint(op, self.unit_to_cm) or _extract_geom_footprint_loops(op, self._geom_settings)
                op_w = _to_cm(op_bq.get("Width"), self.unit_to_cm)
                op_h = _to_cm(op_bq.get("Height"), self.unit_to_cm)
                op_z0 = op_fp.get("z_min_cm") if op_fp else None
                op_z1 = op_fp.get("z_max_cm") if op_fp else None
                if op_h is None and op_z0 is not None and op_z1 is not None:
                    op_h = abs(op_z1 - op_z0)

                fill_kind = "opening"
                fill_name = op.Name
                for frel in getattr(op, "HasFillings", []) or []:
                    fel = frel.RelatedBuildingElement
                    if fel:
                        fill_kind = "door" if fel.is_a("IfcDoor") else ("window" if fel.is_a("IfcWindow") else fel.is_a())
                        fill_name = fel.Name or op.Name
                        if op_w is None and getattr(fel, "OverallWidth", None):
                            op_w = _to_cm(fel.OverallWidth, self.unit_to_cm)
                        if op_h is None and getattr(fel, "OverallHeight", None):
                            op_h = _to_cm(fel.OverallHeight, self.unit_to_cm)
                        break

                openings.append({
                    "kind": fill_kind,
                    "name": fill_name,
                    "width_cm": _round(op_w, 1),
                    "height_cm": _round(op_h, 1),
                    "sill_cm": _round(op_z0 - st_z_cm, 1) if op_z0 is not None else None,
                    "z_min_cm": op_z0,
                    "z_max_cm": op_z1,
                    "footprint_cm": op_fp["outer"] if op_fp else [],
                })

            layers, mass_kg = _extract_materials_and_mass(w, psets)
            # Linear load estimate (kgf/m) from IFC net mass when available
            lin_load = None
            if mass_kg and length_cm and length_cm > 1.0:
                lin_load = _round(mass_kg / (length_cm / 100.0), 1)

            results.append({
                "ifc_class": w.is_a(),
                "global_id": w.GlobalId,
                "name": w.Name,
                "storey": st_name,
                "thickness_cm": _round(thick_cm, 1),
                "length_cm": _round(length_cm, 1),
                "height_cm": _round(height_cm, 1),
                "angle_deg": angle_deg,
                "z_min_cm": z_min_cm,
                "z_max_cm": z_max_cm,
                "gross_area_m2": _round(gross_area_m2, 2),
                "net_area_m2": _round(net_area_m2, 2),
                "load_bearing": wc.get("LoadBearing"),
                "is_external": wc.get("IsExternal"),
                "axis_cm": axis,
                "footprint_cm": outer,
                "openings": openings,
                "materials": layers,
                "mass_kg": mass_kg,
                "ifc_linear_load_kgf_m": lin_load,
            })
        return results

    def extract_slabs(self, storey=None):
        """Extrai lajes (IfcSlab) com contorno externo 2D, furos (voids), espessura, elevação e área."""
        results = []
        for s in self.model.by_type("IfcSlab"):
            ok, st_name, _ = self._match_storey(s, storey)
            if not ok:
                continue
            psets = ifc_el.get_psets(s)
            bq = psets.get("BaseQuantities", {}) or psets.get("Qto_SlabBaseQuantities", {})
            sc = psets.get("Pset_SlabCommon", {})

            thick_cm = _to_cm(bq.get("Width") or bq.get("Depth"), self.unit_to_cm)
            gross_area = bq.get("GrossArea")
            net_area = bq.get("NetArea")

            fp = _extract_swept_footprint(s, self.unit_to_cm)
            if fp is None:
                fp = _extract_geom_footprint_loops(s, self._geom_settings)

            outer = fp["outer"] if fp else []
            holes = fp.get("holes", []) if fp else []
            z_min_cm = fp.get("z_min_cm") if fp else None
            z_max_cm = fp.get("z_max_cm") if fp else None
            if thick_cm is None and z_min_cm is not None and z_max_cm is not None:
                thick_cm = abs(z_max_cm - z_min_cm)
            if gross_area is None and len(outer) >= 3:
                gross_area = _polygon_area_2d(outer) / 10000.0  # cm² -> m²

            layers, mass_kg = _extract_materials_and_mass(s, psets)
            results.append({
                "ifc_class": s.is_a(),
                "global_id": s.GlobalId,
                "name": s.Name,
                "predefined_type": s.PredefinedType,
                "storey": st_name,
                "thickness_cm": _round(thick_cm, 1),
                "gross_area_m2": _round(gross_area, 2),
                "net_area_m2": _round(net_area, 2),
                "z_min_cm": z_min_cm,
                "z_max_cm": z_max_cm,
                "load_bearing": sc.get("LoadBearing"),
                "footprint_cm": outer,
                "holes_cm": holes,
                "materials": layers,
                "mass_kg": mass_kg,
            })
        return results

    def extract_beams_and_columns(self, storey=None):
        """Extrai vigas (IfcBeam) e pilares (IfcColumn) com contorno 2D, dimensões e elevações."""
        beams, cols = [], []
        for cls_name, bucket in (("IfcBeam", beams), ("IfcColumn", cols)):
            for el in self.model.by_type(cls_name):
                ok, st_name, _ = self._match_storey(el, storey)
                if not ok:
                    continue
                psets = ifc_el.get_psets(el)
                bq = psets.get("BaseQuantities", {}) or psets.get(f"Qto_{cls_name[3:]}BaseQuantities", {})
                fp = _extract_swept_footprint(el, self.unit_to_cm) or _extract_geom_footprint_loops(el, self._geom_settings)
                outer = fp["outer"] if fp else []
                z_min = fp.get("z_min_cm") if fp else None
                z_max = fp.get("z_max_cm") if fp else None
                xs = [p[0] for p in outer] if outer else [0]
                ys = [p[1] for p in outer] if outer else [0]
                dx, dy = max(xs) - min(xs), max(ys) - min(ys)
                bucket.append({
                    "ifc_class": el.is_a(),
                    "global_id": el.GlobalId,
                    "name": el.Name,
                    "storey": st_name,
                    "dx_cm": _round(dx, 1),
                    "dy_cm": _round(dy, 1),
                    "dz_cm": _round(abs(z_max - z_min), 1) if (z_min is not None and z_max is not None) else None,
                    "length_cm": _round(_to_cm(bq.get("Length"), self.unit_to_cm), 1),
                    "z_min_cm": z_min,
                    "z_max_cm": z_max,
                    "center_cm": [_round((min(xs) + max(xs)) / 2.0, 1), _round((min(ys) + max(ys)) / 2.0, 1)],
                    "footprint_cm": outer,
                })
        return {"beams": beams, "columns": cols}

    def extract_stairs(self, storey=None):
        """Extrai escadas (IfcStair / IfcStairFlight) incluindo peças decompostas."""
        results = []
        for st_el in self.model.by_type("IfcStair"):
            ok, st_name, _ = self._match_storey(st_el, storey)
            if not ok:
                continue
            psets = ifc_el.get_psets(st_el)
            sc = psets.get("Pset_StairCommon", {})
            parts_fp = []
            all_x, all_y, all_z = [], [], []
            sub_els = [st_el] + list(ifc_el.get_decomposition(st_el) or [])
            for sub in sub_els:
                fp = _extract_geom_footprint_loops(sub, self._geom_settings)
                if fp and fp.get("outer"):
                    parts_fp.append(fp["outer"])
                    for x, y in fp["outer"]:
                        all_x.append(x)
                        all_y.append(y)
                    if fp.get("z_min_cm") is not None:
                        all_z.append(fp["z_min_cm"])
                    if fp.get("z_max_cm") is not None:
                        all_z.append(fp["z_max_cm"])
            bbox = None
            if all_x and all_y:
                bbox = {
                    "x_min": _round(min(all_x), 1), "y_min": _round(min(all_y), 1),
                    "x_max": _round(max(all_x), 1), "y_max": _round(max(all_y), 1),
                    "z_min": _round(min(all_z), 1) if all_z else None,
                    "z_max": _round(max(all_z), 1) if all_z else None,
                }
            results.append({
                "ifc_class": st_el.is_a(),
                "global_id": st_el.GlobalId,
                "name": st_el.Name,
                "storey": st_name,
                "risers": sc.get("NumberOfRiser"),
                "treads": sc.get("NumberOfTreads"),
                "riser_height_cm": _round(_to_cm(sc.get("RiserHeight"), self.unit_to_cm), 2),
                "tread_length_cm": _round(_to_cm(sc.get("TreadLength"), self.unit_to_cm), 2),
                "bbox_cm": bbox,
                "parts_footprints_cm": parts_fp,
            })
        return results

    def extract_spaces(self, storey=None):
        """Extrai ambientes/cômodos (IfcSpace) quando existentes no IFC (útil para cargas acidentais NBR 6120)."""
        results = []
        for sp in self.model.by_type("IfcSpace"):
            ok, st_name, _ = self._match_storey(sp, storey)
            if not ok:
                continue
            psets = ifc_el.get_psets(sp)
            bq = psets.get("BaseQuantities", {}) or psets.get("Qto_SpaceBaseQuantities", {})
            fp = _extract_swept_footprint(sp, self.unit_to_cm) or _extract_geom_footprint_loops(sp, self._geom_settings)
            outer = fp["outer"] if fp else []
            xs = [p[0] for p in outer] if outer else [0]
            ys = [p[1] for p in outer] if outer else [0]
            area = bq.get("NetFloorArea") or bq.get("GrossFloorArea") or (_polygon_area_2d(outer) / 10000.0 if outer else None)
            results.append({
                "global_id": sp.GlobalId,
                "name": sp.Name,
                "long_name": sp.LongName,
                "storey": st_name,
                "area_m2": _round(area, 2),
                "centroid_cm": [_round((min(xs) + max(xs)) / 2.0, 1), _round((min(ys) + max(ys)) / 2.0, 1)],
                "footprint_cm": outer,
            })
        return results

    def extract_openings_standalone(self, storey=None):
        """Extrai todas as portas (IfcDoor) e janelas (IfcWindow) diretamente (mesmo sem parede hospedeira)."""
        results = []
        for cls_name, kind in (("IfcDoor", "door"), ("IfcWindow", "window")):
            for el in self.model.by_type(cls_name):
                ok, st_name, st_z_cm = self._match_storey(el, storey)
                if not ok:
                    continue
                q = ifc_el.get_psets(el, qtos_only=True)
                bq = q.get("BaseQuantities", {}) or q.get(f"Qto_{cls_name[3:]}BaseQuantities", {})
                w_cm = _to_cm(getattr(el, "OverallWidth", None) or bq.get("Width"), self.unit_to_cm)
                h_cm = _to_cm(getattr(el, "OverallHeight", None) or bq.get("Height"), self.unit_to_cm)
                fp = _extract_geom_footprint_loops(el, self._geom_settings)
                z0 = fp.get("z_min_cm") if fp else None
                results.append({
                    "kind": kind,
                    "global_id": el.GlobalId,
                    "name": el.Name,
                    "storey": st_name,
                    "width_cm": _round(w_cm, 1),
                    "height_cm": _round(h_cm, 1),
                    "sill_cm": _round(z0 - st_z_cm, 1) if z0 is not None else None,
                    "footprint_cm": fp["outer"] if fp else [],
                })
        return results

    def extract_storey_plan_data(self, storey=None, min_wall_thickness_cm=7.0):
        """Extrai pacote completo de planta baixa estrutural para um pavimento (ou todos)."""
        walls = self.extract_walls(storey=storey, min_thickness_cm=min_wall_thickness_cm)
        slabs = self.extract_slabs(storey=storey)
        bc = self.extract_beams_and_columns(storey=storey)
        stairs = self.extract_stairs(storey=storey)
        spaces = self.extract_spaces(storey=storey)
        openings = self.extract_openings_standalone(storey=storey)

        # Compute bounding box in cm across primary structural/arch elements
        xs, ys = [], []
        for w in walls:
            for x, y in w.get("footprint_cm") or []:
                xs.append(x)
                ys.append(y)
        for s in slabs:
            for x, y in s.get("footprint_cm") or []:
                xs.append(x)
                ys.append(y)
        for b in bc["beams"] + bc["columns"]:
            for x, y in b.get("footprint_cm") or []:
                xs.append(x)
                ys.append(y)

        bbox_cm = None
        if xs and ys:
            bbox_cm = {
                "x_min": _round(min(xs), 1), "y_min": _round(min(ys), 1),
                "x_max": _round(max(xs), 1), "y_max": _round(max(ys), 1),
                "width_cm": _round(max(xs) - min(xs), 1),
                "height_cm": _round(max(ys) - min(ys), 1),
            }

        return {
            "file": self.ifc_path,
            "storey_filter": storey,
            "min_wall_thickness_cm": min_wall_thickness_cm,
            "bbox_cm": bbox_cm,
            "counts": {
                "walls": len(walls),
                "slabs": len(slabs),
                "beams": len(bc["beams"]),
                "columns": len(bc["columns"]),
                "stairs": len(stairs),
                "spaces": len(spaces),
                "openings": len(openings),
            },
            "walls": walls,
            "slabs": slabs,
            "beams": bc["beams"],
            "columns": bc["columns"],
            "stairs": stairs,
            "spaces": spaces,
            "openings": openings,
        }

    # ------------------------------------------------------------------
    # 3. Exportação de Planta Baixa Limpa (.DXF compatível AltoQi Eberick + .PNG)
    # ------------------------------------------------------------------

    def export_floor_plan_dxf(
        self,
        out_dxf,
        storey=None,
        min_wall_thickness_cm=7.0,
        unit="cm",
        origin_zero=False,
        include_axes=True,
        include_labels=False,
        plan_data=None,
    ):
        """
        Gera arquivo DXF R2007 limpo (sem blocos complexos ou cotas, 100% compatível com
        AltoQi Eberick 'Importar DWG/DXF') com layers separados por tipo de elemento.
        unit: 'cm' (padrão Eberick 1:1 -> usar 'Não converter' no diálogo DXF) ou 'm' (1:100).
        """
        import ezdxf

        data = plan_data or self.extract_storey_plan_data(storey=storey, min_wall_thickness_cm=min_wall_thickness_cm)
        scale = 1.0 if unit.lower() == "cm" else 0.01
        ox = data["bbox_cm"]["x_min"] if (origin_zero and data.get("bbox_cm")) else 0.0
        oy = data["bbox_cm"]["y_min"] if (origin_zero and data.get("bbox_cm")) else 0.0

        def tx(pt):
            return ((pt[0] - ox) * scale, (pt[1] - oy) * scale)

        doc = ezdxf.new("R2007")
        doc.units = ezdxf.units.CM if unit.lower() == "cm" else ezdxf.units.M
        msp = doc.modelspace()

        layer_colors = {
            "ARQ_PAREDES": 7,
            "ARQ_EIXOS_PAREDES": 8,
            "ARQ_LAJES": 5,
            "ARQ_ABERTURAS_PORTAS": 3,
            "ARQ_ABERTURAS_JANELAS": 4,
            "ARQ_VIGAS": 1,
            "ARQ_PILARES": 6,
            "ARQ_ESCADAS": 2,
            "ARQ_AMBIENTES": 30,
            "ARQ_TEXTOS": 8,
        }
        for lname, color in layer_colors.items():
            if lname not in doc.layers:
                doc.layers.add(lname, color=color)

        ent_count = 0

        # 1. Slabs (outer + holes)
        for s in data["slabs"]:
            fp = s.get("footprint_cm") or []
            if len(fp) >= 3:
                msp.add_lwpolyline([tx(p) for p in fp], dxfattribs={"layer": "ARQ_LAJES"})
                ent_count += 1
            for h in s.get("holes_cm") or []:
                if len(h) >= 3:
                    msp.add_lwpolyline([tx(p) for p in h], dxfattribs={"layer": "ARQ_LAJES"})
                    ent_count += 1

        # 2. Walls (footprint + optional centerline axis + hosted openings)
        for w in data["walls"]:
            fp = w.get("footprint_cm") or []
            if len(fp) >= 3:
                msp.add_lwpolyline([tx(p) for p in fp], dxfattribs={"layer": "ARQ_PAREDES"})
                ent_count += 1
            if include_axes and w.get("axis_cm") and len(w["axis_cm"]) >= 2:
                msp.add_lwpolyline([tx(p) for p in w["axis_cm"]], dxfattribs={"layer": "ARQ_EIXOS_PAREDES"})
                ent_count += 1
            for op in w.get("openings") or []:
                ofp = op.get("footprint_cm") or []
                if len(ofp) >= 3:
                    olayer = "ARQ_ABERTURAS_PORTAS" if op["kind"] == "door" else "ARQ_ABERTURAS_JANELAS"
                    msp.add_lwpolyline([tx(p) for p in ofp], dxfattribs={"layer": olayer})
                    ent_count += 1
            if include_labels and w.get("axis_cm") and len(w["axis_cm"]) >= 2 and w.get("thickness_cm"):
                p0, p1 = w["axis_cm"][0], w["axis_cm"][-1]
                mx, my = tx(((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0))
                msp.add_text(
                    f"e={w['thickness_cm']:.0f}cm",
                    dxfattribs={"layer": "ARQ_TEXTOS", "height": 12.0 * scale, "insert": (mx, my)},
                )
                ent_count += 1

        # 3. Beams & Columns
        for b in data["beams"]:
            fp = b.get("footprint_cm") or []
            if len(fp) >= 3:
                msp.add_lwpolyline([tx(p) for p in fp], dxfattribs={"layer": "ARQ_VIGAS"})
                ent_count += 1
        for c in data["columns"]:
            fp = c.get("footprint_cm") or []
            if len(fp) >= 3:
                msp.add_lwpolyline([tx(p) for p in fp], dxfattribs={"layer": "ARQ_PILARES"})
                ent_count += 1

        # 4. Stairs
        for st in data["stairs"]:
            for pfp in st.get("parts_footprints_cm") or []:
                if len(pfp) >= 3:
                    msp.add_lwpolyline([tx(p) for p in pfp], dxfattribs={"layer": "ARQ_ESCADAS"})
                    ent_count += 1

        # 5. Spaces (room contours + labels)
        for sp in data["spaces"]:
            fp = sp.get("footprint_cm") or []
            if len(fp) >= 3:
                msp.add_lwpolyline([tx(p) for p in fp], dxfattribs={"layer": "ARQ_AMBIENTES"})
                ent_count += 1
            cx, cy = tx(sp["centroid_cm"])
            lbl = sp.get("long_name") or sp.get("name") or "Ambiente"
            msp.add_text(
                f"{lbl} ({sp.get('area_m2', 0):.1f}m2)",
                dxfattribs={"layer": "ARQ_TEXTOS", "height": 15.0 * scale, "insert": (cx, cy)},
            )
            ent_count += 1

        abs_out = os.path.abspath(out_dxf)
        os.makedirs(os.path.dirname(abs_out) or ".", exist_ok=True)
        doc.saveas(abs_out)
        return {
            "dxf_path": abs_out,
            "storey": storey,
            "unit": unit,
            "origin_shift_cm": [_round(ox, 1), _round(oy, 1)],
            "entities_written": ent_count,
            "counts": data["counts"],
            "bbox_cm": data["bbox_cm"],
        }

    def export_floor_plan_png(self, out_png, storey=None, min_wall_thickness_cm=7.0, plan_data=None):
        """Renderiza uma prévia visual 2D (.png) da planta baixa extraída (para inspeção humana ou visão de IA)."""
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        data = plan_data or self.extract_storey_plan_data(storey=storey, min_wall_thickness_cm=min_wall_thickness_cm)
        fig, ax = plt.subplots(figsize=(12, 8), dpi=150)

        def plot_poly(pts, **kw):
            if len(pts) >= 2:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                ax.plot(xs, ys, **kw)

        for s in data["slabs"]:
            plot_poly(s.get("footprint_cm") or [], color="#3b82f6", lw=1.0, alpha=0.7, label="_slab")
            for h in s.get("holes_cm") or []:
                plot_poly(h, color="#3b82f6", lw=0.8, ls="--")

        for w in data["walls"]:
            fp = w.get("footprint_cm") or []
            if len(fp) >= 3:
                xs = [p[0] for p in fp]
                ys = [p[1] for p in fp]
                ax.fill(xs, ys, facecolor="#cbd5e1", edgecolor="#0f172a", lw=1.0)
            for op in w.get("openings") or []:
                ofp = op.get("footprint_cm") or []
                col = "#16a34a" if op["kind"] == "door" else "#06b6d4"
                plot_poly(ofp, color=col, lw=1.6)

        for b in data["beams"]:
            plot_poly(b.get("footprint_cm") or [], color="#dc2626", lw=0.9, alpha=0.8)
        for c in data["columns"]:
            fp = c.get("footprint_cm") or []
            if len(fp) >= 3:
                ax.fill([p[0] for p in fp], [p[1] for p in fp], facecolor="#a855f7", edgecolor="#581c87", lw=1.0)
        for st in data["stairs"]:
            for pfp in st.get("parts_footprints_cm") or []:
                plot_poly(pfp, color="#eab308", lw=0.8)
        for sp in data["spaces"]:
            cx, cy = sp["centroid_cm"]
            lbl = sp.get("long_name") or sp.get("name") or ""
            ax.text(cx, cy, lbl, fontsize=7, ha="center", va="center", color="#ea580c")

        ax.set_aspect("equal", adjustable="box")
        ax.grid(True, linestyle=":", alpha=0.35)
        ax.set_xlabel("X (cm)")
        ax.set_ylabel("Y (cm)")
        title_st = storey or "Todos os pavimentos"
        c = data["counts"]
        ax.set_title(
            f"Planta IFC — {os.path.basename(self.ifc_path)} | {title_st}\n"
            f"Paredes={c['walls']} (e>={min_wall_thickness_cm}cm) | Lajes={c['slabs']} | Vigas={c['beams']} | Escadas={c['stairs']}"
        )

        abs_out = os.path.abspath(out_png)
        os.makedirs(os.path.dirname(abs_out) or ".", exist_ok=True)
        fig.tight_layout()
        fig.savefig(abs_out, dpi=150)
        plt.close(fig)
        return {"png_path": abs_out, "storey": storey, "counts": c, "bbox_cm": data["bbox_cm"]}
