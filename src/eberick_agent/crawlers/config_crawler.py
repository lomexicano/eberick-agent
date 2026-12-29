"""
Automated Resumable Crawler for AltoQi Eberick 2026 'Estrutura -> Configurações' & 'Análise -> Processar'.

Maps ALL 40 Configuration dialogs (Projeto [11], Desenho [15], Sistema [14]) + 'Análise -> Processar',
including:
  - EVERY internal SysTabControl32 tab (and nested SysTabControl32 if present)
  - EVERY safe enabled sub-dialog button (e.g., 'Painéis de lajes...', 'Modelo ELS...', 'Avançado...',
    'Coeficientes...', 'Análise dinâmica...', and labeled '...' buttons like P-Delta / Não linearidade física)
  - EVERY Edit, ComboBox (with option lists), CheckBox, RadioButton, ListBox, and SysTreeView32 control
    with its stable Win32 DlgCtrlID and nearest Static label.

Safety & Resumability:
  - ALWAYS closes dialogs via Cancelar (id=2) or WM_CLOSE — NEVER clicks OK/Aplicar, so zero settings change!
  - Blacklists dangerous/file/color/font/reset sub-dialog triggers and immediately closes any File/Font/Color dialog.
  - Checks that the Eberick project remains open before & after EVERY item (ProjectClosedError).
  - Atomic checkpoint after EVERY single item into:
      1. eberick_bridge/configs_schema.json  (structured JSON schema, auto-resumes!)
      2. eberick_bridge/configs_log.md       (human-readable incremental log!)

Emergency stop at any moment: Ctrl+Shift+Q, Ctrl+C, or move mouse to (0, 0).
"""
import datetime
import json
import os
import sys
import win32gui
import win32process
from pywinauto import mouse
from pywinauto.keyboard import send_keys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from core.driver import (
    EberickDriver, EmergencyStop, ProjectClosedError,
    safe_sleep, check_abort, BM_CLICK, get_win_text,
)

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
DEFAULT_PRJ = r"c:\Users\Eduardo\Desktop\testes eberick\prj\Projeto zerado - Eberick 2026.prj"
OUT_SCHEMA = os.path.join(SCHEMAS_DIR, "configs_schema.json")
OUT_LOG = os.path.join(SCHEMAS_DIR, "configs_log.md")

# Ribbon coordinates on 1920x1080 (validated via live UIA popup inspection)
ESTRUTURA_TAB_XY = (135, 48)
DROPDOWN_XY = {
    "Projeto": (34, 115),
    "Desenho": (98, 115),
    "Sistema": (162, 115),
}
PROCESSAR_XY = (240, 115)

# Sub-dialog triggers to SKIP (file pickers, folder pickers, color/font pickers, destructive/reset buttons)
BLOCKED_SUB_WORDS = (
    "abrir", "salvar", "carregar", "importar", "exportar", "procurar", "pasta",
    "diretório", "diretorio", "arquivo", "caminho", "cor", "cores", "fonte",
    "excluir", "apagar", "remover", "restaurar", "padrão", "padrao", "reset",
    "ajuda", "imprimir", "novo", "nova", "adicionar", "incluir", "copiar", "duplicar",
)

