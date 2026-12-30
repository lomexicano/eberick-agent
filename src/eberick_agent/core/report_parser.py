# -*- coding: utf-8 -*-
"""
eberick_agent.core.report_parser - Parser offline para os relatórios nativos HTML/XLSX
gerados pelo AltoQi Eberick em `<projeto>/Arquivos do projeto/Documentos/Eberick/`.

Extrai de forma 100% estruturada (JSON + resumo Markdown executivo):
  - Diagnostico_estrutura.html : cargas verticais, relação carga/área, estabilidade global
    (Gama-Z), índices de consumo de materiais (concreto/forma/aço), custos, tabela de
    dimensionamento (sucesso/avisos/erros) e TODAS as verificações ELS-DEF (flechas e
    rotações de vigas e lajes com relação L/x e limite NBR 6118).
  - Mensagens_da_analise.html  : log estruturado da análise (grelha, pórtico, P-Delta,
    verificação de precisão, tempos e resumo de dimensionamento).
  - *_Vigas_Geral.html         : tabela de vigas com Md+, Md-, armaduras As/Als e avisos.
  - Projeto_CargasFundacao.html: cargas verticais por fundação (útil para racionalização).
"""
import html
import os
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple


class _HTMLTableExtractor(HTMLParser):
    """Extrai todas as tabelas (lista de linhas -> lista de células) e blocos de texto limpos."""

    def __init__(self):
        super().__init__()
        self.tables: List[List[List[str]]] = []
        self._in_table = 0
        self._cur_table: List[List[str]] = []
        self._cur_row: List[str] = []
        self._in_cell = False
        self._cell_buf: List[str] = []
        self._skip_depth = 0
        self.text_lines: List[str] = []
        self._line_buf: List[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "table":
            self._in_table += 1
            if self._in_table == 1:
                self._cur_table = []
        elif t == "tr" and self._in_table == 1:
            self._cur_row = []
        elif t in ("td", "th") and self._in_table == 1:
            self._in_cell = True
            self._cell_buf = []
        elif t in ("br", "p", "div", "h1", "h2", "h3", "h4", "li"):
            if self._in_cell and self._cell_buf:
                self._cell_buf.append(" ")
            self._flush_line()

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if t in ("td", "th") and self._in_table == 1 and self._in_cell:
            self._in_cell = False
            txt = html.unescape(re.sub(r"\s+", " ", "".join(self._cell_buf))).strip()
            self._cur_row.append(txt)
        elif t == "tr" and self._in_table == 1:
            if any(c for c in self._cur_row):
                self._cur_table.append(self._cur_row)
            self._cur_row = []
        elif t == "table":
            if self._in_table == 1 and self._cur_table:
                self.tables.append(self._cur_table)
                self._cur_table = []
            self._in_table = max(0, self._in_table - 1)
        elif t in ("p", "div", "h1", "h2", "h3", "h4", "li"):
            self._flush_line()

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_cell:
            self._cell_buf.append(data)
        self._line_buf.append(data)

    def _flush_line(self):
        s = html.unescape(re.sub(r"\s+", " ", "".join(self._line_buf))).strip()
        if s:
            self.text_lines.append(s)
        self._line_buf = []

    def close(self):
        super().close()
        self._flush_line()


def _read_eberick_html(path: str) -> str:
    """Lê HTML gerado pelo Eberick (normalmente Windows-1252 / latin-1 com entities)."""
    raw = open(path, "rb").read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


def _to_float(s: str) -> Optional[float]:
    if s is None:
        return None
    clean = s.strip().replace("\xa0", "").replace(" ", "").replace(",", ".")
    if not clean or clean == "-":
        return None
    try:
        return float(clean)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", clean)
        return float(m.group(0)) if m else None


def _to_int(s: str) -> int:
    v = _to_float(s)
    return int(round(v)) if v is not None else 0


def parse_diagnostico_html(html_path: str) -> Dict[str, Any]:
    """Faz parse completo do `Diagnostico_estrutura.html` gerado pelo Eberick."""
    abs_p = os.path.abspath(html_path)
    if not os.path.exists(abs_p):
        raise FileNotFoundError(f"Arquivo não encontrado: {abs_p}")

    content = _read_eberick_html(abs_p)
    parser = _HTMLTableExtractor()
    parser.feed(content)
    parser.close()

    # Flatten all table rows in sequential order (Eberick nests or splits tables by section headers)
    all_rows: List[List[str]] = []
    for tbl in parser.tables:
        all_rows.extend(tbl)

    result: Dict[str, Any] = {
        "file": abs_p,
        "cargas_verticais": [],
        "carga_por_area": [],
        "estabilidade_global": {},
        "consumo_materiais": [],
        "espessura_media_cm": None,
        "custos_por_material": [],
        "dimensionamento": [],
        "flechas_els": [],
        "avisos_diagnostico": [],
    }

    # Scan text lines for general warnings and average thickness
    for ln in parser.text_lines:
        low = ln.lower()
        if low.startswith("aviso:") and ln not in result["avisos_diagnostico"]:
            result["avisos_diagnostico"].append(ln)
        m_esp = re.search(r"espessura\s+m[eé]dia\s+do\s+projeto\s+([\d.,]+)\s*cm", low)
        if m_esp:
            result["espessura_media_cm"] = _to_float(m_esp.group(1))
        if "gama-z" in low:
            m_gz = re.search(r"gama-z\**\s*([\d.,]+)", low)
            if m_gz:
                result["estabilidade_global"]["gama_z"] = _to_float(m_gz.group(1))
        if "deslocamentos do pórtico não foram verificados" in low:
            result["estabilidade_global"]["flechas_portico_verificadas"] = False
        if "deslocamentos das lajes não foram verificados" in low:
            result["estabilidade_global"]["flechas_lajes_verificadas"] = False

    # Parse structured sections across table rows
    section = None
    els_category = None
    cur_floor_dim = ""
    cur_floor_els = ""
    cur_els_limit = ""

    for row in all_rows:
        joined = " | ".join(row).strip()
        low = joined.lower()

        # Section switches
        if len(row) == 1 or (len(row) <= 2 and not any(_to_float(c) is not None for c in row)):
            if "distribuição das cargas verticais" in low:
                section = "cargas_verticais"
                continue
            if "relação de carga por área" in low:
                section = "carga_por_area"
                continue
            if "estabilidade global" in low:
                section = "estabilidade"
                continue
            if "índices de consumo de materiais" in low:
                section = "consumo"
                continue
            if "relação custo por material" in low:
                section = "custos_material"
                continue
            if "relação custo por área" in low or "relação custo por elemento" in low:
                section = "custos_outros"
                continue
            if "elementos de concreto" in low or "dimensionamento dos elementos" in low:
                section = "dimensionamento"
                cur_floor_dim = ""
                continue
            if any(k in low for k in (
                "aceitabilidade sensorial",
                "efeitos estruturais em serviço",
                "efeitos em elementos não estruturais",
            )):
                section = "flechas_els"
                els_category = row[0]
                cur_floor_els = ""
                cur_els_limit = ""
                continue

        # Skip header rows
        if row[0].lower() in ("ação", "pavimento", "elemento", "parâmetro"):
            continue

        if section == "cargas_verticais" and len(row) >= 3 and _to_float(row[1]) is not None:
            result["cargas_verticais"].append({
                "acao": row[0],
                "carga_tf": _to_float(row[1]),
                "percentual": _to_float(row[2]),
            })
        elif section == "carga_por_area" and len(row) >= 2 and _to_float(row[1]) is not None:
            result["carga_por_area"].append({
                "pavimento": row[0],
                "carga_tf": _to_float(row[1]),
                "area_m2": _to_float(row[2]) if len(row) > 2 else None,
                "carga_por_area_kgf_m2": _to_float(row[3]) if len(row) > 3 else None,
            })
        elif section == "estabilidade" and len(row) >= 2:
            if "gama-z" in row[0].lower():
                result["estabilidade_global"]["gama_z"] = _to_float(row[1])
                if len(row) > 2:
                    result["estabilidade_global"]["gama_z_limite"] = row[2]
        elif section == "consumo" and len(row) >= 6 and _to_float(row[1]) is not None:
            result["consumo_materiais"].append({
                "elemento": row[0],
                "concreto_m3_m2": _to_float(row[1]),
                "forma_m2_m2": _to_float(row[2]),
                "aco_kg_m2": _to_float(row[3]),
                "forma_m2_m3": _to_float(row[4]),
                "aco_kg_m3": _to_float(row[5]),
            })
        elif section == "custos_material" and len(row) >= 4 and _to_float(row[1]) is not None:
            result["custos_por_material"].append({
                "elemento": row[0],
                "material_brl": _to_float(row[1]),
                "execucao_brl": _to_float(row[2]),
                "total_brl": _to_float(row[3]),
            })
        elif section == "dimensionamento":
            # Handles rowspan on Pavimento column (5 cols when floor present, 4 cols when inherited!)
            if len(row) == 5 and _to_float(row[2]) is not None:
                cur_floor_dim = row[0]
                el_type, ok_n, warn_n, err_n = row[1], _to_int(row[2]), _to_int(row[3]), _to_int(row[4])
            elif len(row) == 4 and _to_float(row[1]) is not None:
                el_type, ok_n, warn_n, err_n = row[0], _to_int(row[1]), _to_int(row[2]), _to_int(row[3])
            else:
                continue
            result["dimensionamento"].append({
                "pavimento": cur_floor_dim,
                "tipo": el_type,
                "sucesso": ok_n,
                "avisos": warn_n,
                "erros": err_n,
            })
        elif section == "flechas_els":
            # Handles rowspan on Pavimento (col 0) and Limites (last col)!
            # Full row: [Pavimento, Elemento, Flecha(cm), Relação, Rotação, Limites] (6 cols)
            # Inherited floor+limit: [Elemento, Flecha(cm), Relação, Rotação] (4 cols)
            # Inherited limit only: [Pavimento, Elemento, Flecha(cm), Relação, Rotação] (5 cols)
            if len(row) == 6 and _to_float(row[2]) is not None:
                cur_floor_els = row[0]
                el_name, flecha, rel, rot, lim = row[1], _to_float(row[2]), row[3], row[4], row[5]
                cur_els_limit = lim
            elif len(row) == 5 and _to_float(row[2]) is not None:
                cur_floor_els = row[0]
                el_name, flecha, rel, rot, lim = row[1], _to_float(row[2]), row[3], row[4], cur_els_limit
            elif len(row) == 5 and _to_float(row[1]) is not None:
                el_name, flecha, rel, rot, lim = row[0], _to_float(row[1]), row[2], row[3], row[4]
                cur_els_limit = lim
            elif len(row) == 4 and _to_float(row[1]) is not None:
                el_name, flecha, rel, rot, lim = row[0], _to_float(row[1]), row[2], row[3], cur_els_limit
            else:
                continue
            result["flechas_els"].append({
                "categoria": els_category,
                "pavimento": cur_floor_els,
                "elemento": el_name,
                "flecha_cm": flecha,
                "relacao": rel,
                "rotacao_rad": _to_float(rot),
                "limite": lim,
            })

    # Totals summary
    result["totais"] = {
        "elementos_sucesso": sum(x["sucesso"] for x in result["dimensionamento"]),
        "elementos_avisos": sum(x["avisos"] for x in result["dimensionamento"]),
        "elementos_erros": sum(x["erros"] for x in result["dimensionamento"]),
        "flechas_fora_limite": len(result["flechas_els"]),
    }
    return result


def parse_mensagens_analise_html(html_path: str) -> Dict[str, Any]:
    """Faz parse do `Mensagens_da_analise.html`."""
    abs_p = os.path.abspath(html_path)
    if not os.path.exists(abs_p):
        raise FileNotFoundError(f"Arquivo não encontrado: {abs_p}")
    content = _read_eberick_html(abs_p)
    parser = _HTMLTableExtractor()
    parser.feed(content)
    parser.close()

    lines = [ln for ln in parser.text_lines if ln]
    warnings = [ln for ln in lines if any(k in ln.lower() for k in ("aviso", "erro", "diferença", "instabil", "desabilit"))]
    tempo_total = None
    for ln in lines:
        m = re.search(r"tempo\s+total\s+de\s+processamento:\s*([0-9:]+)", ln, re.I)
        if m:
            tempo_total = m.group(1)
    return {
        "file": abs_p,
        "tempo_total": tempo_total,
        "avisos_e_mensagens_relevantes": warnings,
        "linhas_totais": len(lines),
    }


def parse_vigas_geral_html(html_path: str) -> Dict[str, Any]:
    """Extrai momentos (Md+, Md-), armaduras e códigos de avisos de `*_Vigas_Geral.html`."""
    abs_p = os.path.abspath(html_path)
    if not os.path.exists(abs_p):
        raise FileNotFoundError(f"Arquivo não encontrado: {abs_p}")
    content = _read_eberick_html(abs_p)
    parser = _HTMLTableExtractor()
    parser.feed(content)
    parser.close()
    vigas = []
    for tbl in parser.tables:
        for row in tbl:
            if row and re.match(r"^V[A-Z]?\d+", row[0]):
                vigas.append({"viga": row[0], "colunas": row[1:]})
    return {"file": abs_p, "count": len(vigas), "vigas": vigas}


def _re_float(pattern: str, text: str) -> Optional[float]:
    m = re.search(pattern, text, re.I)
    return _to_float(m.group(1)) if m else None


def parse_viga_calculo_html(html_path: str) -> Dict[str, Any]:
    """
    Faz parse detalhado de `Pav*_Vigas_<Viga>_Calculo.html` (gerado por Relatórios -> Dados/Cálculos):
      - Por vão: seção (bw x h), Md (kgf.m), As_calc (cm²), As_adot, yLN (cm), d (cm), % armad., fiss (mm)
      - Por nó: Md (kgf.m), As_calc (cm²), yLN (cm), % armad., fiss (mm)
      - Cisalhamento por vão: Vd (tf), VRd2 (tf), Vd/VRd2, Vc0 (tf), Aswmin
    """
    abs_p = os.path.abspath(html_path)
    content = _read_eberick_html(abs_p)
    parser = _HTMLTableExtractor()
    parser.feed(content)
    parser.close()

    vaos: List[Dict[str, Any]] = []
    nos: List[Dict[str, Any]] = []
    cisalhamento: List[Dict[str, Any]] = []

    for tbl in parser.tables:
        if not tbl or not tbl[0]:
            continue
        hdr = " ".join(tbl[0]).lower()
        if "vão trechos" in hdr and "flexão" in hdr:
            for row in tbl[1:]:
                if len(row) < 5:
                    continue
                sec, flex, fin = row[1], row[2], row[4]
                vaos.append({
                    "trecho": row[0],
                    "bw_cm": _re_float(r"bw\s*=\s*([\d.,]+)", sec),
                    "h_cm": _re_float(r"(?:cm|\b)h\s*=\s*([\d.,]+)", sec),
                    "Md_kgfm": _re_float(r"Md\s*=\s*(-?[\d.,]+)", flex),
                    "As_calc_cm2": _re_float(r"As\s*=\s*([\d.,]+)", flex),
                    "yLN_cm": _re_float(r"yLN\s*=\s*([\d.,]+)", flex),
                    "As_final_cm2": _re_float(r"As\s*=\s*([\d.,]+)", fin),
                    "taxa_armadura_pct": _re_float(r"%\s*armad\.?\s*=\s*([\d.,]+)", fin),
                    "fissura_mm": _re_float(r"fiss\s*=\s*([\d.,]+)", fin),
                    "d_cm": _re_float(r"\bd\s*=\s*([\d.,]+)", fin),
                })
        elif hdr.startswith("nó") and "flexão" in hdr:
            for row in tbl[1:]:
                if len(row) < 3:
                    continue
                flex, fin = row[1], row[2]
                nos.append({
                    "no": row[0],
                    "Md_kgfm": _re_float(r"Md\s*=\s*(-?[\d.,]+)", flex),
                    "As_calc_cm2": _re_float(r"As\s*=\s*([\d.,]+)", flex),
                    "yLN_cm": _re_float(r"yLN\s*=\s*([\d.,]+)", flex),
                    "As_final_cm2": _re_float(r"As\s*=\s*([\d.,]+)", fin),
                    "taxa_armadura_pct": _re_float(r"%\s*armad\.?\s*=\s*([\d.,]+)", fin),
                    "fissura_mm": _re_float(r"fiss\s*=\s*([\d.,]+)", fin),
                })
        elif "cisalhamento" in hdr and "torção" in hdr and "armadura" not in hdr:
            for row in tbl[1:]:
                if len(row) < 4:
                    continue
                cis = row[1]
                comb = row[3]
                cisalhamento.append({
                    "trecho": row[0],
                    "Vd_tf": _re_float(r"Vd\s*=\s*([\d.,]+)", cis),
                    "VRd2_tf": _re_float(r"VRd2\s*=\s*([\d.,]+)", cis),
                    "relacao_Vd_VRd2": _re_float(r"=\s*([\d.,]+)", comb),
                })

    return {"file": abs_p, "vaos": vaos, "nos": nos, "cisalhamento": cisalhamento}


def parse_vigas_calculo_dir(docs_dir: str) -> Dict[str, Dict[str, Any]]:
    """Indexa todos os `*_Vigas_<Nome>_Calculo.html` encontrados em `docs_dir` por nome de viga (ex: 'V1')."""
    out: Dict[str, Dict[str, Any]] = {}
    if not docs_dir or not os.path.isdir(docs_dir):
        return out
    for fn in sorted(os.listdir(docs_dir)):
        m = re.match(r"Pav\d+_Vigas_([A-Za-z0-9]+)_Calculo\.html$", fn, re.I)
        if m:
            vname = m.group(1).upper()
            try:
                out[vname] = parse_viga_calculo_html(os.path.join(docs_dir, fn))
            except Exception:
                pass
    return out


def parse_cargas_fundacao_html(html_path: str) -> List[Dict[str, Any]]:
    """Extrai cargas verticais por elemento de fundação de `Projeto_CargasFundacao.html`."""
    abs_p = os.path.abspath(html_path)
    if not os.path.exists(abs_p):
        return []
    content = _read_eberick_html(abs_p)
    parser = _HTMLTableExtractor()
    parser.feed(content)
    parser.close()
    rows_out = []
    for tbl in parser.tables:
        for row in tbl:
            if len(row) >= 14 and re.match(r"^[A-Z]+\d+", row[0]):
                rows_out.append({
                    "elemento": row[0],
                    "secao_cm": row[1],
                    "peso_proprio_tf": _to_float(row[2]),
                    "adicional_tf": _to_float(row[3]),
                    "acidental_tf": _to_float(row[7]),
                    "carga_max_positiva_tf": _to_float(row[12]),
                    "carga_max_negativa_tf": _to_float(row[13]),
                })
    return rows_out


def parse_otimizacao_html(html_path: str) -> Dict[str, Any]:
    """
    Faz parse completo do relatório HTML de custo gerado por:
      - `Avaliar seções de viga (Alt+J)`  (ex.: `Baldrame_otimizacao_viga_V1.html`)
      - `Avaliar seções de pilar (Alt+J)` (ex.: `*_otimizacao_pilar_P14.html`)

    Preserva a marcação `<B>` (negrito) que o Eberick coloca na linha da seção de MENOR CUSTO!
    """
    abs_p = os.path.abspath(html_path)
    if not os.path.exists(abs_p):
        raise FileNotFoundError(f"Arquivo de otimização HTML não encontrado: {abs_p}")

    content = _read_eberick_html(abs_p)
    m_title = re.search(r"<TITLE>(.*?)</TITLE>", content, re.S | re.I)
    titulo = html.unescape(re.sub(r"\s+", " ", m_title.group(1))).replace("\xa0", " ").strip() if m_title else os.path.basename(abs_p)

    # Split by sub-tables (pillars have 1 table per floor/lance preceded by a <P ...> heading!)
    avaliacoes: List[Dict[str, Any]] = []
    por_pavimento: List[Dict[str, Any]] = []
    melhor: Optional[Dict[str, Any]] = None

    # Walk sequentially over <P> headings and <TABLE> blocks
    tokens = re.findall(r"(<P\b[^>]*>.*?</P>|<TABLE\b[^>]*>.*?</TABLE>)", content, re.S | re.I)
    cur_sub = None
    for tok in tokens:
        if tok.upper().startswith("<P"):
            ptxt = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tok))).replace("\xa0", " ").strip()
            if ptxt and ptxt != titulo and len(ptxt) < 80:
                cur_sub = ptxt
            continue

        tbl_rows: List[Dict[str, Any]] = []
        tbl_best: Optional[Dict[str, Any]] = None
        for tr_html in re.findall(r"<TR[^>]*>.*?</TR>", tok, re.S | re.I):
            tds = re.findall(r"<TD[^>]*>.*?</TD>", tr_html, re.S | re.I)
            if len(tds) < 4:
                continue
            cells = []
            bolds = []
            for td in tds:
                txt = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td))).replace("\xa0", " ").strip()
                cells.append(txt)
                bolds.append(bool(re.search(r"<B\b", td, re.I)))

            sec_str = cells[0]
            if not re.search(r"\d+\s*x\s*\d+", sec_str, re.I):
                continue

            is_best = all(bolds) or (bolds[0] and bolds[-1])
            m_dim = re.search(r"([\d.,]+)\s*x\s*([\d.,]+)", sec_str, re.I)
            b_val = _to_float(m_dim.group(1)) if m_dim else None
            h_val = _to_float(m_dim.group(2)) if m_dim else None

            entry: Dict[str, Any] = {
                "pavimento": cur_sub,
                "secao": sec_str,
                "b_ou_bw_cm": b_val,
                "h_cm": h_val,
                "melhor_custo": is_best,
            }
            if len(cells) >= 8:
                entry.update({
                    "aco_material_brl": _to_float(cells[1]),
                    "aco_execucao_brl": _to_float(cells[2]),
                    "concreto_material_brl": _to_float(cells[3]),
                    "concreto_execucao_brl": _to_float(cells[4]),
                    "forma_material_brl": _to_float(cells[5]),
                    "forma_execucao_brl": _to_float(cells[6]),
                    "custo_total_brl": _to_float(cells[7]),
                    "situacao": cells[7] if _to_float(cells[7]) is None else "OK",
                })
            else:
                entry["colunas"] = cells[1:]
                entry["custo_total_brl"] = _to_float(cells[-1])
                entry["situacao"] = cells[-1] if _to_float(cells[-1]) is None else "OK"

            tbl_rows.append(entry)
            avaliacoes.append(entry)
            if is_best and tbl_best is None:
                tbl_best = entry
            if is_best and melhor is None:
                melhor = entry

        if tbl_rows:
            if tbl_best is None:
                valid = [a for a in tbl_rows if a.get("custo_total_brl") is not None]
                if valid:
                    tbl_best = min(valid, key=lambda x: x["custo_total_brl"])
            por_pavimento.append({
                "pavimento": cur_sub or "Geral",
                "melhor_secao": tbl_best,
                "avaliacoes": tbl_rows,
            })

    if melhor is None:
        valid = [a for a in avaliacoes if a.get("custo_total_brl") is not None]
        if valid:
            melhor = min(valid, key=lambda x: x["custo_total_brl"])

    return {
        "file": abs_p,
        "titulo": titulo,
        "total_avaliadas": len(avaliacoes),
        "melhor_secao": melhor,
        "por_pavimento": por_pavimento,
        "avaliacoes": avaliacoes,
    }


