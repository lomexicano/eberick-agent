"""
Inspect all 3 steps of AltoQi Eberick's 'Nova edificação' wizard (Ctrl+Alt+N),
including filling Step 2 ('Propriedades da edificação') and capturing Step 3 ('Pavimentos').
"""
import json
import os
import sys
import win32gui
from pywinauto import mouse
from pywinauto.keyboard import send_keys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
OUT_FILE = os.path.join(SCHEMAS_DIR, "nova_edificacao_schema.json")
sys.path.insert(0, ROOT_DIR)

from core.driver import EberickDriver, safe_sleep, get_win_text


def find_wizard(drv):
    for h, t, c in drv.list_dialogs():
        if "nova edifica" in t.lower():
            return (h, t, c)
    return None


def set_qt_prop(qw, label_name, val, is_combo=False):
    items = qw.descendants(control_type="TreeItem")
    for i, it in enumerate(items):
        if (it.window_text() or "").strip().lower() == label_name.lower() and i + 1 < len(items):
            vr = items[i + 1].rectangle()
            mouse.click(coords=(vr.left + 40, vr.mid_point().y))
            safe_sleep(0.25)
            if is_combo:
                cbs = qw.descendants(control_type="ComboBox")
                if cbs:
                    try:
                        cbs[0].expand()
                        safe_sleep(0.25)
                        opts = [x.window_text() for x in cbs[0].descendants(control_type="ListItem")]
                        print(f"    Combo '{label_name}' ({len(opts)} opções): {opts[:10]}")
                        matched = False
                        for x in cbs[0].descendants(control_type="ListItem"):
                            if val.lower() in (x.window_text() or "").lower():
                                xr = x.rectangle()
                                mouse.click(coords=(xr.mid_point().x, xr.mid_point().y))
                                matched = True
                                break
                        if not matched:
                            # Fallback: type prefix + Enter
                            send_keys(val + "{ENTER}", with_spaces=True, pause=0.02)
                        safe_sleep(0.25)
                    except Exception as e:
                        print(f"    [aviso] Combo '{label_name}': {e}")
                        send_keys(val + "{ENTER}", with_spaces=True, pause=0.02)
                        safe_sleep(0.25)
            else:
                send_keys("{END}+{HOME}{BACKSPACE}" + val + "{ENTER}", with_spaces=True, pause=0.015)
                safe_sleep(0.2)
            return True
    return False


def inspect():
    drv = EberickDriver().connect(quiet=True)
    # Close any lingering popup first (e.g. previous QMessageBox!)
    for h, t, c in drv.list_dialogs():
        sc = drv.dump_dialog_schema(h, crawl_tabs=False)
        txts = [x.get("text") for x in sc.get("controls", []) if x.get("text")]
        print("Fechando diálogo pendente:", t, txts)
        drv.close_dialog(h)
    drv.cancel_all()
    drv.focus()

    send_keys("^%n", pause=0.05)
    safe_sleep(0.8)

    # Handle 'Salvar as alterações?' if any
    for h, t, c in drv.list_dialogs():
        if "nova edifica" not in t.lower():
            drv._confirm_followup_popups(0, accept_yes=False)
            safe_sleep(0.5)

    wiz = find_wizard(drv)
    if not wiz:
        print("Wizard não abriu! Diálogos:", drv.list_dialogs())
        return
    dh, title, _ = wiz
    steps = []

    # STEP 1
    print(f"\n=== STEP 1: {title} ===")
    s1 = drv.dump_qt_dialog_schema(dh)
    s1.pop("_subdialog_btn_hwnds", None)
    qw = drv.app_uia.window(handle=dh)
    edits = qw.descendants(control_type="Edit")
    r = edits[0].rectangle()
    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
    safe_sleep(0.1)
    send_keys("{END}+{HOME}{BACKSPACE}Teste_Wizard_CLI", pause=0.02)
    safe_sleep(0.2)
    steps.append({"step": 1, "schema": s1})

    for b in qw.descendants(control_type="Button"):
        if "avançar" in (b.window_text() or "").lower():
            b.click_input()
            break
    safe_sleep(0.6)

    # STEP 2
    print(f"\n=== STEP 2: {get_win_text(dh)} ===")
    s2 = drv.dump_qt_dialog_schema(dh)
    s2.pop("_subdialog_btn_hwnds", None)
    steps.append({"step": 2, "schema": s2})

    # Test clicking Avançar on empty Step 2 to see exact mandatory-field error message!
    qw = drv.app_uia.window(handle=dh)
    for b in qw.descendants(control_type="Button"):
        if "avançar" in (b.window_text() or "").lower():
            b.click_input()
            break
    safe_sleep(0.5)
    for h, t, c in drv.list_dialogs():
        if h != dh:
            sc = drv.dump_dialog_schema(h, crawl_tabs=False)
            txts = [x.get("text") for x in sc.get("controls", []) if x.get("text")]
            print("  Mensagem passo 2 vazio:", t, txts)
            steps[1]["empty_validation_popup"] = {"title": t, "texts": txts}
            drv.close_dialog(h)
            safe_sleep(0.25)

    # Fill required Step 2 metadata fields
    qw = drv.app_uia.window(handle=dh)
    set_qt_prop(qw, "Nome do empreendimento", "Teste CLI", is_combo=False)
    set_qt_prop(qw, "Tipo", "Residencial", is_combo=True)
    set_qt_prop(qw, "Categoria", "Unifamiliar", is_combo=True)
    set_qt_prop(qw, "Iniciativa", "Privada", is_combo=True)
    set_qt_prop(qw, "País", "Brasil", is_combo=True)
    set_qt_prop(qw, "Estado", "Rio Grande do Sul", is_combo=True)
    set_qt_prop(qw, "Município", "Santa Maria", is_combo=True)
    safe_sleep(0.3)

    for b in qw.descendants(control_type="Button"):
        if "avançar" in (b.window_text() or "").lower():
            b.click_input()
            break
    safe_sleep(0.7)

    # Check if any validation popup opened on Step 2
    for h, t, c in drv.list_dialogs():
        if h != dh:
            sc = drv.dump_dialog_schema(h, crawl_tabs=False)
            txts = [x.get("text") for x in sc.get("controls", []) if x.get("text")]
            print("  Popup após preencher passo 2:", t, txts)
            drv.close_dialog(h)
            safe_sleep(0.25)

    # STEP 3
    print(f"\n=== STEP 3: {get_win_text(dh)} ===")
    s3 = drv.dump_qt_dialog_schema(dh)
    s3.pop("_subdialog_btn_hwnds", None)
    steps.append({"step": 3, "schema": s3})
    print(f"  {len(s3['controls'])} controles no passo 3:")
    for c in s3["controls"]:
        print(f"    {c['control_type']:12s} | {c['class']:20s} | {c['text']!r} | en={c['enabled']} | rect={c['rect']}")

    drv.close_dialog(dh)
    safe_sleep(0.3)

    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump({"steps": steps}, f, ensure_ascii=False, indent=2)
    print("\nSalvo em:", OUT_FILE)


if __name__ == "__main__":
    inspect()