# Unexpected system/file dialog titles to close immediately without recording
BLOCKED_DLG_TITLES = (
    "abrir", "salvar", "procurar pasta", "selecionar pasta", "cor", "fonte",
    "imprimir", "configurar impressora", "nova edificação",
)


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def append_log(line):
    with open(OUT_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_popup_menus(pid):
    popups = []
    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            _, p = win32process.GetWindowThreadProcessId(h)
            if p == pid and win32gui.GetClassName(h) == "Qt672QWindowPopupDropShadowSaveBits":
                popups.append(h)
    win32gui.EnumWindows(cb, None)
    return popups


def open_ribbon_dropdown_and_list(drv, group_name):
    """Click Estrutura tab -> dropdown button -> return list of (text, rect) MenuItems."""
    check_abort()
    drv.ensure_project_open()
    drv.focus()
    send_keys("{ESC}", pause=0.05)
    safe_sleep(0.1)
    mouse.click(coords=ESTRUTURA_TAB_XY)
    safe_sleep(0.25)
    mouse.click(coords=DROPDOWN_XY[group_name])
    safe_sleep(0.4)
    popups = find_popup_menus(drv.pid)
    items = []
    if popups:
        for mi in drv.app_uia.window(handle=popups[0]).descendants(control_type="MenuItem"):
            t = (mi.window_text() or "").strip()
            if t:
                items.append((t, mi.rectangle()))
    return popups, items


def open_config_dialog(drv, group_name, item_text):
    """Open a specific Configurações -> <group_name> -> <item_text> dialog."""
    before_dlgs = {h for h, _, _ in drv.list_dialogs()}
    popups, items = open_ribbon_dropdown_and_list(drv, group_name)
    clicked = False
    for t, r in items:
        if t == item_text:
            mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            clicked = True
            break
    if not clicked:
        send_keys("{ESC}", pause=0.05)
        return None
    safe_sleep(0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_dlgs]
    return new_dlgs[0] if new_dlgs else None


def find_visible_tab_controls(dlg_hwnd):
    tabs = []
    def cb(ch, _):
        if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTabControl32":
            tabs.append(ch)
    win32gui.EnumChildWindows(dlg_hwnd, cb, None)
    return tabs


def nearest_static_for_hwnd(dlg_hwnd, btn_hwnd):
    """Find nearest visible Static label left/above an ellipsis '...' button so we know what it belongs to."""
    bx0, by0, bx1, by1 = win32gui.GetWindowRect(btn_hwnd)
    bcy = (by0 + by1) / 2.0
    best = ""
    best_dist = 1e9
    def cb(ch, _):
        nonlocal best, best_dist
        if ch == btn_hwnd or not win32gui.IsWindowVisible(ch):
            return
        cls = win32gui.GetClassName(ch).lower()
        if cls not in ("static", "button"):
            return
        txt = get_win_text(ch).strip()
        if not txt or txt in ("...", "OK", "Cancelar", "Ajuda"):
            return
        sx0, sy0, sx1, sy1 = win32gui.GetWindowRect(ch)
        scy = (sy0 + sy1) / 2.0
        if sx1 <= bx0 + 12 and abs(scy - bcy) <= 18:
            d = (bx0 - sx1) + abs(scy - bcy) * 2
            if d < best_dist:
                best_dist = d
                best = txt
    win32gui.EnumChildWindows(dlg_hwnd, cb, None)
    return best


def crawl_subdialogs_on_current_view(drv, dlg_hwnd, sub_btns, depth=0, max_depth=1):
    """Click safe enabled sub-dialog buttons visible right now and dump each sub-dialog (including its tabs)."""
    if depth >= max_depth:
        return []
    subdialogs = []
    seen_ids = set()
    for sb in sub_btns:
        check_abort()
        if not sb["enabled"] or sb["id"] in seen_ids:
            continue
        seen_ids.add(sb["id"])
        stxt = sb["text"].strip()
        stxt_l = stxt.lower()
        # Get context label for '...' buttons
        ctx_label = nearest_static_for_hwnd(dlg_hwnd, sb["hwnd"]) if stxt == "..." else ""
        combined_l = f"{stxt_l} {ctx_label.lower()}"
        if any(b in combined_l for b in BLOCKED_SUB_WORDS):
            continue
        # Only click buttons ending in '...'
        if not stxt.endswith("..."):
            continue

        before_sub = {h for h, _, _ in drv.list_dialogs()}
        win32gui.PostMessage(sb["hwnd"], BM_CLICK, 0, 0)
        safe_sleep(0.45)
        new_subs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_sub]
        if not new_subs:
            continue
        sh, st, sc = new_subs[0]
        if any(b in st.lower() for b in BLOCKED_DLG_TITLES):
            drv.close_dialog(sh)
            safe_sleep(0.2)
            continue

        sub_schema = drv.dump_dialog_schema(sh, crawl_tabs=True)
        sub_schema.pop("_subdialog_btn_hwnds", None)
        subdialogs.append({
            "trigger_button": stxt,
            "trigger_id": sb["id"],
            "context_label": ctx_label,
            "dialogo": sub_schema,
        })
        label_info = f" [{ctx_label}]" if ctx_label else ""
        n_stabs = len(sub_schema.get("tabs", []))
        tab_s = f", {n_stabs} abas" if n_stabs else ""
        print(f"       └─ SUB '{st}' via '{stxt}'{label_info} ({len(sub_schema['controls'])} ctrls{tab_s})")
        drv.close_dialog(sh)
        safe_sleep(0.22)
    return subdialogs