def find_project_docs_dir(project_dir_or_prj: str) -> Optional[str]:
    """Resolve a pasta de relatórios HTML do Eberick:
      - Projetos de Edificação: `<pasta>/Arquivos do projeto/Documentos/Eberick`
      - Projetos `.prj` avulsos: `<pasta>/Memória` (ou `Memoria`)
    """
    p = os.path.abspath(project_dir_or_prj)
    if os.path.isfile(p):
        p = os.path.dirname(p)
    cands = [
        p,
        os.path.join(p, "Arquivos do projeto", "Documentos", "Eberick"),
        os.path.join(p, "Memória"),
        os.path.join(p, "Memoria"),
        os.path.join(os.path.dirname(p), "Arquivos do projeto", "Documentos", "Eberick"),
        os.path.join(os.path.dirname(p), "Memória"),
        os.path.join(p, "Documentos", "Eberick"),
    ]
    for c in cands:
        if os.path.isdir(c) and any(fn.lower().endswith(".html") for fn in os.listdir(c)):
            return c
    return None


def parse_deflections_dxf(dxf_path: str) -> Dict[str, Any]:
    """
    Extrai a tabela completa de deslocamentos de vigas exportada via `GDWG` a partir
    da janela `Deslocamentos-Vigas-<Pavimento>` (`Alt+X` na janela de Vigas).

    Retorna por vão de cada viga:
      - viga, vao, imediato_cm, imediato_recalculado_cm, diferido_cm, total_cm,
        variacao_EI_imediato_pct e `excessivo` (True quando o texto do Total está
        destacado no layer de alerta `'DI-Setas'`).
    """
    import ezdxf

    abs_p = os.path.abspath(dxf_path)
    if not os.path.exists(abs_p):
        raise FileNotFoundError(f"Arquivo DXF não encontrado: {abs_p}")

    doc = ezdxf.readfile(abs_p)
    msp = doc.modelspace()
    texts = []
    for e in msp.query("TEXT MTEXT"):
        pt = e.dxf.insert
        txt = e.dxf.text.strip() if e.dxftype() == "TEXT" else e.plain_text().strip()
        if txt:
            texts.append((float(pt.x), float(pt.y), txt, e.dxf.layer))

    hdr_hits = [t for t in texts if t[2] == "Viga"]
    if not hdr_hits:
        return {"file": abs_p, "efeito": None, "combinacao": None, "count": 0, "excessivos_count": 0, "linhas": []}

    viga_x, viga_y = hdr_hits[0][0], hdr_hits[0][1]
    tbl_texts = [t for t in texts if t[0] >= viga_x - 0.6]

    # Cluster into horizontal rows (table row spacing in Eberick DXF is ~0.38 m)
    rows: List[Tuple[float, List[Tuple[float, float, str, str]]]] = []
    for item in sorted(tbl_texts, key=lambda t: (-t[1], t[0])):
        if not rows or abs(item[1] - rows[-1][0]) > 0.18:
            rows.append((item[1], [item]))
        else:
            rows[-1][1].append(item)

    efeito = None
    combinacao = None
    linhas: List[Dict[str, Any]] = []
    cur_viga = ""

    for y, cols in rows:
        cols.sort(key=lambda c: c[0])
        txts = [c[2] for c in cols]
        if y > viga_y + 0.1:
            joined = " ".join(txts)
            if "deslocamentos" in joined.lower():
                combinacao = txts[0]
            elif not efeito and joined:
                efeito = joined
            continue
        if y >= viga_y - 0.45:
            continue  # header lines

        # Data row: either 7 cols [Viga, Vão, Imed, Recalc, Dif, Total, VarEI]
        # or 6 cols (continuation span of cur_viga) [Vão, Imed, Recalc, Dif, Total, VarEI]
        if len(cols) >= 7 and re.match(r"^V[A-Z]?\d+", cols[0][2], re.I):
            cur_viga = cols[0][2]
            data_cols = cols[1:7]
        elif len(cols) >= 6 and cur_viga and cols[0][2].isdigit():
            data_cols = cols[0:6]
        else:
            continue

        total_layer = data_cols[4][3]
        excessivo = (total_layer.lower() != "di-textos")
        linhas.append({
            "viga": cur_viga,
            "vao": int(data_cols[0][2]) if data_cols[0][2].isdigit() else data_cols[0][2],
            "imediato_cm": _to_float(data_cols[1][2]),
            "imediato_recalculado_cm": _to_float(data_cols[2][2]),
            "diferido_cm": _to_float(data_cols[3][2]),
            "total_cm": _to_float(data_cols[4][2]),
            "variacao_EI_imediato_pct": _to_float(data_cols[5][2]),
            "excessivo": excessivo,
        })

    return {
        "file": abs_p,
        "efeito": efeito,
        "combinacao": combinacao,
        "count": len(linhas),
        "excessivos_count": sum(1 for x in linhas if x["excessivo"]),
        "linhas": linhas,
    }


