"""
Crawl all floor & building management dialogs in AltoQi Eberick's 'Edificação' dock panel:
  - Propriedades dos pavimentos... (+ Localização... sub-dialog)
  - Propriedades da edificação...
  - Propriedades do pavimento...
  - Novo pavimento acima... / Novo pavimento abaixo...
  - Inserir nível intermediário...
  - Copiar croqui...
  - Copiar níveis intermediários...

Saves complete schema to eberick_cli/schemas/edificacao_schema.json.
Always closes every dialog via Cancelar (never modifies project state).
"""
import json
import os
import sys
import win32gui
import win32process
from pywinauto import mouse
from pywinauto.keyboard import send_keys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
OUT_SCHEMA = os.path.join(SCHEMAS_DIR, "edificacao_schema.json")
sys.path.insert(0, ROOT_DIR)

from core.driver import EberickDriver, safe_sleep, BM_CLICK, get_win_text


def read_listview_rows(app_w32, hwnd):
    """Extract all rows/columns from a Win32 SysListView32 (e.g. Propriedades dos pavimentos table!)."""
    try:
        lv = app_w32.window(handle=hwnd).wrapper_object()
        cols = [c.get("text", "") for c in lv.columns()] if hasattr(lv, "columns") else []
        n_rows = lv.item_count()
        n_cols = max(len(cols), 1)
        rows = []
        for r in range(n_rows):
            row = []
            for c in range(n_cols):
                try:
                    row.append(lv.get_item(r, c).text())
                except Exception:
                    row.append("")
            rows.append(row)
        return {"columns": cols, "rows": rows}
    except Exception as e:
        return {"error": str(e)}


def open_edificacao_menu_item(drv, source, item_text, floor_name="Laje 1"):
    drv.ensure_project_open()
    drv.cancel_all()
    drv.focus()

    tv_uia = drv.app_uia.window(handle=drv.tree_hwnd)
    floor_rect = None
    for ti in tv_uia.descendants(control_type="TreeItem"):
        if (ti.window_text() or "").strip().lower() == floor_name.lower():
            floor_rect = ti.rectangle()
            break
    if not floor_rect:
        raise RuntimeError(f"Pavimento '{floor_name}' não encontrado na árvore Edificação.")

    before = {h for h, _, _ in drv.list_dialogs()}

    if source == "context":
        mouse.right_click(coords=(floor_rect.mid_point().x, floor_rect.mid_point().y))
    else:
        # Select floor first, then click OWL_Window:F toolbar button
        mouse.click(coords=(floor_rect.mid_point().x, floor_rect.mid_point().y))
        safe_sleep(0.2)
        p1 = win32gui.GetParent(drv.tree_hwnd)
        tb = []
        win32gui.EnumChildWindows(p1, lambda c, _: tb.append(c) if win32gui.GetClassName(c) == "OWL_Window:F" else None, None)
        l, t, r, b = win32gui.GetWindowRect(tb[0])
        dx = {"props": 46, "tools": 78, "new": 110}[source]
        mouse.click(coords=(l + dx, (t + b) // 2))

    safe_sleep(0.35)
    popups = []
    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            _, p = win32process.GetWindowThreadProcessId(h)
            if p == drv.pid and win32gui.GetClassName(h) in ("#32768", "Qt672QWindowPopupDropShadowSaveBits"):
                popups.append(h)
    win32gui.EnumWindows(cb, None)
    if not popups:
        return None

    clicked = False
    for mi in drv.app_uia.window(handle=popups[0]).descendants(control_type="MenuItem"):
        txt = (mi.window_text() or "").strip()
        if txt.lower() == item_text.lower() or item_text.lower() in txt.lower():
            r = mi.rectangle()
            mouse.click(coords=(r.mid_point().x, r.mid_point().y))
            clicked = True
            break
    if not clicked:
        send_keys("{ESC}", pause=0.05)
        return None

    safe_sleep(0.55)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    return new_dlgs[0] if new_dlgs else None


def crawl():
    drv = EberickDriver().connect(quiet=True)
    drv.ensure_project_open()

    targets = [
        ("props", "Propriedades dos pavimentos..."),
        ("props", "Propriedades da edificação..."),
        ("context", "Propriedades do pavimento..."),
        ("new", "Novo pavimento acima..."),
        ("new", "Novo pavimento abaixo..."),
        ("tools", "Inserir nível intermediário..."),
        ("tools", "Copiar croqui..."),
        ("tools", "Copiar níveis intermediários..."),
    ]

    results = []
    for src, item in targets:
        print(f"-> [{src}] '{item}' ... ", end="", flush=True)
        info = open_edificacao_menu_item(drv, src, item)
        if not info:
            print("SEM DIALOGO")
            continue
        dh, dt, dc = info
        schema = drv.dump_dialog_schema(dh, crawl_tabs=True)
        sub_btns = schema.pop("_subdialog_btn_hwnds", [])

        # Also extract any SysListView32 / custom grids inside the dialog!
        listviews = []
        def cb_lv(ch, _):
            if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysListView32":
                listviews.append({"id": win32gui.GetDlgCtrlID(ch), "data": read_listview_rows(drv.app_w32, ch)})
        win32gui.EnumChildWindows(dh, cb_lv, None)
        if listviews:
            schema["listviews"] = listviews

        # Check all pushbuttons for sub-dialogs (e.g. 'Localização...', 'Inserir...', etc.)
        subdialogs = []
        extra_btns = []
        def cb_btn(ch, _):
            if win32gui.IsWindowVisible(ch) and win32gui.IsWindowEnabled(ch) and win32gui.GetClassName(ch).lower() == "button":
                txt = get_win_text(ch).replace("&", "").strip()
                if any(k in txt.lower() for k in ("localiza", "opções", "opcoes", "avançado", "avancado")):
                    extra_btns.append({"id": win32gui.GetDlgCtrlID(ch), "text": txt, "hwnd": ch, "enabled": True})
        win32gui.EnumChildWindows(dh, cb_btn, None)

        for sb in sub_btns + extra_btns:
            if not sb["enabled"]:
                continue
            st = sb["text"].lower()
            if any(b in st for b in ("excluir", "apagar", "remover", "ajuda", "abrir", "salvar")):
                continue
            before_sub = {h for h, _, _ in drv.list_dialogs()}
            win32gui.PostMessage(sb["hwnd"], BM_CLICK, 0, 0)
            safe_sleep(0.45)
            new_subs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before_sub]
            if new_subs:
                sh, stitle, _ = new_subs[0]
                sschema = drv.dump_dialog_schema(sh, crawl_tabs=True)
                sschema.pop("_subdialog_btn_hwnds", None)
                subdialogs.append({"trigger_button": sb["text"], "trigger_id": sb["id"], "dialogo": sschema})
                print(f"\n     └─ SUB '{stitle}' via '{sb['text']}' ({len(sschema['controls'])} ctrls)", end="")
                drv.close_dialog(sh)
                safe_sleep(0.2)

        print(f" DIALOGO '{dt}' ({len(schema['controls'])} ctrls, {len(listviews)} listviews, {len(subdialogs)} subs)")
        drv.close_dialog(dh)
        safe_sleep(0.25)
        results.append({
            "source": src,
            "menu_item": item,
            "dialogo": schema,
            "subdialogos": subdialogs,
        })

    with open(OUT_SCHEMA, "w", encoding="utf-8") as f:
        json.dump({"edificacao_dialogs": results}, f, ensure_ascii=False, indent=2)
    print("\nSalvo em:", OUT_SCHEMA)


if __name__ == "__main__":
    crawl()

