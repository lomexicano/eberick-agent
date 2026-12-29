"""
Expanded Automated Resumable Dialog & Command Crawler for AltoQi Eberick 2026.

Loads ALL safe native command-line commands directly from comandos_nativos_eberick.json
(covering Alinhamentos, Barras, Construir, Cortes, Cota, Escadas, Ferramentas, Fundações,
Hachura, Lajes, Manipular, Muros, Núcleos rígidos, Outros, Paredes, Pilares, Reservatórios,
Símbolos, Vigas, Visualizar — ~190 unique commands!).

Safety & Resumability:
  - Strictly excludes 'Principal' (Abrir/Salvar/Fechar/Imprimir/Sair) and destructive/toggle commands.
  - NEVER sends Ctrl+A (uses ValuePattern / Shift+Home+Backspace).
  - Continuously checks Eberick window title (' - [<projeto>]'); aborts immediately if project closes.
  - Supports BOTH MFC (#32770, including SysTabControl32 multi-tab crawling & safe sub-dialogs)
    AND modern Qt6 (Qt672QWindowIcon) dialogs!
  - Atomic checkpoint after EVERY single command into:
      1. eberick_bridge/dialogs_schema.json  (structured JSON schema, auto-resumes!)
      2. eberick_bridge/crawler_log.md       (human-readable incremental log!)

CLI flags:
  --list          Print all commands that will be crawled (dry-run, does not touch Eberick)
  --fresh         Ignore existing dialogs_schema.json and crawl everything from scratch
  --refresh-tabs  Re-crawl already-mapped MFC dialogs to ensure multi-tab & owner-drawn updates

Emergency stop at any moment: Ctrl+Shift+Q, Ctrl+C, or move mouse to (0, 0).
"""
import datetime
import json
import os
import sys
import win32gui

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from core.driver import EberickDriver, EmergencyStop, ProjectClosedError, safe_sleep, BM_CLICK

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
NATIVE_CMDS_FILE = os.path.join(SCHEMAS_DIR, "comandos_nativos_eberick.json")
DEFAULT_PRJ = r"c:\Users\Eduardo\Desktop\testes eberick\prj\Projeto zerado - Eberick 2026.prj"
OUT_SCHEMA = os.path.join(SCHEMAS_DIR, "dialogs_schema.json")
OUT_LOG = os.path.join(SCHEMAS_DIR, "crawler_log.md")

# Categories excluded completely (file open/save/close/print/exit or pure OSnap toggles)
BLOCKED_CATEGORIES = {"Principal", "Captura"}

# Specific commands excluded because they are destructive, bulk-mutate state immediately,
# toggle UI visibility, navigate away from the active croqui, or open file dialogs.
BLOCKED_COMMANDS = {
    # Destructive / undo / redo
    "apagar", "apagaregiao", "desfazer", "refazer",
    # Immediate bulk structural state mutators (no dialog, mutate all elements!)
    "engfund", "libfund", "todasleng", "todasllib", "engtodasvigas", "rottodasvigas",
    # Immediate view / layer / mode toggles or floor navigation
    "esconderestrut", "escondermodul", "arqinvisivel", "ortogonal",
    "Arquitetura travada", "descerpav", "subirpav",
    "afastar", "aproximar", "redesenhar", "enquadrar", "zant",
    "eixosloc", "pontomarcacao", "Caixa de corte",
    # File import/export commands
    "lerdxf", "gradxf",
}

SAFE_SUBDIALOG_KEYWORDS = (
    "modelo", "grelha", "editar", "cargas", "seção", "secao", "seções",
    "apoio", "armadura", "config", "detalhe", "opções", "opcoes", "parâmetros", "parametros",
)
BLOCKED_SUBDIALOG_KEYWORDS = (
    "abrir", "salvar", "fechar", "excluir", "apagar", "importar", "exportar",
    "procurar", "carregar", "ajuda", "desenho", "imprimir", "novo",
)