def render_executive_report_md(
    diag: Optional[Dict[str, Any]] = None,
    sizing_errors: Optional[Dict[str, Any]] = None,
    analysis_summary: Optional[Dict[str, Any]] = None,
) -> str:
    """Gera um relatório executivo em Markdown limpo e objetivo para o projetista."""
    md = ["# Relatório Executivo de Análise e Diagnóstico — AltoQi Eberick\n"]

    if analysis_summary:
        md.append("## 1. Resumo do Processamento")
        if analysis_summary.get("status_text"):
            md.append(f"- **Status:** {analysis_summary['status_text']}")
        if analysis_summary.get("results_text"):
            md.append("\n```text\n" + analysis_summary["results_text"].strip() + "\n```\n")

    if diag:
        tot = diag.get("totais") or {}
        md.append("## 2. Indicadores Gerais (Diagnóstico da Estrutura)")
        md.append(
            f"- **Elementos dimensionados:** {tot.get('elementos_sucesso', 0)} com sucesso | "
            f"**{tot.get('elementos_avisos', 0)} com avisos** | "
            f"**{tot.get('elementos_erros', 0)} com erros (ELU)**"
        )
        md.append(f"- **Verificações ELS-DEF (flechas fora do limite):** **{tot.get('flechas_fora_limite', 0)}**")
        if diag.get("espessura_media_cm") is not None:
            md.append(f"- **Espessura média de concreto:** `{diag['espessura_media_cm']} cm`")
        gz = (diag.get("estabilidade_global") or {}).get("gama_z")
        if gz is not None:
            md.append(f"- **Estabilidade global (Gama-Z):** `{gz}`")

        # Prerequisite checks: warn clearly if ELS deflections or sizing were NOT enabled in Processar
        eg = diag.get("estabilidade_global") or {}
        if eg.get("flechas_portico_verificadas") is False:
            md.append("> **Aviso de pré-requisito:** os deslocamentos do pórtico (flechas de vigas) **não foram processados** na última análise. Execute `eberick-cli analyze process --preset completo --apply` (ou `--preset els --apply`) para habilitá-los.")
        if eg.get("flechas_lajes_verificadas") is False:
            md.append("> **Aviso de pré-requisito:** os deslocamentos das lajes **não foram processados** na última análise. Habilite `Determinação dos deslocamentos das lajes` em `Processar`.")
        if not diag.get("dimensionamento"):
            md.append("> **Aviso de pré-requisito:** o dimensionamento de elementos não consta no diagnóstico. Execute `eberick-cli analyze process --preset elu --apply` (ou `--preset completo --apply`) para dimensionar armaduras.")

        if diag.get("avisos_diagnostico"):
            md.append("\n### Avisos gerais")
            for a in diag["avisos_diagnostico"]:
                md.append(f"- {a}")

        if diag.get("dimensionamento"):
            md.append("\n### Resumo de Dimensionamento por Pavimento")
            md.append("| Pavimento | Elemento | Sucesso | Avisos | Erros |")
            md.append("| :--- | :--- | ---: | ---: | ---: |")
            for d in diag["dimensionamento"]:
                md.append(f"| {d['pavimento']} | {d['tipo']} | {d['sucesso']} | {d['avisos']} | **{d['erros']}** |")

    if sizing_errors and sizing_errors.get("errors"):
        md.append("\n## 3. Erros Detalhados de Dimensionamento (ELU / Armadura)")
        for err in sizing_errors["errors"]:
            md.append(f"- **{err['pavimento']} → `{err['elemento']}`:** {err['erro']}")
            for det in err.get("detalhes") or []:
                md.append(f"  - {det}")

    if diag and diag.get("flechas_els"):
        md.append("\n## 4. Flechas e Deslocamentos Fora dos Limites (ELS-DEF)")
        md.append("| Verificação | Pavimento | Elemento | Flecha (cm) | Relação | Limite |")
        md.append("| :--- | :--- | :--- | ---: | :--- | :--- |")
        for f in diag["flechas_els"]:
            md.append(
                f"| {f['categoria']} | {f['pavimento']} | `{f['elemento']}` | "
                f"{f['flecha_cm']} | `{f['relacao']}` | `{f['limite']}` |"
            )

    if diag and diag.get("consumo_materiais"):
        md.append("\n## 5. Consumo de Materiais")
        md.append("| Elemento | Concreto (m³/m²) | Forma (m²/m²) | Aço (kg/m²) | Aço (kg/m³) |")
        md.append("| :--- | ---: | ---: | ---: | ---: |")
        for cm in diag["consumo_materiais"]:
            md.append(
                f"| {cm['elemento']} | {cm['concreto_m3_m2']} | {cm['forma_m2_m2']} | "
                f"{cm['aco_kg_m2']} | {cm['aco_kg_m3']} |"
            )

    return "\n".join(md) + "\n"