def crawl_full_dialog(drv, dlg_hwnd, crawl_subdialogs=True):
    """Deep-crawl an open MFC (#32770) or Qt6 dialog: all tabs, nested tabs, and safe sub-dialogs per tab."""
    check_abort()
    cls = win32gui.GetClassName(dlg_hwnd)
    if cls != "#32770":
        sc = drv.dump_qt_dialog_schema(dlg_hwnd)
        sc.pop("_subdialog_btn_hwnds", None)
        return sc

    title = get_win_text(dlg_hwnd)
    dlg_rect = win32gui.GetWindowRect(dlg_hwnd)
    tab_hwnds = find_visible_tab_controls(dlg_hwnd)

    if not tab_hwnds:
        page = drv._dump_visible_controls(dlg_hwnd, dlg_rect)
        sub_btns = page.pop("_subdialog_btn_hwnds", [])
        subs = crawl_subdialogs_on_current_view(drv, dlg_hwnd, sub_btns) if crawl_subdialogs else []
        return {
            "framework": "MFC",
            "title": title,
            "size": [dlg_rect[2] - dlg_rect[0], dlg_rect[3] - dlg_rect[1]],
            "controls": page["controls"],
            "subdialog_buttons": page["subdialog_buttons"],
            "subdialogos": subs,
            "tabs": [],
        }

    # Multi-tab dialog (e.g. Dimensionamento [10 tabs], Detalhamento, Ações, Materiais, etc.)
    main_tc_hwnd = tab_hwnds[0]
    tc = drv.app_w32.window(handle=main_tc_hwnd).wrapper_object()
    n_tabs = tc.tab_count()
    tabs_data = []

    for ti in range(n_tabs):
        check_abort()
        try:
            tname = tc.get_tab_text(ti)
        except Exception:
            tname = f"Tab_{ti}"
        try:
            tc.select(ti)
            safe_sleep(0.25)
        except Exception:
            continue

        page = drv._dump_visible_controls(dlg_hwnd, dlg_rect)
        sub_btns = page.pop("_subdialog_btn_hwnds", [])
        print(f"     ├─ ABA [{ti+1}/{n_tabs}] '{tname}' ({len(page['controls'])} ctrls, {len(sub_btns)} sub-botões)")

        # Check for nested SysTabControl32 inside this tab page
        nested_tabs_data = []
        all_vis_tabs = find_visible_tab_controls(dlg_hwnd)
        nested_hwnds = [h for h in all_vis_tabs if h != main_tc_hwnd]
        if nested_hwnds:
            try:
                ntc = drv.app_w32.window(handle=nested_hwnds[0]).wrapper_object()
                nn = ntc.tab_count()
                if nn > 1:
                    for ni in range(nn):
                        check_abort()
                        ntname = ntc.get_tab_text(ni)
                        ntc.select(ni)
                        safe_sleep(0.2)
                        npage = drv._dump_visible_controls(dlg_hwnd, dlg_rect)
                        npage.pop("_subdialog_btn_hwnds", None)
                        print(f"     │    └─ SUB-ABA [{ni+1}/{nn}] '{ntname}' ({len(npage['controls'])} ctrls)")
                        nested_tabs_data.append({
                            "index": ni,
                            "name": ntname,
                            "controls": npage["controls"],
                            "subdialog_buttons": npage["subdialog_buttons"],
                        })
                    ntc.select(0)
                    safe_sleep(0.15)
            except Exception:
                pass

        # Crawl safe enabled sub-dialogs on this tab
        tab_subs = crawl_subdialogs_on_current_view(drv, dlg_hwnd, sub_btns) if crawl_subdialogs else []

        tabs_data.append({
            "index": ti,
            "name": tname,
            "controls": page["controls"],
            "subdialog_buttons": page["subdialog_buttons"],
            "nested_tabs": nested_tabs_data,
            "subdialogos": tab_subs,
        })

    try:
        tc.select(0)
        safe_sleep(0.1)
    except Exception:
        pass

    return {
        "framework": "MFC",
        "title": title,
        "size": [dlg_rect[2] - dlg_rect[0], dlg_rect[3] - dlg_rect[1]],
        "controls": [],
        "subdialog_buttons": [],
        "subdialogos": [],
        "tabs": tabs_data,
    }


