"""
Full mapping & live validation of Nova edificação Step 1 + Step 2:
  - Step 1: test changing 'Criar em' directory to prj\, setting Nome, reading Modelo options
  - Step 2: map ALL dropdown option lists (Tipo, Categoria[Residencial], Iniciativa, País, Estado, Município[Acre])
            and validate filling every mandatory field with the user's defaults:
              Tipo='Residencial', Categoria='Multifamiliar', Iniciativa='Privada',
              País='Brasil', Estado='Acre (AC)', Município='Acrelândia'
  - Stops cleanly on Step 2 (does NOT advance to Step 3 yet!) and closes via Cancelar.
"""
import ctypes
import json
import os
import sys
import win32gui
import win32process
from pywinauto import mouse
from pywinauto.keyboard import send_keys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMAS_DIR = os.path.join(ROOT_DIR, "schemas")
OUT_FILE = os.path.join(SCHEMAS_DIR, "nova_edificacao_step1_step2.json")
TEST_DIR = r"c:\Users\Eduardo\Desktop\testes eberick\prj"
sys.path.insert(0, ROOT_DIR)

from core.driver import EberickDriver, safe_sleep, WM_SETTEXT, BM_CLICK, user32


def read_prop_table(qw):
    its = qw.descendants(control_type="TreeItem")
    pairs = {}
    for i in range(0, len(its) - 1, 2):
        k = (its[i].window_text() or "").strip()
        v = (its[i + 1].window_text() or "").strip()
        if k:
            pairs[k] = v
    return pairs


def find_val_item(qw, label):
    its = qw.descendants(control_type="TreeItem")
    for i, it in enumerate(its):
        if (it.window_text() or "").strip().lower() == label.lower() and i + 1 < len(its):
            return its[i + 1]
    return None


def find_qt_popups(drv, dh):
    pops = []
    win32gui.EnumWindows(
        lambda h, _: pops.append(h)
        if win32gui.IsWindowVisible(h)
        and win32process.GetWindowThreadProcessId(h)[1] == drv.pid
        and h not in (drv.main_hwnd, dh)
        and win32gui.GetClassName(h) == "Qt672QWindowPopupDropShadowSaveBits"
        else None,
        None,
    )
    return pops


def select_qt_prop_dropdown(drv, dh, qw, label, target_substr):
    """Click value cell in QtPropertyEditorView -> read popup ListItems -> select target item."""
    vi = find_val_item(qw, label)
    if vi is None:
        raise RuntimeError(f"Propriedade '{label}' não encontrada na tabela do Passo 2.")
    r = vi.rectangle()
    mouse.click(coords=(r.left + 40, r.mid_point().y))
    safe_sleep(0.3)

    pops = find_qt_popups(drv, dh)
    if not pops:
        # Retry click slightly closer to right edge if needed
        mouse.click(coords=(r.right - 20, r.mid_point().y))
        safe_sleep(0.3)
        pops = find_qt_popups(drv, dh)
    if not pops:
        raise RuntimeError(f"Popup dropdown de '{label}' não abriu.")

    pw = drv.app_uia.window(handle=pops[0])
    litems = pw.descendants(control_type="ListItem")
    options = [(it.window_text() or "").strip() for it in litems if (it.window_text() or "").strip()]

    chosen = None
    needle = target_substr.strip().lower()
    # Exact match first, then substring match
    for exact in (True, False):
        for it in litems:
            txt = (it.window_text() or "").strip()
            if (txt.lower() == needle) if exact else (needle in txt.lower()):
                ir = it.rectangle()
                # If item is visible inside popup rect, click it; else scroll/select via keyboard
                pr = pw.rectangle()
                if pr.top <= ir.mid_point().y <= pr.bottom and ir.height() > 2:
                    mouse.click(coords=(ir.mid_point().x, ir.mid_point().y))
                else:
                    it.select()
                    send_keys("{ENTER}", pause=0.05)
                chosen = txt
                break
        if chosen:
            break

    if not chosen:
        send_keys("{ESC}", pause=0.05)
        raise ValueError(f"Opção '{target_substr}' não encontrada em '{label}'. Opções: {options[:15]}")
    safe_sleep(0.25)
    return {"options_count": len(options), "options": options, "selected": chosen}