def build_command_list():
    with open(NATIVE_CMDS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    seen = set()
    cmds = []
    for item in data.get("comandos", []):
        cat = item.get("categoria", "")
        cmd = (item.get("linha_de_comando") or "").strip()
        label = (item.get("comando") or "").strip()
        if not cmd or cat in BLOCKED_CATEGORIES or cmd in BLOCKED_COMMANDS:
            continue
        if cmd.lower() in seen:
            continue
        seen.add(cmd.lower())
        cmds.append((cat, cmd, label, item.get("abreviatura", "")))
    return cmds


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def append_log(line):
    with open(OUT_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_checkpoint(all_cmds, tree_items, tabs, active_tab, project_name, results_by_cmd):
    ordered = [results_by_cmd[cmd] for _, cmd, _, _ in all_cmds if cmd in results_by_cmd]
    # Also preserve any extra command recorded in previous runs not in current list
    known = {cmd for _, cmd, _, _ in all_cmds}
    for cmd, rec in results_by_cmd.items():
        if cmd not in known:
            ordered.append(rec)

    payload = {
        "ultima_atualizacao": now_str(),
        "projeto": project_name,
        "aba_crawleada": active_tab,
        "edificacao_tree": tree_items,
        "croqui_tabs": tabs,
        "total_previsto": len(all_cmds),
        "total_testados": len(ordered),
        "resumo": {
            "dialogos_mapeados": sum(1 for r in ordered if r["tipo_resposta"] == "dialogo"),
            "subdialogos_mapeados": sum(len(r.get("subdialogos", [])) for r in ordered),
            "abas_de_dialogos_mapeadas": sum(len((r.get("dialogo") or {}).get("tabs", [])) for r in ordered),
            "prompts_cad_diretos": sum(1 for r in ordered if r["tipo_resposta"] == "prompt_cad"),
            "sem_efeito": sum(1 for r in ordered if r["tipo_resposta"] == "sem_efeito_ou_imediato"),
        },
        "comandos": ordered,
    }
    tmp_path = OUT_SCHEMA + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, OUT_SCHEMA)
    return payload


def load_existing(fresh=False, refresh_tabs=False, retry_empty=False):
    if fresh or not os.path.exists(OUT_SCHEMA):
        return {}
    try:
        with open(OUT_SCHEMA, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = {}
        for r in data.get("comandos", []):
            cmd = r.get("comando")
            if not cmd:
                continue
            if retry_empty and r.get("tipo_resposta") == "sem_efeito_ou_imediato":
                continue
            if refresh_tabs and r.get("tipo_resposta") == "dialogo":
                # Re-crawl previously mapped dialogs without framework tag so we capture tabs & clean owner-drawn combos
                if not (r.get("dialogo") or {}).get("framework"):
                    continue
            out[cmd] = r
        return out
    except Exception:
        return {}


def crawl(fresh=False, refresh_tabs=False, retry_empty=False):
    all_cmds = build_command_list()
    results_by_cmd = load_existing(fresh=fresh, refresh_tabs=refresh_tabs, retry_empty=retry_empty)

    if fresh or not os.path.exists(OUT_LOG):
        with open(OUT_LOG, "w", encoding="utf-8") as f:
            f.write(f"# Log de Mapeamento Automático Expandido — AltoQi Eberick\n\nIniciado em `{now_str()}` ({len(all_cmds)} comandos previstos).\n\n")
    else:
        append_log(f"\n---\n## Retomada expandida em `{now_str()}` ({len(results_by_cmd)}/{len(all_cmds)} já mapeados)\n")

    drv = EberickDriver().connect()
    if not drv.is_project_open() and os.path.exists(DEFAULT_PRJ):
        print(f"Nenhum projeto aberto. Abrindo automaticamente '{DEFAULT_PRJ}'...")
        drv.open_project(DEFAULT_PRJ)
    drv.ensure_project_open()
    project_name = drv.get_project_name()
    drv.cancel_all()

    tree_items = drv.read_edificacao_tree()
    tabs = [nm for nm, _ in drv.list_croqui_tabs()]
    print(f"Projeto aberto: '{project_name}'")
    print(f"Abas de croqui abertas: {tabs}")
    print(f"Árvore Edificação ({len(tree_items)} nós)")

    active_tab = drv.open_pavimento_croqui("Laje 1")
    if not active_tab and tabs:
        active_tab = drv.select_croqui_tab(tabs[0])
    tabs = [nm for nm, _ in drv.list_croqui_tabs()]
    print(f"Aba ativa para crawl: '{active_tab}'")
    print(f"Progresso inicial: {len(results_by_cmd)}/{len(all_cmds)} comandos já concluídos.\n")

    append_log(f"- **Projeto**: `{project_name}` | **Aba ativa**: `{active_tab}` | **Total previsto**: {len(all_cmds)} comandos")
    save_checkpoint(all_cmds, tree_items, tabs, active_tab, project_name, results_by_cmd)

    for idx, (cat, cmd, label, abrev) in enumerate(all_cmds, 1):
        if cmd in results_by_cmd:
            continue

        drv.ensure_project_open()
        drv.cancel_all()
        before_dlgs = {h for h, _, _ in drv.list_dialogs()}
        print(f"[{idx:03d}/{len(all_cmds)}] [{cat}] '{cmd}' ({label}) ... ", end="", flush=True)

        drv.send_command(cmd, wait_after=0.45)
        drv.ensure_project_open()

        after_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_dlgs]
        prompt = drv.get_prompt()

        rec = {
            "categoria": cat,
            "comando": cmd,
            "abreviatura": abrev,
            "descricao": label,
            "timestamp": now_str(),
            "prompt_rodape": prompt,
            "tipo_resposta": None,
            "dialogo": None,
            "subdialogos": [],
        }

        if after_dlgs:
            dlg_hwnd, dlg_title, dlg_cls = after_dlgs[0]
            if any(bad in dlg_title.lower() for bad in ("abrir", "salvar como", "imprimir", "nova edificação")):
                print(f"[BLOQUEADO] Diálogo inesperado '{dlg_title}' — fechando sem digitar!")
                append_log(f"- `[{idx:03d}]` `{cmd}` ({label}): **BLOQUEADO** — abriu `{dlg_title}` (fechado com segurança).")
                drv.close_dialog(dlg_hwnd)
                drv.cancel_all()
                rec["tipo_resposta"] = "bloqueado_arquivo"
                results_by_cmd[cmd] = rec
                save_checkpoint(all_cmds, tree_items, tabs, active_tab, project_name, results_by_cmd)
                continue

            rec["tipo_resposta"] = "dialogo"
            schema = drv.dump_dialog_schema(dlg_hwnd, crawl_tabs=True)
            sub_btns = schema.pop("_subdialog_btn_hwnds", [])
            rec["dialogo"] = schema
            n_tabs = len(schema.get("tabs", []))
            fw = schema.get("framework", "MFC")
            tab_info = f", {n_tabs} abas" if n_tabs else ""
            print(f"DIALOGO[{fw}] '{dlg_title}' ({len(schema['controls'])} ctrls{tab_info}, {len(sub_btns)} sub-botões)")

            sub_summary = []
            for sb in sub_btns:
                if not sb["enabled"]:
                    continue
                stxt = sb["text"].lower()
                if stxt == "..." or any(b in stxt for b in BLOCKED_SUBDIALOG_KEYWORDS):
                    continue
                if not any(k in stxt for k in SAFE_SUBDIALOG_KEYWORDS):
                    continue
                before_sub = {h for h, _, _ in drv.list_dialogs()}
                win32gui.PostMessage(sb["hwnd"], BM_CLICK, 0, 0)
                safe_sleep(0.45)
                new_subs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_sub]
                if new_subs:
                    sh, st, sc = new_subs[0]
                    if any(bad in st.lower() for bad in ("abrir", "salvar", "imprimir")):
                        drv.close_dialog(sh)
                        continue
                    sub_schema = drv.dump_dialog_schema(sh, crawl_tabs=True)
                    sub_schema.pop("_subdialog_btn_hwnds", None)
                    rec["subdialogos"].append({
                        "trigger_button": sb["text"],
                        "trigger_id": sb["id"],
                        "dialogo": sub_schema,
                    })
                    sub_summary.append(f"`{st}` ({len(sub_schema['controls'])} ctrls via `{sb['text']}`)")
                    print(f"     └─ SUB-DIALOGO '{st}' via '{sb['text']}' ({len(sub_schema['controls'])} ctrls)")
                    drv.close_dialog(sh)
                    safe_sleep(0.2)

            drv.close_dialog(dlg_hwnd)
            sub_txt = f" | sub: {', '.join(sub_summary)}" if sub_summary else ""
            append_log(f"- `[{idx:03d}]` `[{cat}]` `{cmd}` ({label}) → **Diálogo [{fw}]** `{dlg_title}` ({len(schema['controls'])} ctrls{tab_info}{sub_txt})")

        elif prompt and prompt.lower() != "comando":
            rec["tipo_resposta"] = "prompt_cad"
            print(f"PROMPT CAD: '{prompt}'")
            append_log(f"- `[{idx:03d}]` `[{cat}]` `{cmd}` ({label}) → **Prompt CAD**: `{prompt}`")
        else:
            rec["tipo_resposta"] = "sem_efeito_ou_imediato"
            print(f"SEM DIALOGO/PROMPT (rodapé='{prompt}')")
            append_log(f"- `[{idx:03d}]` `[{cat}]` `{cmd}` ({label}) → *Sem diálogo/prompt* (rodapé=`{prompt}`)")

        drv.cancel_all()
        drv.ensure_project_open()

        results_by_cmd[cmd] = rec
        save_checkpoint(all_cmds, tree_items, tabs, active_tab, project_name, results_by_cmd)

    payload = save_checkpoint(all_cmds, tree_items, tabs, active_tab, project_name, results_by_cmd)
    print("\n=== CRAWL EXPANDIDO CONCLUÍDO! ===")
    print(json.dumps(payload["resumo"], ensure_ascii=False, indent=2))
    print("Schema salvo em:", OUT_SCHEMA)
    print("Log salvo em:", OUT_LOG)
    append_log(f"\n### Concluído em `{now_str()}`\n```json\n{json.dumps(payload['resumo'], ensure_ascii=False, indent=2)}\n```\n")


