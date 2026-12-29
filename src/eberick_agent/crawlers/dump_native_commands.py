"""
Reads 100% of AltoQi Eberick's native CAD command-line names ('Linha de comando'),
abbreviations ('Abreviatura'), and shortcut keys ('Tecla') directly from the open
'Teclas de atalho' Win32 dialog and saves them to comandos_nativos_eberick.json.
"""
import ctypes
import json
import os
import sys
import time
import win32gui

LB_GETCOUNT = 0x018B
LB_GETTEXT = 0x0189
LB_GETTEXTLEN = 0x018A
LB_SETCURSEL = 0x0186
LBN_SELCHANGE = 1
WM_COMMAND = 0x0111
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
CB_GETCURSEL = 0x0147
CB_GETLBTEXT = 0x0148
CB_GETLBTEXTLEN = 0x0149

OUT_JSON = r"c:\Users\Eduardo\Desktop\testes eberick\eberick_bridge\comandos_nativos_eberick.json"

def get_text(hwnd):
    n = ctypes.windll.user32.SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0)
    buf = ctypes.create_unicode_buffer(n + 2)
    ctypes.windll.user32.SendMessageW(hwnd, WM_GETTEXT, n + 1, buf)
    return buf.value

def get_lb_items(hwnd):
    cnt = win32gui.SendMessage(hwnd, LB_GETCOUNT, 0, 0)
    items = []
    for i in range(cnt):
        n = win32gui.SendMessage(hwnd, LB_GETTEXTLEN, i, 0)
        buf = ctypes.create_unicode_buffer(n + 2)
        ctypes.windll.user32.SendMessageW(hwnd, LB_GETTEXT, i, buf)
        items.append(buf.value)
    return items

def select_lb(dlg, lb_hwnd, lb_id, idx):
    win32gui.SendMessage(lb_hwnd, LB_SETCURSEL, idx, 0)
    wparam = (LBN_SELCHANGE << 16) | (lb_id & 0xFFFF)
    win32gui.SendMessage(dlg, WM_COMMAND, wparam, lb_hwnd)

def get_combo_current(hwnd):
    idx = win32gui.SendMessage(hwnd, CB_GETCURSEL, 0, 0)
    if idx < 0:
        return ""
    n = win32gui.SendMessage(hwnd, CB_GETLBTEXTLEN, idx, 0)
    buf = ctypes.create_unicode_buffer(n + 2)
    ctypes.windll.user32.SendMessageW(hwnd, CB_GETLBTEXT, idx, buf)
    return buf.value

# Find 'Teclas de atalho' dialog
dlg = win32gui.FindWindow("#32770", "Teclas de atalho")
if not dlg:
    # fallback search
    found = []
    def cb(h, _):
        if win32gui.IsWindowVisible(h) and "teclas de atalho" in win32gui.GetWindowText(h).lower():
            found.append(h)
    win32gui.EnumWindows(cb, None)
    if not found:
        print("ERRO: janela 'Teclas de atalho' não encontrada!")
        sys.exit(1)
    dlg = found[0]

# Inspect all child controls first
children = []
def cb_ch(ch, _):
    cls = win32gui.GetClassName(ch)
    cid = win32gui.GetDlgCtrlID(ch)
    rect = win32gui.GetWindowRect(ch)
    txt = get_text(ch)
    children.append((cid, cls, rect, txt, ch))
win32gui.EnumChildWindows(dlg, cb_ch, None)

print(f"Dialog hwnd={dlg} '{get_text(dlg)}' ({len(children)} children):")
listboxes = []
edits = []
combos = []
for cid, cls, rect, txt, ch in children:
    print(f"  id={cid:5d} cls={cls:12s} rect={rect} txt='{txt}'")
    if cls.lower() == "listbox":
        listboxes.append((rect[0], cid, ch))
    elif cls.lower() == "edit":
        edits.append((rect[1], cid, ch))
    elif cls.lower() == "combobox":
        combos.append((rect[1], cid, ch))

# Sort: left ListBox = Categorias, right ListBox = Comandos; top Edit = Linha de comando, bottom Edit = Abreviatura
listboxes.sort(key=lambda x: x[0])
edits.sort(key=lambda x: x[0])
combos.sort(key=lambda x: x[0])

_, cat_id, cat_hwnd = listboxes[0]
_, cmd_id, cmd_hwnd = listboxes[1]
_, lin_id, lin_hwnd = edits[0]
_, abr_id, abr_hwnd = edits[1]
tecla_hwnd = combos[0][2] if combos else None

cats = get_lb_items(cat_hwnd)
print(f"\nEncontradas {len(cats)} categorias! Lendo todos os comandos...")

all_cmds = []
by_cat = {}
for ci, cname in enumerate(cats):
    select_lb(dlg, cat_hwnd, cat_id, ci)
    cmds = get_lb_items(cmd_hwnd)
    cat_list = []
    for mi, mname in enumerate(cmds):
        select_lb(dlg, cmd_hwnd, cmd_id, mi)
        linha = get_text(lin_hwnd).strip()
        abrev = get_text(abr_hwnd).strip()
        tecla = get_combo_current(tecla_hwnd).strip() if tecla_hwnd else ""
        rec = {
            "categoria": cname,
            "comando": mname,
            "linha_de_comando": linha,
            "abreviatura": abrev,
            "tecla": tecla,
        }
        all_cmds.append(rec)
        cat_list.append(rec)
    by_cat[cname] = cat_list

payload = {
    "total_categorias": len(cats),
    "total_comandos": len(all_cmds),
    "comandos_com_linha": sum(1 for c in all_cmds if c["linha_de_comando"]),
    "categorias": cats,
    "comandos": all_cmds,
}
os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
with open(OUT_JSON, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)

print(f"\n=== EXTRAÇÃO CONCLUÍDA! ===")
print(f"Categorias: {len(cats)} | Total comandos: {len(all_cmds)} | Com linha_de_comando: {payload['comandos_com_linha']}")
print("Categorias:", cats)
print("\n--- Amostra: Escadas, Pilares, Vigas, Lajes, Fundações ---")
for target_cat in ("Escadas", "Pilares", "Vigas", "Lajes", "Fundações", "Estrutura", "Análise"):
    if target_cat in by_cat:
        print(f"\n[{target_cat}] ({len(by_cat[target_cat])} comandos):")
        for r in by_cat[target_cat][:12]:
            print(f"  {r['comando']:42s} | cmd='{r['linha_de_comando']}' | abrev='{r['abreviatura']}' | tecla='{r['tecla']}'")