def main():
    drv = EberickDriver().connect(quiet=True)
    drv.cancel_all()
    drv.focus()

    send_keys("^%n", pause=0.05)
    safe_sleep(0.8)
    for h, t, c in drv.list_dialogs():
        if "nova edifica" not in t.lower():
            drv._confirm_followup_popups(0, accept_yes=False)
            safe_sleep(0.5)

    wiz = [x for x in drv.list_dialogs() if "nova edifica" in x[1].lower()]
    if not wiz:
        raise RuntimeError("Wizard Nova edificação não abriu.")
    dh = wiz[0][0]
    qw = drv.app_uia.window(handle=dh)

    report = {"step1": {}, "step2": {"dropdowns": {}}}

    # --- STEP 1: Test changing 'Criar em' directory to TEST_DIR ---
    path_lbl = None
    for t in qw.descendants(control_type="Text"):
        txt = (t.window_text() or "").strip()
        if ":\\" in txt:
            path_lbl = t
            report["step1"]["default_dir"] = txt
            break

    if path_lbl:
        before = {h for h, _, _ in drv.list_dialogs()}
        r = path_lbl.rectangle()
        mouse.click(coords=(r.left + 30, r.mid_point().y))
        safe_sleep(0.6)
        new_dlgs = [(h, t, c) for h, t, c in drv.list_dialogs() if h not in before]
        if new_dlgs:
            fh, ft, _ = new_dlgs[0]
            # Set Edit id=1152 ('Pasta:') to TEST_DIR and click id=1 ('Selecionar pasta')
            ed_h = drv._find_visible_ctrl(fh, 1152)
            user32.SendMessageW(ed_h, WM_SETTEXT, 0, ctypes.c_wchar_p(TEST_DIR))
            safe_sleep(0.15)
            ok_h = win32gui.GetDlgItem(fh, 1)
            win32gui.PostMessage(ok_h, BM_CLICK, 0, 0)
            safe_sleep(0.5)
            # Re-read Step 1 path label to confirm change!
            for t in qw.descendants(control_type="Text"):
                txt = (t.window_text() or "").strip()
                if ":\\" in txt:
                    report["step1"]["changed_dir_verified"] = txt
                    print("Diretório alterado em Step 1:", txt)
                    break

    # Fill Name on Step 1
    ed = qw.descendants(control_type="Edit")[0]
    r = ed.rectangle()
    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
    safe_sleep(0.1)
    send_keys("{END}+{HOME}{BACKSPACE}Teste_Step1_Step2", pause=0.015)
    safe_sleep(0.2)

    # Read Modelo ComboBox options
    cbs = qw.descendants(control_type="ComboBox")
    if cbs:
        cbs[0].expand()
        safe_sleep(0.25)
        report["step1"]["modelo_options"] = [x.window_text() for x in cbs[0].descendants(control_type="ListItem")]
        cbs[0].collapse()
        safe_sleep(0.15)

    # Advance to Step 2
    for b in qw.descendants(control_type="Button"):
        if "avançar" in (b.window_text() or "").lower():
            b.click_input()
            break
    safe_sleep(0.7)

    # --- STEP 2: Fill all mandatory fields with user's defaults & verify ---
    qw = drv.app_uia.window(handle=dh)

    # 1. Nome do empreendimento
    v_nome = find_val_item(qw, "Nome do empreendimento")
    r = v_nome.rectangle()
    mouse.click(coords=(r.left + 40, r.mid_point().y))
    safe_sleep(0.2)
    send_keys("Teste_Step1_Step2", with_spaces=True, pause=0.015)
    safe_sleep(0.15)

    # 2. Dropdowns in exact dependency order!
    for lbl, val in [
        ("Tipo", "Residencial"),
        ("Categoria", "Multifamiliar"),
        ("Iniciativa", "Privada"),
        ("País", "Brasil"),
        ("Estado", "Acre (AC)"),
        ("Município", "Acrelândia"),
    ]:
        res = select_qt_prop_dropdown(drv, dh, qw, lbl, val)
        report["step2"]["dropdowns"][lbl] = {
            "selected": res["selected"],
            "options_count": res["options_count"],
            "options_sample": res["options"][:30],
        }
        print(f"  [OK] {lbl:12s} -> {res['selected']!r} ({res['options_count']} opções)")

    # Click neutral label (e.g. 'ID') to commit last editor, then read back FULL table
    v_id = find_val_item(qw, "ID")
    if v_id:
        r = v_id.rectangle()
        mouse.click(coords=(r.left + 20, r.mid_point().y))
        safe_sleep(0.2)

    final_table = read_prop_table(qw)
    report["step2"]["validated_table"] = final_table
    print("\n=== TABELA VALIDADA NO PASSO 2 (SEM AVANÇAR) ===")
    print(json.dumps(final_table, ensure_ascii=False, indent=2))

    # Stop here and close via Cancelar (do NOT advance to Step 3 yet!)
    drv.close_dialog(dh)
    safe_sleep(0.3)

    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\nSchema salvo em:", OUT_FILE)


if __name__ == "__main__":
    main()