if __name__ == "__main__":
    if "--list" in sys.argv:
        cmds = build_command_list()
        by_cat = {}
        for cat, cmd, label, abrev in cmds:
            by_cat.setdefault(cat, []).append((cmd, label, abrev))
        print(f"Total de comandos seguros únicos a mapear: {len(cmds)} em {len(by_cat)} categorias")
        for cat, items in by_cat.items():
            print(f"  - {cat} ({len(items)}): {', '.join(x[0] for x in items)}")
        sys.exit(0)

    fresh_flag = "--fresh" in sys.argv
    refresh_tabs_flag = "--refresh-tabs" in sys.argv
    retry_empty_flag = "--retry-empty" in sys.argv
    try:
        crawl(fresh=fresh_flag, refresh_tabs=refresh_tabs_flag, retry_empty=retry_empty_flag)
    except EmergencyStop as e:
        print(f"\n[PARADA DE EMERGÊNCIA] {e} — Progresso salvo em {OUT_SCHEMA}!")
        append_log(f"\n> **[PARADA DE EMERGÊNCIA em `{now_str()}`]**: {e}\n")
        sys.exit(2)
    except ProjectClosedError as e:
        print(f"\n[PROJETO FECHADO DETECTADO] {e} — Crawler interrompido com segurança! Progresso salvo em {OUT_SCHEMA}.")
        append_log(f"\n> **[PROJETO FECHADO em `{now_str()}`]**: {e}\n")
        sys.exit(3)