def load_existing(fresh=False):
    if fresh or not os.path.exists(OUT_SCHEMA):
        return {}
    try:
        with open(OUT_SCHEMA, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {f"{r['grupo']}::{r['item']}": r for r in data.get("configuracoes", [])}
    except Exception:
        return {}


def save_checkpoint(ordered_keys, project_name, results_by_key):
    ordered = [results_by_key[k] for k in ordered_keys if k in results_by_key]
    total_tabs = 0
    total_nested = 0
    total_subs = 0
    total_ctrls = 0
    for r in ordered:
        dlg = r.get("dialogo") or {}
        total_ctrls += len(dlg.get("controls", []))
        total_subs += len(dlg.get("subdialogos", []))
        for s in dlg.get("subdialogos", []):
            sd = s.get("dialogo") or {}
            total_ctrls += len(sd.get("controls", []))
            for st in sd.get("tabs", []):
                total_ctrls += len(st.get("controls", []))
        for t in dlg.get("tabs", []):
            total_tabs += 1
            total_ctrls += len(t.get("controls", []))
            for nt in t.get("nested_tabs", []):
                total_nested += 1
                total_ctrls += len(nt.get("controls", []))
            for s in t.get("subdialogos", []):
                total_subs += 1
                sd = s.get("dialogo") or {}
                total_ctrls += len(sd.get("controls", []))
                for st in sd.get("tabs", []):
                    total_ctrls += len(st.get("controls", []))

    payload = {
        "ultima_atualizacao": now_str(),
        "projeto": project_name,
        "total_previsto": len(ordered_keys),
        "total_mapeado": len(ordered),
        "resumo": {
            "dialogos_principais": sum(1 for r in ordered if r.get("dialogo")),
            "abas_mapeadas": total_tabs,
            "sub_abas_mapeadas": total_nested,
            "subdialogos_mapeados": total_subs,
            "total_controles": total_ctrls,
        },
        "configuracoes": ordered,
    }
    tmp = OUT_SCHEMA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT_SCHEMA)
    return payload


