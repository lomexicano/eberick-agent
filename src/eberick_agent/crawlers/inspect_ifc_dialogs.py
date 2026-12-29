"""
Map the IFC / Modelos 3D dialogs in AltoQi Eberick 2026:
  1. Arquivo -> Interoperabilidade BIM -> Opções modelos 3D...
  2. Arquivo -> Interoperabilidade BIM -> Exportar modelo 3D...
  3. Edificação -> Modelos 3D (right-click) -> Vincular... + select sample IFC -> inspect follow-up dialog(s)!

Saves complete schema to eberick_cli/schemas/ifc_schema.json.
"""
import ctypes
import json
import os
import sys
import time
import win32gui
import win32process
from pywinauto import mouse
from pywinauto.keyboard import send_keys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
OUT_FILE = os.path.join(SCHEMAS_DIR, "ifc_schema.json")
SAMPLE_IFC = os.path.join(ROOT_DIR, "workflows", "Exemplo de IFC de arquitetura.ifc")
sys.path.insert(0, ROOT_DIR)

from core.driver import EberickDriver, safe_sleep, WM_SETTEXT, BM_CLICK, user32


def open_arquivo_bim_item(drv, item_substr):
    drv.cancel_all()
    drv.focus()
    before = {h for h, _, _ in drv.list_dialogs()}
    mouse.click(coords=(44, 48))
    safe_sleep(0.35)
    for ph in drv._find_qt_popups():
        for mi in drv.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
            if "interoperabilidade" in (mi.window_text() or "").lower():
                r = mi.rectangle()
                mouse.move(coords=(r.mid_point().x, r.mid_point().y))
                break
    safe_sleep(0.35)
    clicked = False
    for ph in drv._find_qt_popups():
        for mi in drv.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
            if item_substr.lower() in (mi.window_text() or "").lower():
                r = mi.rectangle()
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                clicked = True
                break
        if clicked:
            break
    if not clicked:
        send_keys("{ESC}{ESC}", pause=0.05)
        return None
    safe_sleep(0.6)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    return new_dlgs[0] if new_dlgs else None


def main():
    drv = EberickDriver().connect(quiet=True)
    drv.ensure_project_open()
    out = {}

    # 1. Opções modelos 3D...
    info = open_arquivo_bim_item(drv, "Opções modelos 3D")
    if info:
        dh, dt, dc = info
        sc = drv.dump_dialog_schema(dh, crawl_tabs=True)
        sc.pop("_subdialog_btn_hwnds", None)
        out["opcoes_modelos_3d"] = sc
        print(f"1. Opções modelos 3D -> '{dt}' ({dc}, {len(sc.get('controls', []))} ctrls, {len(sc.get('tabs', []))} abas)")
        drv.close_dialog(dh)
        safe_sleep(0.3)

    # 2. Exportar modelo 3D...
    info = open_arquivo_bim_item(drv, "Exportar modelo 3D")
    if info:
        dh, dt, dc = info
        sc = drv.dump_dialog_schema(dh, crawl_tabs=True)
        sc.pop("_subdialog_btn_hwnds", None)
        out["exportar_modelo_3d"] = sc
        print(f"2. Exportar modelo 3D -> '{dt}' ({dc}, {len(sc.get('controls', []))} ctrls, {len(sc.get('tabs', []))} abas)")
        drv.close_dialog(dh)
        safe_sleep(0.3)

    # 3. Modelos 3D (right-click) -> Vincular...
    drv.cancel_all()
    drv.focus()
    tv_uia = drv.app_uia.window(handle=drv.tree_hwnd)
    m3d_rect = None
    for ti in tv_uia.descendants(control_type="TreeItem"):
        if (ti.window_text() or "").strip().lower() == "modelos 3d":
            m3d_rect = ti.rectangle()
            break
    if not m3d_rect:
        raise RuntimeError("Nó 'Modelos 3D' não encontrado na árvore Edificação.")

    before = {h for h, _, _ in drv.list_dialogs()}
    mouse.right_click(coords=(m3d_rect.mid_point().x, m3d_rect.mid_point().y))
    safe_sleep(0.35)
    pops = []
    win32gui.EnumWindows(
        lambda h, _: pops.append(h)
        if win32gui.IsWindowVisible(h)
        and win32process.GetWindowThreadProcessId(h)[1] == drv.pid
        and win32gui.GetClassName(h) in ("#32768", "Qt672QWindowPopupDropShadowSaveBits")
        else None,
        None,
    )
    for ph in pops:
        for mi in drv.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
            if (mi.window_text() or "").strip().lower() == "vincular...":
                r = mi.rectangle()
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                break
    safe_sleep(0.6)
    new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
    print(f"3. Vincular... abriu: {new_dlgs}")
    if new_dlgs:
        dh, dt, dc = new_dlgs[0]
        sc = drv.dump_dialog_schema(dh, crawl_tabs=True)
        sc.pop("_subdialog_btn_hwnds", None)
        out["vincular_dialog_1"] = sc
        print(f"   Dialog 1: '{dt}' ({dc}, {len(sc.get('controls', []))} ctrls)")

        # If it's a File Open dialog (#32770), feed SAMPLE_IFC and inspect Dialog 2!
        if dc == "#32770" and ("abrir" in dt.lower() or "vincular" in dt.lower() or "selecionar" in dt.lower()):
            before2 = {h for h, _, _ in drv.list_dialogs()}
            drv._fill_file_dialog(dh, SAMPLE_IFC, confirm=True)
            # Wait up to 8s for IFC config dialog (or progress + config dialog)
            end = time.time() + 10.0
            dlg2 = None
            while time.time() < end:
                cur = [(h, t, c) for h, t, c in drv.list_dialogs() if h != dh]
                if cur:
                    dlg2 = cur[0]
                    # Skip transient progress bar if any
                    if "aguarde" not in dlg2[1].lower() and "lendo" not in dlg2[1].lower():
                        break
                safe_sleep(0.35)
            if dlg2:
                h2, t2, c2 = dlg2
                sc2 = drv.dump_dialog_schema(h2, crawl_tabs=True)
                sc2.pop("_subdialog_btn_hwnds", None)
                out["vincular_dialog_2"] = sc2
                print(f"   Dialog 2 após selecionar IFC: '{t2}' ({c2}, {len(sc2.get('controls', []))} ctrls)")
                for ctrl in sc2.get("controls", [])[:40]:
                    print("     ", ctrl.get("control_type") or ctrl.get("class"), "| id=", ctrl.get("id"), "|", repr(ctrl.get("label", ctrl.get("text", ""))), "| val=", repr(ctrl.get("value", ctrl.get("items", "")))[:60])
                drv.close_dialog(h2)
            else:
                print("   Nenhum Dialog 2 apareceu em 10s! Diálogos atuais:", drv.list_dialogs())
        else:
            for ctrl in sc.get("controls", [])[:40]:
                print("     ", ctrl.get("control_type") or ctrl.get("class"), "| id=", ctrl.get("id"), "|", repr(ctrl.get("label", ctrl.get("text", ""))), "| val=", repr(ctrl.get("value", ctrl.get("items", "")))[:60])
            drv.close_dialog(dh)

    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\nSalvo em:", OUT_FILE)


if __name__ == "__main__":
    main()

