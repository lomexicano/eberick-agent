"""
Stage 1: Parse all HTML files in 'Ajuda do Eberick' to build a structured
command & dialog catalog (catalogo_comandos.json) for eberick-bridge.
"""
import os
import re
import json
import html
from collections import Counter

HELP_DIR = r"c:\Users\Eduardo\Desktop\testes eberick\Ajuda do Eberick"
OUT_JSON = r"c:\Users\Eduardo\Desktop\testes eberick\eberick_bridge\catalogo_comandos.json"

def strip_tags(s):
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()

def parse_help_dir():
    commands = []
    dialogs = []
    ribbon_guides = []

    files = sorted(f for f in os.listdir(HELP_DIR) if f.lower().endswith(".htm"))
    for fname in files:
        path = os.path.join(HELP_DIR, fname)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except Exception:
            with open(path, "r", encoding="latin-1", errors="replace") as f:
                raw = f.read()

        # Title
        m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", raw, re.S | re.I)
        m_t = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
        title = strip_tags(m_h1.group(1)) if m_h1 else (strip_tags(m_t.group(1)) if m_t else fname)

        # Breadcrumbs
        m_bc = re.search(r'class="var_breadcrumbs"[^>]*>(.*?)</span>', raw, re.S | re.I)
        breadcrumbs = [b.strip() for b in strip_tags(m_bc.group(1)).split(">")] if m_bc else []

        # "Onde acessar"
        acessos = []
        m_oa = re.search(r'class="OndeAcessar"[^>]*>(.*?)</ul>\s*</li>\s*</ul>|class="OndeAcessar"[^>]*>(.*?)</ul>', raw, re.S | re.I)
        if m_oa:
            blk = m_oa.group(1) or m_oa.group(2) or ""
            for li in re.findall(r"<li[^>]*>(.*?)</li>", blk, re.S | re.I):
                txt = strip_tags(li)
                if txt and not txt.lower().startswith("onde acessar"):
                    acessos.append(txt)
            if not acessos:
                txt = strip_tags(blk)
                txt = re.sub(r"^Onde acessar:\s*", "", txt, flags=re.I)
                if txt:
                    acessos.append(txt)

        # Objetivo
        m_obj = re.search(r'class="Objetivo"[^>]*>(.*?)</p>', raw, re.S | re.I)
        objetivo = strip_tags(m_obj.group(1)) if m_obj else ""
        objetivo = re.sub(r"^Objetivo:\s*", "", objetivo, flags=re.I)

        # Dialog links inside page
        dlg_links = sorted(set(re.findall(r'href="([^"]*dialogo[^"]*\.htm)"', raw, re.I)))

        # Command prompts under <h2>Comando</h2>
        prompts = []
        m_cmd = re.search(r"<h2[^>]*>\s*Comando\s*</h2>(.*?)(?:<h2|<p class=\"Topicos\"|<div class=\"iconpanel\"|</div>)", raw, re.S | re.I)
        if m_cmd:
            cmd_html = m_cmd.group(1)
            for st in re.findall(r"<li[^>]*>\s*<strong[^>]*>(.*?)</strong>", cmd_html, re.S | re.I):
                ptxt = strip_tags(st).rstrip(":").strip()
                if ptxt:
                    prompts.append(ptxt)

        # Categorize
        if fname.lower().startswith("guia_"):
            ribbon_guides.append({"file": fname, "title": title, "breadcrumbs": breadcrumbs})
        if "dialogo" in fname.lower() or "dialodo" in fname.lower():
            # Extract field names (strong tags in li)
            fields = [strip_tags(x).rstrip(":").strip() for x in re.findall(r"<li[^>]*>\s*<strong[^>]*>(.*?)</strong>", raw, re.S | re.I)]
            dialogs.append({
                "file": fname,
                "title": title,
                "breadcrumbs": breadcrumbs,
                "fields": [x for x in fields if x][:40],
            })
        elif acessos or prompts:
            # Infer primary ribbon tab
            tab = "Outro"
            joined = " | ".join(acessos + breadcrumbs).lower()
            for tname, kw in [
                ("Lançamento", "lançamento"),
                ("Modelo", "modelo"),
                ("Estrutura", "estrutura"),
                ("Operações", "operações"),
                ("Desenho", "desenho"),
                ("Elementos", "elementos"),
                ("Colaboração", "colaboração"),
                ("Edificação (Árvore)", "janela edificação"),
                ("Arquivo", "menu arquivo"),
            ]:
                if kw in joined:
                    tab = tname
                    break
            commands.append({
                "file": fname,
                "title": title,
                "tab": tab,
                "onde_acessar": acessos,
                "objetivo": objetivo[:240],
                "prompts": prompts,
                "dialog_links": dlg_links,
            })

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    payload = {
        "stats": {
            "total_htm_files": len(files),
            "commands_count": len(commands),
            "commands_with_prompts": sum(1 for c in commands if c["prompts"]),
            "dialogs_count": len(dialogs),
            "ribbon_guides_count": len(ribbon_guides),
            "by_tab": dict(Counter(c["tab"] for c in commands)),
        },
        "ribbon_guides": ribbon_guides,
        "commands": commands,
        "dialogs": dialogs,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print("=== CATALOGO EXTRAIDO COM SUCESSO ===")
    print(json.dumps(payload["stats"], ensure_ascii=False, indent=2))
    print("\n--- Exemplos de comandos em Lançamento com prompts CAD ---")
    for c in [x for x in commands if x["tab"] == "Lançamento" and x["prompts"]][:12]:
        print(f"  * {c['title']} ({c['file']}) | acesso={c['onde_acessar']}")
        print(f"    prompts={c['prompts'][:5]}")

if __name__ == "__main__":
    parse_help_dir()