def crawl_configs(fresh=False):
    results_by_key = load_existing(fresh=fresh)

    drv = EberickDriver().connect()
    if not drv.is_project_open() and os.path.exists(DEFAULT_PRJ):
        print(f"Nenhum projeto aberto. Abrindo automaticamente '{DEFAULT_PRJ}'...")
        drv.open_project(DEFAULT_PRJ)
    drv.ensure_project_open()
    project_name = drv.get_project_name()
    drv.cancel_all()

    # Step 1: Discover live items from all 3 Configurações dropdowns
    targets = []
    for grp in ("Projeto", "Desenho", "Sistema"):
        popups, items = open_ribbon_dropdown_and_list(drv, grp)
        send_keys("{ESC}", pause=0.05)
        safe_sleep(0.15)
        print(f"Menu '{grp}': {len(items)} itens descobertos")
        for t, _ in items:
            targets.append((grp, t))
    # Plus Análise -> Processar
    targets.append(("Análise", "Processar"))

    ordered_keys = [f"{g}::{it}" for g, it in targets]

    if fresh or not os.path.exists(OUT_LOG):
        with open(OUT_LOG, "w", encoding="utf-8") as f:
            f.write(f"# Log de Mapeamento — Configurações e Análise (AltoQi Eberick)\n\nIniciado em `{now_str()}` ({len(targets)} itens previstos).\n\n")
    else:
        append_log(f"\n---\n## Retomada em `{now_str()}` ({len(results_by_key)}/{len(targets)} já mapeados)\n")

    print(f"\nTotal previsto: {len(targets)} diálogos ({len(results_by_key)} já concluídos).\n")
    save_checkpoint(ordered_keys, project_name, results_by_key)

    for idx, (grp, item_text) in enumerate(targets, 1):
        key = f"{grp}::{item_text}"
        if key in results_by_key:
            print(f"[{idx:02d}/{len(targets)}] [SKIP] {grp} -> {item_text}")
            continue

        drv.ensure_project_open()
        drv.cancel_all()
        print(f"[{idx:02d}/{len(targets)}] [{grp}] '{item_text}' ... ", end="", flush=True)

        if grp == "Análise" and item_text == "Processar":
            before = {h for h, _, _ in drv.list_dialogs()}
            drv.focus()
            mouse.click(coords=ESTRUTURA_TAB_XY)
            safe_sleep(0.2)
            mouse.click(coords=PROCESSAR_XY)
            safe_sleep(0.55)
            new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
            dlg_info = new_dlgs[0] if new_dlgs else None
        else:
            dlg_info = open_config_dialog(drv, grp, item_text)

        drv.ensure_project_open()
        rec = {
            "grupo": grp,
            "item": item_text,
            "timestamp": now_str(),
            "dialogo": None,
        }

        if dlg_info:
            dh, dtitle, dcls = dlg_info
            print(f"DIALOGO '{dtitle}' ({dcls})")
            # For Teclas de atalho / Biblioteca / Proxy / Processar, skip subdialog clicking to keep fast & clean
            crawl_subs = not any(k in item_text.lower() for k in ("teclas de atalho", "biblioteca", "processar", "proxy"))
            schema = crawl_full_dialog(drv, dh, crawl_subdialogs=crawl_subs)
            rec["dialogo"] = schema
            drv.close_dialog(dh)
            safe_sleep(0.25)

            n_tabs = len(schema.get("tabs", []))
            n_subs = len(schema.get("subdialogos", [])) + sum(len(t.get("subdialogos", [])) for t in schema.get("tabs", []))
            n_ctrls = len(schema.get("controls", [])) + sum(len(t.get("controls", [])) for t in schema.get("tabs", []))
            tab_names = [t["name"] for t in schema.get("tabs", [])]
            tab_str = f" | abas={tab_names}" if tab_names else ""
            sub_str = f" | {n_subs} sub-diálogos" if n_subs else ""
            append_log(f"- `[{idx:02d}]` **[{grp}]** `{item_text}` → `{dtitle}` ({n_ctrls} ctrls{tab_str}{sub_str})")
        else:
            print("SEM DIALOGO")
            append_log(f"- `[{idx:02d}]` **[{grp}]** `{item_text}` → *Sem diálogo detectado*")

        drv.cancel_all()
        drv.ensure_project_open()

        results_by_key[key] = rec
        save_checkpoint(ordered_keys, project_name, results_by_key)

    payload = save_checkpoint(ordered_keys, project_name, results_by_key)
    print("\n=== CRAWL DE CONFIGURAÇÕES CONCLUÍDO! ===")
    print(json.dumps(payload["resumo"], ensure_ascii=False, indent=2))
    print("Schema salvo em:", OUT_SCHEMA)
    print("Log salvo em:", OUT_LOG)
    append_log(f"\n### Concluído em `{now_str()}`\n```json\n{json.dumps(payload['resumo'], ensure_ascii=False, indent=2)}\n```\n")


if __name__ == "__main__":
    fresh_flag = "--fresh" in sys.argv
    try:
        crawl_configs(fresh=fresh_flag)
    except EmergencyStop as e:
        print(f"\n[PARADA DE EMERGÊNCIA] {e} — Progresso salvo em {OUT_SCHEMA}!")
        append_log(f"\n> **[PARADA DE EMERGÊNCIA em `{now_str()}`]**: {e}\n")
        sys.exit(2)
    except ProjectClosedError as e:
        print(f"\n[PROJETO FECHADO DETECTADO] {e} — Interrompido com segurança! Progresso salvo em {OUT_SCHEMA}.")
        append_log(f"\n> **[PROJETO FECHADO em `{now_str()}`]**: {e}\n")
        sys.exit(3)

