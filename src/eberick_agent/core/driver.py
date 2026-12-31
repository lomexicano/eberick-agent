"""
Core pywinauto + Win32 bridge driver for AltoQi Eberick 2026.

Hybrid backend strategy (proven by live introspection):
  - UIA backend  : Qtitan::RibbonStatusBar (live QLabel CAD prompt + QLineEdit command input +
                   QToolButton osnap/zoom controls) & QTabBar (floor tabs).
  - Win32 backend: #32770 MFC dialogs (stable DlgCtrlIDs, ComboBox/ListBox/Edit/CheckBox) &
                   SysTreeView32 (id=101) inside the 'Edificação' panel.

Emergency stops (checked continuously):
  - Ctrl + Shift + Q
  - Ctrl + C
  - Move mouse cursor to top-left corner (0, 0)
"""
import ctypes
import os
import time
import win32gui
import win32con
import win32process
from pywinauto import Application, mouse
from pywinauto.keyboard import send_keys

WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
EN_CHANGE = 0x0300
EN_UPDATE = 0x0400
BM_GETCHECK = 0x00F0
BM_CLICK = 0x00F5
CB_GETCOUNT = 0x0146
CB_GETCURSEL = 0x0147
CB_GETLBTEXT = 0x0148
CB_GETLBTEXTLEN = 0x0149
CB_SETCURSEL = 0x014E
CBN_SELCHANGE = 1
CBS_OWNERDRAWFIXED = 0x0010
CBS_OWNERDRAWVARIABLE = 0x0020
CBS_HASSTRINGS = 0x0200
LB_SETSEL = 0x0185
LB_SETCURSEL = 0x0186
LB_GETCOUNT = 0x018B
LB_GETTEXT = 0x0189
LB_GETTEXTLEN = 0x018A
LBN_SELCHANGE = 1
LBS_OWNERDRAWFIXED = 0x0010
LBS_OWNERDRAWVARIABLE = 0x0020
LBS_HASSTRINGS = 0x0040

VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_Q = 0x51
VK_C = 0x43

user32 = ctypes.windll.user32

class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

class EmergencyStop(Exception):
    pass

class ProjectClosedError(Exception):
    pass

def check_abort():
    if (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) and (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000) and (user32.GetAsyncKeyState(VK_Q) & 0x8000):
        raise EmergencyStop("ABORTADO: Ctrl+Shift+Q pressionado!")
    if (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) and (user32.GetAsyncKeyState(VK_C) & 0x8000):
        raise EmergencyStop("ABORTADO: Ctrl+C pressionado!")
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)) and pt.x <= 2 and pt.y <= 2:
        raise EmergencyStop("ABORTADO: cursor no canto superior esquerdo (0, 0)!")

def safe_sleep(sec):
    end = time.time() + sec
    while time.time() < end:
        check_abort()
        time.sleep(min(0.05, max(0.0, end - time.time())))

def get_win_text(hwnd):
    n = user32.SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.SendMessageW(hwnd, WM_GETTEXT, n + 1, buf)
    return buf.value

def get_combo_items(hwnd):
    cnt = win32gui.SendMessage(hwnd, CB_GETCOUNT, 0, 0)
    if cnt <= 0:
        return []
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    is_owner_draw = bool(style & (CBS_OWNERDRAWFIXED | CBS_OWNERDRAWVARIABLE))
    has_strings = bool(style & CBS_HASSTRINGS)
    if is_owner_draw and not has_strings:
        return [f"<owner_drawn_item_{i}>" for i in range(cnt)]
    items = []
    for i in range(cnt):
        n = win32gui.SendMessage(hwnd, CB_GETLBTEXTLEN, i, 0)
        if n <= 0 or n > 4096:
            items.append("")
            continue
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.SendMessageW(hwnd, CB_GETLBTEXT, i, buf)
        items.append(buf.value)
    return items

def get_listbox_items(hwnd, max_items=60):
    cnt = win32gui.SendMessage(hwnd, LB_GETCOUNT, 0, 0)
    if cnt <= 0:
        return []
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    is_owner_draw = bool(style & (LBS_OWNERDRAWFIXED | LBS_OWNERDRAWVARIABLE))
    has_strings = bool(style & LBS_HASSTRINGS)
    if is_owner_draw and not has_strings:
        return [f"<owner_drawn_item_{i}>" for i in range(min(cnt, max_items))]
    items = []
    for i in range(min(cnt, max_items)):
        n = win32gui.SendMessage(hwnd, LB_GETTEXTLEN, i, 0)
        if n <= 0 or n > 4096:
            items.append("")
            continue
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.SendMessageW(hwnd, LB_GETTEXT, i, buf)
        items.append(buf.value)
    return items

def button_subtype(hwnd):
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) & 0x0F
    mapping = {
        0: "PushButton",
        1: "DefPushButton",
        2: "CheckBox",
        3: "AutoCheckBox",
        4: "RadioButton",
        5: "3State",
        6: "Auto3State",
        7: "GroupBox",
        9: "AutoRadioButton",
    }
    return mapping.get(style, f"Button({style})")


class EberickDriver:
    def __init__(self):
        self.pid = None
        self.main_hwnd = None
        self.app_uia = None
        self.app_w32 = None
        self.win_uia = None
        self.status_bar = None
        self.prompt_label = None
        self.cmd_edit = None
        self.tree_hwnd = None

    def connect(self, quiet=False):
        check_abort()
        # Locate main Eberick window (prefer largest Qt672QWindowIcon so QMessageBox alerts are never mistaken for main_hwnd)
        found = []
        def cb(h, _):
            if win32gui.IsWindowVisible(h):
                t = get_win_text(h)
                if "altoqi eberick" in t.lower():
                    cls = win32gui.GetClassName(h)
                    l, top, r, bot = win32gui.GetWindowRect(h)
                    area = max(0, r - l) * max(0, bot - top)
                    _, pid = win32process.GetWindowThreadProcessId(h)
                    # Main window is huge (maximized or > 800x600) and Qt672QWindowIcon
                    found.append((area, cls == "Qt672QWindowIcon", h, pid, t))
        win32gui.EnumWindows(cb, None)
        if not found:
            raise RuntimeError("AltoQi Eberick não encontrado em execução!")
        found.sort(key=lambda x: (x[1], x[0]), reverse=True)
        _, _, self.main_hwnd, self.pid, title = found[0]

        self.app_uia = Application(backend="uia").connect(process=self.pid)
        self.app_w32 = Application(backend="win32").connect(process=self.pid)
        self.win_uia = self.app_uia.window(handle=self.main_hwnd)

        # Locate Qtitan::RibbonStatusBar -> QLabel (prompt) & QLineEdit (command input)
        self.status_bar = self.win_uia.child_window(class_name="Qtitan::RibbonStatusBar")
        self._refresh_status_bar()

        # Locate SysTreeView32 (Edificação) via Win32
        def cb_ch(ch, _):
            if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTreeView32":
                self.tree_hwnd = ch
        win32gui.EnumChildWindows(self.main_hwnd, cb_ch, None)
        if self.tree_hwnd is None:
            # Fallback: Edificação SysTreeView32 exists even when hidden behind 3D 'PAVIMENTOS' dock tab!
            def cb_ch_any(ch, _):
                if self.tree_hwnd is None and win32gui.GetClassName(ch) == "SysTreeView32":
                    self.tree_hwnd = ch
            win32gui.EnumChildWindows(self.main_hwnd, cb_ch_any, None)

        if not quiet:
            print(f"Conectado ao Eberick: pid={self.pid} hwnd={self.main_hwnd} title='{title}'")
            print(f"  Prompt atual: '{self.get_prompt()}' | TreeHWND={self.tree_hwnd}")
        return self

    def get_window_title(self):
        return get_win_text(self.main_hwnd) if self.main_hwnd else ""

    def get_project_name(self):
        """Extract '[Project Name]' from Eberick title bar, or '' if no project is open."""
        t = self.get_window_title()
        if " - [" in t and t.endswith("]"):
            return t.split(" - [", 1)[1][:-1].strip()
        return ""

    def is_project_open(self):
        return bool(self.get_project_name())

    def ensure_project_open(self):
        if not self.is_project_open():
            raise ProjectClosedError(
                f"Projeto fechado no Eberick! Título atual da janela: '{self.get_window_title()}'"
            )

    def open_project(self, prj_path, timeout=20.0):
        """Open a .prj file in Eberick using Ctrl+A ('Abrir projeto estrutural') when no project is open."""
        check_abort()
        if self.is_project_open():
            return self.get_project_name()
        if not os.path.exists(prj_path):
            raise FileNotFoundError(f"Projeto não encontrado: {prj_path}")
        self.focus()
        before = {h for h, _, _ in self.list_dialogs()}
        # Ctrl+A is Eberick's native shortcut for 'Abrir projeto estrutural'
        send_keys("^a", pause=0.05)
        dlg_hwnd = None
        end = time.time() + 5.0
        while time.time() < end:
            check_abort()
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            for h, t, c in new_dlgs:
                if c == "#32770" and "abrir" in t.lower():
                    dlg_hwnd = h
                    break
            if dlg_hwnd:
                break
            safe_sleep(0.15)
        if not dlg_hwnd:
            raise RuntimeError("Diálogo 'Abrir' não abriu após Ctrl+A.")

        # Locate the filename Edit control (id=1148 inside ComboBoxEx32/ComboBox, or first visible Edit)
        edit_hwnd = None
        def find_edit(ch, _):
            nonlocal edit_hwnd
            if edit_hwnd is None and win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch).lower() == "edit":
                edit_hwnd = ch
        win32gui.EnumChildWindows(dlg_hwnd, find_edit, None)
        if not edit_hwnd:
            self.close_dialog(dlg_hwnd)
            raise RuntimeError("Campo Edit do diálogo 'Abrir' não encontrado.")

        WM_SETTEXT = 0x000C
        user32.SendMessageW(edit_hwnd, WM_SETTEXT, 0, ctypes.c_wchar_p(prj_path))
        safe_sleep(0.15)
        ok_btn = win32gui.GetDlgItem(dlg_hwnd, 1)
        if ok_btn:
            win32gui.PostMessage(ok_btn, BM_CLICK, 0, 0)
        else:
            send_keys("{ENTER}", pause=0.05)

        # Wait until Eberick title shows ' - [<project>]' and refresh TreeHWND + status bar
        end = time.time() + timeout
        while time.time() < end:
            check_abort()
            if self.is_project_open():
                safe_sleep(1.0)
                self.tree_hwnd = None
                def cb_ch(ch, _):
                    if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTreeView32":
                        self.tree_hwnd = ch
                win32gui.EnumChildWindows(self.main_hwnd, cb_ch, None)
                self._refresh_status_bar()
                return self.get_project_name()
            safe_sleep(0.25)
        raise RuntimeError(f"Timeout aguardando abertura do projeto '{prj_path}'.")

    def _refresh_status_bar(self):
        """Query live QLabel prompt & QLineEdit command input from Qtitan::RibbonStatusBar."""
        texts = self.status_bar.descendants(control_type="Text")
        edits = self.status_bar.descendants(control_type="Edit")
        prompts = [t for t in texts if t.element_info.automation_id != "Coordenadas"]
        self.prompt_label = prompts[0] if prompts else None
        self.cmd_edit = edits[0] if edits else None

    def focus(self):
        check_abort()
        try:
            if win32gui.IsIconic(self.main_hwnd):
                win32gui.ShowWindow(self.main_hwnd, win32con.SW_RESTORE)
            self.win_uia.set_focus()
        except Exception:
            win32gui.SetForegroundWindow(self.main_hwnd)
        safe_sleep(0.15)

    def get_prompt(self):
        check_abort()
        try:
            if self.prompt_label is None:
                self._refresh_status_bar()
            return (self.prompt_label.window_text() or "").strip()
        except Exception:
            try:
                self._refresh_status_bar()
                return (self.prompt_label.window_text() or "").strip()
            except Exception:
                return ""

    def list_croqui_tabs(self):
        check_abort()
        tabs = []
        for tb in self.win_uia.descendants(control_type="Tab"):
            for ti in tb.children(control_type="TabItem"):
                nm = (ti.window_text() or "").strip()
                if nm:
                    tabs.append((nm, ti))
        return tabs

    def select_croqui_tab(self, name_substr):
        self.focus()
        tabs = self.list_croqui_tabs()
        needle = name_substr.strip().lower()
        # Prefer exact match on 'Croqui-<name>' or '<name>' before substring match
        chosen = None
        for nm, ti in tabs:
            if nm.lower() in (needle, f"croqui-{needle}"):
                chosen = (nm, ti)
                break
        if not chosen:
            # Never mistake 'Vigas-Baldrame', 'Forma-Baldrame' or 'Desenho-Baldrame' for 'Croqui-Baldrame'!
            has_explicit_prefix = any(
                needle.startswith(p) for p in ("croqui-", "desenho-", "forma-", "vigas-", "pilares-", "lajes-", "escadas-")
            )
            for nm, ti in tabs:
                nl = nm.lower()
                if has_explicit_prefix:
                    if needle in nl:
                        chosen = (nm, ti)
                        break
                elif nl.startswith("croqui-") and needle in nl:
                    chosen = (nm, ti)
                    break
        if chosen:
            nm, ti = chosen
            already = False
            try:
                already = bool(ti.is_selected())
            except Exception:
                pass
            if not already:
                r = ti.rectangle()
                if r.left > 5 and r.right < 1540 and r.width() > 20 and r.height() > 5:
                    cx = r.left + min(40, r.width() // 3)
                    cy = r.mid_point().y
                    mouse.click(coords=(cx, cy))
                else:
                    try:
                        ti.select()
                    except Exception:
                        pass
                safe_sleep(0.5)
                try:
                    if not bool(ti.is_selected()):
                        return None
                except Exception:
                    pass
            self._refresh_status_bar()
            return nm
        return None

    def open_pavimento_croqui(self, pavimento_name):
        """Open a floor's Croqui window from the 'Edificação' SysTreeView32 panel."""
        check_abort()
        self.ensure_project_open()
        existing = self.select_croqui_tab(pavimento_name)
        if existing:
            return existing
        self.ensure_edificacao_visible()
        if not self.tree_hwnd:
            return None
        try:
            wrapper = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()

            def find_pav_node(node):
                txt = (node.text() or "").strip()
                if txt.lower() == pavimento_name.lower():
                    return node
                if txt.lower() == "pavimentos":
                    try:
                        node.expand()
                        safe_sleep(0.15)
                    except Exception:
                        pass
                for ch in node.children():
                    res = find_pav_node(ch)
                    if res is not None:
                        return res
                return None

            root = wrapper.tree_root() if hasattr(wrapper, "tree_root") else None
            pav_node = None
            while root is not None and pav_node is None:
                pav_node = find_pav_node(root)
                root = root.next_item() if hasattr(root, "next_item") else None

            if pav_node is not None:
                try:
                    pav_node.expand()
                    safe_sleep(0.2)
                except Exception:
                    pass
                target = None
                for ch in pav_node.children():
                    if (ch.text() or "").strip().lower() == "croqui":
                        target = ch
                        break
                if target is not None:
                    self._bring_to_front_maximized()
                    target.ensure_visible()
                    safe_sleep(0.1)
                    target.select()
                    safe_sleep(0.1)
                    try:
                        cr = target.client_rect()
                        sx, sy = win32gui.ClientToScreen(
                            self.tree_hwnd, ((cr.left + cr.right) // 2, (cr.top + cr.bottom) // 2)
                        )
                        mouse.click(coords=(sx, sy))
                        safe_sleep(0.08)
                    except Exception:
                        pass
                    target.select()
                    safe_sleep(0.06)
                    send_keys("{ENTER}", pause=0.05)
                    safe_sleep(0.8)
                    self._refresh_status_bar()
                    return self.select_croqui_tab(pavimento_name) or f"Croqui-{pavimento_name}"
        except Exception as e:
            print(f"  [aviso] Falha ao abrir croqui '{pavimento_name}' pela árvore: {e}")
        return None

    def ensure_edificacao_visible(self):
        """Se a aba lateral 'Edificação' estiver oculta (ex.: sob 'PAVIMENTOS' do Pórtico 3D), ativa-a."""
        if self.tree_hwnd and win32gui.IsWindowVisible(self.tree_hwnd):
            return True
        try:
            self._bring_to_front_maximized()
            dock_tabs = [
                t for t in self.win_uia.descendants(control_type="TabItem")
                if t.rectangle().top > 820 and t.rectangle().left > 1200
            ]
            if dock_tabs:
                dock_tabs.sort(key=lambda t: t.rectangle().left)
                r = dock_tabs[0].rectangle()
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                safe_sleep(0.35)
            def cb_vis(ch, _):
                if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTreeView32":
                    self.tree_hwnd = ch
            win32gui.EnumChildWindows(self.main_hwnd, cb_vis, None)
            return bool(self.tree_hwnd and win32gui.IsWindowVisible(self.tree_hwnd))
        except Exception:
            return False

    def read_edificacao_tree(self):
        check_abort()
        if not self.tree_hwnd:
            return []
        items = []
        try:
            wrapper = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()
            def walk(node, depth=0):
                try:
                    txt = node.text()
                except Exception:
                    txt = ""
                items.append({"depth": depth, "text": txt})
                try:
                    children = node.children()
                except Exception:
                    children = []
                for ch in children:
                    walk(ch, depth + 1)

            if hasattr(wrapper, "roots"):
                for root in wrapper.roots():
                    walk(root, 0)
            elif hasattr(wrapper, "tree_root"):
                root = wrapper.tree_root()
                while root is not None:
                    walk(root, 0)
                    root = root.next_item() if hasattr(root, "next_item") else None
        except Exception as e:
            # Fallback via UIA TreeItems if Win32 TreeViewWrapper fails
            try:
                tv_uia = self.app_uia.window(handle=self.tree_hwnd)
                for ti in tv_uia.descendants(control_type="TreeItem"):
                    txt = (ti.window_text() or "").strip()
                    if txt:
                        items.append({"depth": 0, "text": txt})
            except Exception as e2:
                print(f"  [aviso] Falha ao ler SysTreeView32: {e} / UIA fallback: {e2}")
        return items

    def list_dialogs(self, include_toolbars=False):
        """Return all visible #32770 MFC and Qt672QWindowIcon dialogs owned by Eberick.exe (excluding main window).
        Also detects out-of-process Windows COM File Dialogs (e.g. 'Importar arquivo') whose GW_OWNER is main_hwnd.
        By default excludes Eberick's tiny modeless CAD toolbars (e.g. Straight/Curved 101x54 toolbar with empty title).
        """
        check_abort()
        dlgs = []
        def cb(h, _):
            if h == self.main_hwnd:
                return
            try:
                if win32gui.IsWindowVisible(h):
                    _, p = win32process.GetWindowThreadProcessId(h)
                    owner = win32gui.GetWindow(h, win32con.GW_OWNER)
                    cls = win32gui.GetClassName(h)
                    if p == self.pid and cls in ("#32770", "Qt672QWindowIcon"):
                        title = get_win_text(h)
                        if not include_toolbars and cls == "#32770" and not title.strip():
                            l, t, r, b = win32gui.GetWindowRect(h)
                            if (r - l) <= 180 and (b - t) <= 100:
                                return
                        dlgs.append((h, title, cls))
                    elif owner == self.main_hwnd and cls == "#32770":
                        title = get_win_text(h)
                        dlgs.append((h, title, cls))
            except Exception:
                return
        win32gui.EnumWindows(cb, None)
        return dlgs

    def _clear_cmd_edit(self):
        """Clear QLineEdit WITHOUT ever sending Ctrl+A (Ctrl+A = 'Abrir' in Eberick!)."""
        try:
            # Prefer UIA ValuePattern (zero keyboard shortcuts!)
            if hasattr(self.cmd_edit, "iface_value"):
                self.cmd_edit.iface_value.SetValue("")
                if not (self.cmd_edit.window_text() or ""):
                    return
        except Exception:
            pass
        # Safe fallback: Shift+Home + Backspace (NO Ctrl modifier!)
        cur = self.cmd_edit.window_text() or ""
        if cur:
            send_keys("{END}+{HOME}{BACKSPACE}", pause=0.015)
            safe_sleep(0.05)

    def send_command(self, cmd_text, wait_after=0.45, allow_modeless_titles=("copiar dados", "medir")):
        """Type a native command or coordinate into the bottom QLineEdit and press Enter."""
        check_abort()
        self.ensure_project_open()
        self.focus()
        if self.cmd_edit is None:
            self._refresh_status_bar()
        if self.cmd_edit is None:
            raise RuntimeError("Nenhum croqui aberto no Eberick (caixa de comandos não encontrada). Abra um projeto e um croqui primeiro.")
        r = self.cmd_edit.rectangle()
        if r.width() < 5 or r.height() < 5 or r.left <= 0:
            self._refresh_status_bar()
            if self.cmd_edit is None:
                raise RuntimeError("Nenhum croqui aberto no Eberick (caixa de comandos não encontrada).")
            r = self.cmd_edit.rectangle()
        if r.width() < 5 or r.height() < 5 or r.mid_point().x <= 5 or r.mid_point().y <= 5:
            raise RuntimeError(f"QLineEdit da barra de comandos com retângulo inválido: {r}")

        # Click strictly inside the bottom QLineEdit box
        mouse.click(coords=(r.mid_point().x, r.mid_point().y))
        safe_sleep(0.08)
        self._clear_cmd_edit()
        # Re-verify no unexpected modal dialog intercepted focus before typing
        # (Modeless tool windows like 'Copiar dados (...)' or 'Medir' are intentionally open during CAD input!)
        allowed = tuple((t or "").lower() for t in (allow_modeless_titles or ()))
        blocking = [
            (h, t, c)
            for h, t, c in self.list_dialogs()
            if not any(a in (t or "").lower() for a in allowed)
        ]
        if blocking:
            raise RuntimeError(f"Diálogo inesperado abriu antes de digitar comando ({blocking[0][1]!r}); abortando digitação por segurança.")
        send_keys(cmd_text + "{ENTER}", with_spaces=True, pause=0.015)
        safe_sleep(wait_after)

    def resolve_selection_disambiguation(self, expected_label=None, max_cycles=12):
        """
        Resolve o diálogo modal 'Seleção (1 de N)' que o Eberick exibe quando uma coordenada
        coincide com múltiplos elementos sobrepostos (ex.: Fundação + Viga + Viga).
        Se `expected_label` for informado (ex.: 'Fundação', 'Pilar', 'Viga', 'Nó', 'Barra'),
        avança com '>>' (id=102) até `id=103` coincidir e clica em OK (id=1).
        """
        dlgs = self.list_dialogs()
        sel_dlg = None
        for dh, dt, dc in dlgs:
            if "sele" in (dt or "").lower() and " de " in (dt or "").lower():
                sel_dlg = (dh, dt)
                break
        if not sel_dlg:
            return None
        dh, dt = sel_dlg
        want = (expected_label or "").strip().lower()
        chosen = ""
        for _ in range(max_cycles):
            try:
                lbl_h = win32gui.GetDlgItem(dh, 103)
                chosen = (get_win_text(lbl_h) or "").strip()
            except Exception:
                chosen = ""
            if not want or want in chosen.lower():
                self.click_button(dh, 1)
                safe_sleep(0.25)
                return {"dialog": dt, "selected": chosen}
            try:
                self.click_button(dh, 102)  # >>
                safe_sleep(0.15)
            except Exception:
                break
        # Fallback: confirm current item
        try:
            self.click_button(dh, 1)
            safe_sleep(0.25)
        except Exception:
            pass
        return {"dialog": dt, "selected": chosen}

    def select_listbox_items(self, dlg_hwnd, ctrl_id, target_items, clear_first=True):
        """Seleciona um ou mais itens por texto em um ListBox MFC (simples ou multi-seleção)."""
        check_abort()
        h = win32gui.GetDlgItem(dlg_hwnd, ctrl_id)
        cnt = win32gui.SendMessage(h, LB_GETCOUNT, 0, 0)
        all_items = []
        for i in range(cnt):
            n = win32gui.SendMessage(h, LB_GETTEXTLEN, i, 0)
            buf = ctypes.create_unicode_buffer(max(0, n) + 2)
            user32.SendMessageW(h, LB_GETTEXT, i, buf)
            all_items.append(buf.value)

        style = win32gui.GetWindowLong(h, win32con.GWL_STYLE)
        is_multi = bool(style & (win32con.LBS_MULTIPLESEL | win32con.LBS_EXTENDEDSEL))
        if clear_first and is_multi:
            win32gui.SendMessage(h, LB_SETSEL, 0, -1)

        wants = [str(x).strip().lower() for x in (target_items or []) if str(x).strip()]
        selected = []
        for idx, txt in enumerate(all_items):
            tl = txt.strip().lower()
            if any(w == tl or w in tl for w in wants):
                if is_multi:
                    win32gui.SendMessage(h, LB_SETSEL, 1, idx)
                else:
                    win32gui.SendMessage(h, LB_SETCURSEL, idx, 0)
                selected.append(txt)
        win32gui.SendMessage(dlg_hwnd, WM_COMMAND, (LBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF), h)
        safe_sleep(0.1)
        return {"available": all_items, "selected": selected}

    def send_coord(self, x, y, wait_after=0.3):
        self.send_command(f"{x},{y}", wait_after=wait_after)

    def wait_prompt(self, substr, timeout=3.0):
        end = time.time() + timeout
        while time.time() < end:
            p = self.get_prompt()
            if substr.lower() in p.lower():
                return p
            safe_sleep(0.08)
        return None

    def cancel_all(self, max_attempts=6):
        """Close any open #32770 / Qt6 dialogs and cancel any active CAD command."""
        for _ in range(max_attempts):
            dlgs = self.list_dialogs()
            if dlgs:
                for h, title, cls in dlgs:
                    self.close_dialog(h)
                safe_sleep(0.2)
            else:
                break
        # Cancel active CAD prompt back to 'Comando'
        for attempt in range(5):
            p = self.get_prompt()
            if p.lower() == "comando" or p == "":
                break
            self.focus()
            if attempt >= 1 and self.cmd_edit is not None:
                try:
                    r = self.cmd_edit.rectangle()
                    if r.width() > 5 and r.height() > 5 and r.mid_point().x > 5:
                        mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                        safe_sleep(0.05)
                except Exception:
                    pass
            send_keys("{ESC}", pause=0.05)
            safe_sleep(0.2)

    def close_dialog(self, dlg_hwnd):
        check_abort()
        if dlg_hwnd == self.main_hwnd:
            return
        if not win32gui.IsWindow(dlg_hwnd) or not win32gui.IsWindowVisible(dlg_hwnd):
            return
        title_l = (get_win_text(dlg_hwnd) or "").lower()
        cls = win32gui.GetClassName(dlg_hwnd)
        if "copiar dados" in title_l:
            # Modeless Copiar dados panel closes cleanly when canceling the CAD command with ESC
            self.focus()
            send_keys("{ESC}", pause=0.05)
            safe_sleep(0.22)
            if not win32gui.IsWindowVisible(dlg_hwnd):
                return
        if cls == "#32770":
            # Prefer Cancelar (id=2), else Não (id=7), else Fechar/OK (id=1), else match button text
            for cid in (2, 7, 1):
                try:
                    btn = win32gui.GetDlgItem(dlg_hwnd, cid)
                    if btn and win32gui.IsWindowVisible(btn) and win32gui.IsWindowEnabled(btn):
                        txt = get_win_text(btn).lower().replace("&", "")
                        if cid in (2, 7) or any(k in txt for k in ("fechar", "cancelar", "ok", "não", "nao")):
                            win32gui.PostMessage(btn, BM_CLICK, 0, 0)
                            safe_sleep(0.22)
                            if not win32gui.IsWindowVisible(dlg_hwnd):
                                return
                except Exception:
                    pass
            # Fallback: enumerate child buttons by label
            btns = []
            def _enum_b(ch, _):
                if win32gui.GetClassName(ch) == "Button" and win32gui.IsWindowVisible(ch) and win32gui.IsWindowEnabled(ch):
                    btns.append((get_win_text(ch).lower().replace("&", ""), ch))
                return True
            try:
                win32gui.EnumChildWindows(dlg_hwnd, _enum_b, None)
            except Exception:
                pass
            for pref in ("cancelar", "não", "nao", "fechar", "ok"):
                for txt, bhw in btns:
                    if pref == txt or pref in txt:
                        win32gui.PostMessage(bhw, BM_CLICK, 0, 0)
                        safe_sleep(0.22)
                        if not win32gui.IsWindowVisible(dlg_hwnd):
                            return
        else:
            # Qt6 dialog: try Cancelar / Fechar button via UIA, else ESC / WM_CLOSE
            try:
                qw = self.app_uia.window(handle=dlg_hwnd)
                for b in qw.descendants(control_type="Button"):
                    bt = (b.window_text() or "").strip().lower()
                    if bt in ("cancelar", "fechar", "não", "nao", "ok"):
                        b.click_input()
                        safe_sleep(0.25)
                        if not win32gui.IsWindowVisible(dlg_hwnd):
                            return
                        break
            except Exception:
                pass
        win32gui.PostMessage(dlg_hwnd, WM_CLOSE, 0, 0)
        safe_sleep(0.25)

    def dump_qt_dialog_schema(self, dlg_hwnd):
        """Extract structured schema of a Qt6 (Qt672QWindowIcon) dialog via UIA."""
        check_abort()
        title = get_win_text(dlg_hwnd)
        dlg_rect = win32gui.GetWindowRect(dlg_hwnd)
        controls = []
        try:
            qw = self.app_uia.window(handle=dlg_hwnd)
            for c in qw.descendants():
                ct = c.element_info.control_type
                if ct in ("TitleBar", "MenuBar", "MenuItem", "Thumb", "ScrollBar"):
                    continue
                txt = (c.window_text() or "").strip()
                aid = c.element_info.automation_id or ""
                cn = c.element_info.class_name or ""
                if ct in ("Group", "Custom", "Pane") and not txt:
                    continue
                r = c.rectangle()
                entry = {
                    "control_type": ct,
                    "class": cn,
                    "automation_id": aid,
                    "text": txt,
                    "enabled": bool(c.is_enabled()),
                    "rect": [r.left - dlg_rect[0], r.top - dlg_rect[1], r.width(), r.height()],
                }
                if ct == "CheckBox" or ct == "RadioButton":
                    try:
                        entry["checked"] = bool(c.get_toggle_state())
                    except Exception:
                        pass
                elif ct == "ComboBox":
                    try:
                        entry["items"] = [it.window_text() for it in c.descendants(control_type="ListItem")]
                    except Exception:
                        entry["items"] = []
                controls.append(entry)
        except Exception as e:
            controls.append({"error": str(e)})
        return {
            "framework": "Qt6",
            "title": title,
            "size": [dlg_rect[2] - dlg_rect[0], dlg_rect[3] - dlg_rect[1]],
            "controls": controls,
            "subdialog_buttons": [],
            "_subdialog_btn_hwnds": [],
        }

    def dump_dialog_schema(self, dlg_hwnd, crawl_tabs=True):
        """Extract complete structured schema of an open #32770 (MFC) or Qt6 dialog, including all SysTabControl32 tabs."""
        check_abort()
        if win32gui.GetClassName(dlg_hwnd) != "#32770":
            return self.dump_qt_dialog_schema(dlg_hwnd)
        title = get_win_text(dlg_hwnd)
        dlg_rect = win32gui.GetWindowRect(dlg_hwnd)
        schema = self._dump_visible_controls(dlg_hwnd, dlg_rect)
        schema["framework"] = "MFC"
        schema["title"] = title
        schema["size"] = [dlg_rect[2] - dlg_rect[0], dlg_rect[3] - dlg_rect[1]]

        # Detect visible SysTabControl32 inside this dialog and crawl all tabs if present
        if crawl_tabs:
            tab_hwnds = []
            def cb_tab(ch, _):
                if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTabControl32":
                    tab_hwnds.append(ch)
            win32gui.EnumChildWindows(dlg_hwnd, cb_tab, None)
            if tab_hwnds:
                tabs_data = []
                try:
                    tc = self.app_w32.window(handle=tab_hwnds[0]).wrapper_object()
                    n_tabs = tc.tab_count()
                    if n_tabs > 1:
                        for ti in range(n_tabs):
                            check_abort()
                            tname = ""
                            try:
                                tname = tc.get_tab_text(ti)
                            except Exception:
                                tname = f"Tab_{ti}"
                            try:
                                tc.select(ti)
                                safe_sleep(0.2)
                                page = self._dump_visible_controls(dlg_hwnd, dlg_rect)
                                page.pop("_subdialog_btn_hwnds", None)
                                tabs_data.append({
                                    "index": ti,
                                    "name": tname,
                                    "controls": page["controls"],
                                    "subdialog_buttons": page["subdialog_buttons"],
                                })
                            except Exception:
                                pass
                        try:
                            tc.select(0)
                            safe_sleep(0.1)
                        except Exception:
                            pass
                except Exception:
                    pass
                if tabs_data:
                    schema["tabs"] = tabs_data
        return schema

    def _dump_visible_controls(self, dlg_hwnd, dlg_rect):
        raw_ctrls = []
        statics = []

        def cb(ch, _):
            cls = win32gui.GetClassName(ch)
            cid = win32gui.GetDlgCtrlID(ch)
            rect = win32gui.GetWindowRect(ch)
            vis = bool(win32gui.IsWindowVisible(ch))
            en = bool(win32gui.IsWindowEnabled(ch))
            txt = get_win_text(ch)
            rec = {
                "id": cid,
                "class": cls,
                "visible": vis,
                "enabled": en,
                "text": txt,
                "rect": [rect[0] - dlg_rect[0], rect[1] - dlg_rect[1], rect[2] - rect[0], rect[3] - rect[1]],
                "_hwnd": ch,
                "_abs_rect": rect,
            }
            if cls.lower() == "static" and txt.strip() and vis:
                statics.append(rec)
            raw_ctrls.append(rec)

        win32gui.EnumChildWindows(dlg_hwnd, cb, None)

        def nearest_label(ctrl):
            x0, y0, x1, y1 = ctrl["_abs_rect"]
            cy = (y0 + y1) / 2.0
            best = None
            best_score = 1e9
            for st in statics:
                sx0, sy0, sx1, sy1 = st["_abs_rect"]
                scy = (sy0 + sy1) / 2.0
                stxt = st["text"].strip()
                if stxt in ("cm", "o", "°", "%", "tf", "kgf/m", "kgf/m²", "kgf.m", "°C", "tf/m²", "tf/m³", "kgf/cm²", "mm", "m"):
                    continue
                if sx1 <= x0 + 8 and abs(scy - cy) <= 14:
                    dist = (x0 - sx1) + abs(scy - cy) * 2
                    if dist < best_score:
                        best_score = dist
                        best = stxt
                elif sy1 <= y0 + 4 and (y0 - sy1) <= 24 and abs(sx0 - x0) <= 40:
                    dist = 200 + (y0 - sy1) + abs(sx0 - x0)
                    if dist < best_score:
                        best_score = dist
                        best = stxt
            return best or ""

        controls = []
        subdialog_buttons = []
        for c in raw_ctrls:
            if not c["visible"]:
                continue
            cls = c["class"]
            clsl = cls.lower()
            entry = {
                "id": c["id"],
                "class": cls,
                "enabled": c["enabled"],
                "rect": c["rect"],
            }
            if clsl == "button":
                sub = button_subtype(c["_hwnd"])
                entry["subtype"] = sub
                entry["text"] = c["text"].strip()
                if sub in ("CheckBox", "AutoCheckBox", "RadioButton", "AutoRadioButton"):
                    entry["checked"] = bool(win32gui.SendMessage(c["_hwnd"], BM_GETCHECK, 0, 0))
                elif sub in ("PushButton", "DefPushButton"):
                    t = entry["text"]
                    if t.endswith("...") and t.lower() not in ("ajuda", "desenho..."):
                        subdialog_buttons.append({"id": c["id"], "text": t, "hwnd": c["_hwnd"], "enabled": c["enabled"]})
            elif clsl == "edit":
                entry["label"] = nearest_label(c)
                entry["value"] = c["text"]
            elif clsl == "combobox":
                entry["label"] = nearest_label(c)
                entry["items"] = get_combo_items(c["_hwnd"])
                sel = win32gui.SendMessage(c["_hwnd"], CB_GETCURSEL, 0, 0)
                entry["selected_index"] = sel
            elif clsl == "listbox":
                entry["label"] = nearest_label(c)
                entry["items"] = get_listbox_items(c["_hwnd"])
            elif clsl == "systreeview32":
                # Capture tree items inside dialogs (e.g. Configurações dialogs!)
                try:
                    tvw = self.app_w32.window(handle=c["_hwnd"]).wrapper_object()
                    tnodes = []
                    def walk_t(n, d=0):
                        tnodes.append({"depth": d, "text": n.text()})
                        for ch2 in n.children():
                            walk_t(ch2, d + 1)
                    if hasattr(tvw, "tree_root"):
                        r0 = tvw.tree_root()
                        while r0 is not None:
                            walk_t(r0, 0)
                            r0 = r0.next_item() if hasattr(r0, "next_item") else None
                    entry["tree_items"] = tnodes
                except Exception:
                    entry["tree_items"] = []
            elif clsl == "static":
                if not c["text"].strip():
                    continue
                entry["text"] = c["text"].strip()
            else:
                entry["text"] = c["text"].strip()
            controls.append(entry)

        return {
            "controls": controls,
            "subdialog_buttons": [{"id": b["id"], "text": b["text"], "enabled": b["enabled"]} for b in subdialog_buttons],
            "_subdialog_btn_hwnds": subdialog_buttons,
        }

    # ------------------------------------------------------------------
    # High-level Dialog Manipulation (MFC #32770 by DlgCtrlID or label)
    # ------------------------------------------------------------------

    def _find_visible_ctrl(self, dlg_hwnd, ctrl_id):
        """Find visible child control by DlgCtrlID (works across nested CPropertySheet pages)."""
        found = []
        def cb(ch, _):
            if win32gui.IsWindowVisible(ch) and win32gui.GetDlgCtrlID(ch) == int(ctrl_id):
                found.append(ch)
        win32gui.EnumChildWindows(dlg_hwnd, cb, None)
        return found[0] if found else None

    def select_dialog_tab(self, dlg_hwnd, tab_name_or_index):
        """Select a tab in a #32770 dialog's SysTabControl32 by 0-based index or case-insensitive name."""
        check_abort()
        tab_hwnds = []
        def cb(ch, _):
            if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTabControl32":
                tab_hwnds.append(ch)
        win32gui.EnumChildWindows(dlg_hwnd, cb, None)
        if not tab_hwnds:
            raise RuntimeError("Nenhum SysTabControl32 visível encontrado neste diálogo.")
        tc = self.app_w32.window(handle=tab_hwnds[0]).wrapper_object()
        n = tc.tab_count()
        if isinstance(tab_name_or_index, int) or str(tab_name_or_index).isdigit():
            idx = int(tab_name_or_index)
            if 0 <= idx < n:
                tc.select(idx)
                safe_sleep(0.25)
                return tc.get_tab_text(idx).strip()
            raise ValueError(f"Índice de aba {idx} fora do intervalo (0..{n-1}).")
        needle = str(tab_name_or_index).strip().lower()
        names = [tc.get_tab_text(i).strip() for i in range(n)]
        for i, nm in enumerate(names):
            if nm.lower() == needle:
                tc.select(i)
                safe_sleep(0.25)
                return nm
        for i, nm in enumerate(names):
            if needle in nm.lower():
                tc.select(i)
                safe_sleep(0.25)
                return nm
        raise ValueError(f"Aba '{tab_name_or_index}' não encontrada. Disponíveis: {names}")

    def set_edit_value(self, dlg_hwnd, ctrl_id, value):
        check_abort()
        ch = self._find_visible_ctrl(dlg_hwnd, ctrl_id)
        if not ch:
            raise RuntimeError(f"Controle Edit id={ctrl_id} não encontrado/visível.")
        val_str = str(value)
        user32.SendMessageW(ch, WM_SETTEXT, 0, ctypes.c_wchar_p(val_str))
        parent = win32gui.GetParent(ch) or dlg_hwnd
        cid = win32gui.GetDlgCtrlID(ch)
        win32gui.SendMessage(parent, WM_COMMAND, (EN_UPDATE << 16) | (cid & 0xFFFF), ch)
        win32gui.SendMessage(parent, WM_COMMAND, (EN_CHANGE << 16) | (cid & 0xFFFF), ch)
        safe_sleep(0.05)
        return get_win_text(ch)

    def select_combo_item(self, dlg_hwnd, ctrl_id, value_or_index):
        check_abort()
        ch = self._find_visible_ctrl(dlg_hwnd, ctrl_id)
        if not ch:
            raise RuntimeError(f"Controle ComboBox id={ctrl_id} não encontrado/visível.")
        items = get_combo_items(ch)
        idx = None
        if isinstance(value_or_index, int) or (isinstance(value_or_index, str) and value_or_index.isdigit()):
            cand = int(value_or_index)
            if 0 <= cand < len(items):
                idx = cand
        if idx is None:
            needle = str(value_or_index).strip().lower()
            for i, it in enumerate(items):
                if it.strip().lower() == needle:
                    idx = i
                    break
            if idx is None:
                for i, it in enumerate(items):
                    if needle in it.strip().lower():
                        idx = i
                        break
        if idx is None:
            raise ValueError(f"Opção '{value_or_index}' não encontrada no ComboBox id={ctrl_id}. Opções: {items[:15]}")
        win32gui.SendMessage(ch, CB_SETCURSEL, idx, 0)
        parent = win32gui.GetParent(ch) or dlg_hwnd
        cid = win32gui.GetDlgCtrlID(ch)
        win32gui.SendMessage(parent, WM_COMMAND, (CBN_SELCHANGE << 16) | (cid & 0xFFFF), ch)
        safe_sleep(0.12)
        return {"index": idx, "value": items[idx] if idx < len(items) else ""}

    def set_checkbox(self, dlg_hwnd, ctrl_id, checked):
        check_abort()
        ch = self._find_visible_ctrl(dlg_hwnd, ctrl_id)
        if not ch:
            raise RuntimeError(f"Controle CheckBox/Radio id={ctrl_id} não encontrado/visível.")
        want = bool(checked) if not isinstance(checked, str) else checked.strip().lower() in ("1", "true", "sim", "yes", "on")
        cur = bool(win32gui.SendMessage(ch, BM_GETCHECK, 0, 0))
        if cur != want:
            win32gui.SendMessage(ch, BM_CLICK, 0, 0)
            safe_sleep(0.1)
        return bool(win32gui.SendMessage(ch, BM_GETCHECK, 0, 0))

    def click_button(self, dlg_hwnd, ctrl_id_or_text):
        check_abort()
        target_hwnd = None
        if isinstance(ctrl_id_or_text, int) or str(ctrl_id_or_text).isdigit():
            target_hwnd = self._find_visible_ctrl(dlg_hwnd, int(ctrl_id_or_text))
        else:
            needle = str(ctrl_id_or_text).strip().lower()
            cands = []
            def cb(ch, _):
                if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch).lower() == "button":
                    t = get_win_text(ch).replace("&", "").strip().lower()
                    if t == needle:
                        cands.insert(0, ch)
                    elif needle in t:
                        cands.append(ch)
            win32gui.EnumChildWindows(dlg_hwnd, cb, None)
            if cands:
                target_hwnd = cands[0]
        if not target_hwnd:
            raise RuntimeError(f"Botão '{ctrl_id_or_text}' não encontrado no diálogo.")
        win32gui.PostMessage(target_hwnd, BM_CLICK, 0, 0)
        safe_sleep(0.3)
        return True

    def fill_dialog(self, dlg_hwnd, fields, tab=None, confirm=False):
        """
        Declaratively fill an open #32770 dialog.
        `fields` maps either numeric DlgCtrlID (e.g. '810') OR human label/text (e.g. 'b', 'Ambiente', 'Tipo')
        to the desired value. Automatically dispatches Edit, ComboBox, CheckBox, and RadioButton controls.
        """
        check_abort()
        applied = {}
        if tab is not None:
            applied["_tab"] = self.select_dialog_tab(dlg_hwnd, tab)

        for key, val in (fields or {}).items():
            # Refresh visible controls each iteration in case a ComboBox change enabled/swapped controls
            dlg_rect = win32gui.GetWindowRect(dlg_hwnd)
            page = self._dump_visible_controls(dlg_hwnd, dlg_rect)
            ctrls = page["controls"]

            target = None
            kstr = str(key).strip()
            if kstr.isdigit():
                kid = int(kstr)
                for c in ctrls:
                    if c["id"] == kid and c["class"].lower() in ("edit", "combobox", "button"):
                        target = c
                        break
            else:
                kl = kstr.lower()
                # Exact match on label or button text first, then substring match
                for exact in (True, False):
                    for c in ctrls:
                        clsl = c["class"].lower()
                        if clsl not in ("edit", "combobox", "button"):
                            continue
                        if clsl == "button" and c.get("subtype") not in ("CheckBox", "AutoCheckBox", "RadioButton", "AutoRadioButton"):
                            continue
                        lbl = (c.get("label") or c.get("text") or "").replace("&", "").strip().lower()
                        if (lbl == kl) if exact else (kl in lbl and lbl):
                            target = c
                            break
                    if target:
                        break

            if not target:
                raise ValueError(f"Campo '{key}' não encontrado no diálogo '{get_win_text(dlg_hwnd)}'.")

            clsl = target["class"].lower()
            cid = target["id"]
            if clsl == "edit":
                applied[key] = self.set_edit_value(dlg_hwnd, cid, val)
            elif clsl == "combobox":
                applied[key] = self.select_combo_item(dlg_hwnd, cid, val)
            elif clsl == "button":
                applied[key] = self.set_checkbox(dlg_hwnd, cid, val)

        if confirm:
            self.click_button(dlg_hwnd, 1)
            applied["_confirmed"] = True
        return applied

    # ------------------------------------------------------------------
    # Ribbon Configurações & Análise Navigation
    # ------------------------------------------------------------------

    ESTRUTURA_TAB_XY = (135, 48)
    CONFIG_DROPDOWN_XY = {
        "projeto": (34, 115),
        "desenho": (98, 115),
        "sistema": (162, 115),
    }
    PROCESSAR_XY = (240, 115)

    def open_config_dialog(self, grupo, item_substr):
        """Open Estrutura -> Configurações -> <grupo> -> <item> (or grupo='analise', item='processar')."""
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        before = {h for h, _, _ in self.list_dialogs()}
        g = grupo.strip().lower()

        self.focus()
        mouse.click(coords=self.ESTRUTURA_TAB_XY)
        safe_sleep(0.25)

        if g in ("analise", "análise") and "process" in item_substr.lower():
            mouse.click(coords=self.PROCESSAR_XY)
            safe_sleep(0.55)
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            if not new_dlgs:
                raise RuntimeError("Diálogo 'Análise da estrutura' não abriu.")
            return new_dlgs[0]

        if g not in self.CONFIG_DROPDOWN_XY:
            raise ValueError(f"Grupo inválido '{grupo}'. Use: Projeto, Desenho, Sistema ou Analise.")

        mouse.click(coords=self.CONFIG_DROPDOWN_XY[g])
        safe_sleep(0.4)
        popups = []
        def cb(h, _):
            if win32gui.IsWindowVisible(h):
                _, p = win32process.GetWindowThreadProcessId(h)
                if p == self.pid and win32gui.GetClassName(h) == "Qt672QWindowPopupDropShadowSaveBits":
                    popups.append(h)
        win32gui.EnumWindows(cb, None)
        if not popups:
            raise RuntimeError(f"Menu dropdown '{grupo}' não abriu.")

        needle = item_substr.strip().lower()
        clicked = None
        available = []
        for mi in self.app_uia.window(handle=popups[0]).descendants(control_type="MenuItem"):
            t = (mi.window_text() or "").strip()
            if not t:
                continue
            available.append(t)
            if needle == t.lower().rstrip(".") or needle in t.lower():
                r = mi.rectangle()
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                clicked = t
                break
        if not clicked:
            send_keys("{ESC}", pause=0.05)
            raise ValueError(f"Item '{item_substr}' não encontrado em Configurações -> {grupo}. Disponíveis: {available}")

        safe_sleep(0.55)
        new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not new_dlgs:
            raise RuntimeError(f"Diálogo para '{clicked}' não abriu.")
        return new_dlgs[0]

    # ------------------------------------------------------------------
    # Interactive CAD Command + Coordinate Sequence Runner
    # ------------------------------------------------------------------

    def run_cad_sequence(self, cmd, steps=None, dialog_fields=None, dialog_tab=None, confirm_dialog=True, cancel_at_end=False):
        """
        Execute a full interactive CAD workflow:
          1. Send native command `cmd` into QLineEdit
          2. If a dialog opens and `dialog_fields` is provided, fill it (and confirm if confirm_dialog=True)
          3. Execute each step in `steps`:
               - {"coord": [x, y]}           -> type "x,y" + Enter
               - {"text": "..."}             -> type arbitrary text + Enter
               - {"enter": true}             -> send Enter
               - {"esc": true}               -> send ESC
               - {"dialog": {"fields": {...}, "tab": ..., "confirm": true}}
        Returns a structured JSON trace of every prompt & dialog transition.
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        trace = []

        before = {h for h, _, _ in self.list_dialogs()}
        self.send_command(cmd, wait_after=0.5)
        new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        step0 = {
            "step": "command",
            "input": cmd,
            "prompt_after": self.get_prompt(),
            "dialog": new_dlgs[0][1] if new_dlgs else None,
        }

        if new_dlgs and dialog_fields is not None:
            dh = new_dlgs[0][0]
            step0["dialog_applied"] = self.fill_dialog(dh, dialog_fields, tab=dialog_tab, confirm=confirm_dialog)
            safe_sleep(0.35)
            step0["prompt_after"] = self.get_prompt()
        elif new_dlgs:
            # Capture visible Static text (e.g. from veriflan message box!)
            dh = new_dlgs[0][0]
            sc = self.dump_dialog_schema(dh, crawl_tabs=False)
            step0["dialog_texts"] = [c["text"] for c in sc.get("controls", []) if c.get("class", "").lower() == "static" and c.get("text")]
        trace.append(step0)

        for i, st in enumerate(steps or [], 1):
            check_abort()
            self.ensure_project_open()
            p_before = self.get_prompt()
            rec = {"step": i, "prompt_before": p_before}

            if "coord" in st:
                x, y = st["coord"]
                self.send_coord(x, y, wait_after=st.get("wait", 0.35))
                rec["action"] = f"coord({x},{y})"
            elif "text" in st:
                self.send_command(str(st["text"]), wait_after=st.get("wait", 0.35))
                rec["action"] = f"text({st['text']})"
            elif st.get("enter"):
                self.focus()
                send_keys("{ENTER}", pause=0.05)
                safe_sleep(st.get("wait", 0.3))
                rec["action"] = "enter"
            elif st.get("esc"):
                self.focus()
                send_keys("{ESC}", pause=0.05)
                safe_sleep(st.get("wait", 0.25))
                rec["action"] = "esc"
            elif "dialog" in st:
                dlgs = self.list_dialogs()
                if not dlgs:
                    raise RuntimeError(f"Passo {i} esperava diálogo aberto, mas nenhum diálogo está visível.")
                dh, dt, _ = dlgs[0]
                dspec = st["dialog"]
                rec["action"] = f"dialog({dt})"
                rec["dialog_applied"] = self.fill_dialog(
                    dh,
                    dspec.get("fields", {}),
                    tab=dspec.get("tab"),
                    confirm=dspec.get("confirm", True),
                )
                safe_sleep(st.get("wait", 0.35))

            rec["prompt_after"] = self.get_prompt()
            open_dlgs = self.list_dialogs()
            rec["open_dialogs"] = [t for _, t, _ in open_dlgs]
            trace.append(rec)

        if cancel_at_end:
            self.cancel_all()

        return {
            "command": cmd,
            "final_prompt": self.get_prompt(),
            "open_dialogs": [t for _, t, _ in self.list_dialogs()],
            "trace": trace,
        }

    # ------------------------------------------------------------------
    # Edificação Panel — Floor, Building & Croqui Import/Export Control
    # ------------------------------------------------------------------

    def _open_edificacao_menu_item(self, source, item_text, floor_name=None):
        """
        Open a dialog from the 'Edificação' panel:
          source='context' : right-click `floor_name` in SysTreeView32
          source='props'   : toolbar button 2 ('i' — Propriedades da edificação / dos pavimentos)
          source='tools'   : toolbar button 3 (chave/martelo — Nível intermediário / Copiar / Importar / Exportar)
          source='new'     : toolbar button 4 ('++' — Novo pavimento acima / abaixo)
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self.focus()
        self.ensure_edificacao_visible()
        if not self.tree_hwnd:
            raise RuntimeError("Árvore 'Edificação' (SysTreeView32) não encontrada.")

        tv_uia = self.app_uia.window(handle=self.tree_hwnd)
        target_rect = None
        if floor_name:
            needle = floor_name.strip().lower()
            for ti in tv_uia.descendants(control_type="TreeItem"):
                if (ti.window_text() or "").strip().lower() == needle:
                    r = ti.rectangle()
                    if r.left <= 5 and r.top <= 5:
                        # Off-screen node: ensure visible via Win32 SysTreeView32 first
                        try:
                            tv_w32 = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()
                            def _vis(node):
                                if (node.text() or "").strip().lower() == needle:
                                    node.ensure_visible()
                                    return True
                                for ch in node.children():
                                    if _vis(ch):
                                        return True
                                return False
                            rt = tv_w32.tree_root()
                            while rt is not None:
                                if _vis(rt):
                                    break
                                rt = rt.next_item() if hasattr(rt, "next_item") else None
                            safe_sleep(0.15)
                            r = ti.rectangle()
                        except Exception:
                            pass
                    if r.left <= 5 and r.top <= 5:
                        raise RuntimeError(f"Item '{floor_name}' na árvore Edificação está fora da área visível (rect={r}).")
                    target_rect = r
                    break
            if not target_rect:
                raise ValueError(f"Pavimento '{floor_name}' não encontrado na árvore Edificação.")
        elif source == "context":
            raise ValueError("floor_name é obrigatório quando source='context'.")

        before = {h for h, _, _ in self.list_dialogs()}

        if source == "context":
            mouse.right_click(coords=(target_rect.mid_point().x, target_rect.mid_point().y))
        else:
            if target_rect:
                mouse.click(coords=(target_rect.mid_point().x, target_rect.mid_point().y))
                safe_sleep(0.2)
            p1 = win32gui.GetParent(self.tree_hwnd)
            tb = []
            win32gui.EnumChildWindows(
                p1,
                lambda c, _: tb.append(c) if win32gui.GetClassName(c) == "OWL_Window:F" else None,
                None,
            )
            if not tb:
                raise RuntimeError("Barra de ferramentas 'OWL_Window:F' da Edificação não encontrada.")
            l, t, r, b = win32gui.GetWindowRect(tb[0])
            dx_map = {"props": 46, "tools": 78, "new": 110}
            mouse.click(coords=(l + dx_map[source], (t + b) // 2))

        safe_sleep(0.35)
        popups = []
        def cb_pop(h, _):
            if win32gui.IsWindowVisible(h):
                _, p = win32process.GetWindowThreadProcessId(h)
                if p == self.pid and win32gui.GetClassName(h) in ("#32768", "Qt672QWindowPopupDropShadowSaveBits"):
                    popups.append(h)
        win32gui.EnumWindows(cb_pop, None)
        if not popups and source != "context":
            # Retry once in case focus was still settling after closing a prior Qt dialog
            safe_sleep(0.25)
            mouse.click(coords=(l + dx_map[source], (t + b) // 2))
            safe_sleep(0.35)
            win32gui.EnumWindows(cb_pop, None)
        if not popups:
            raise RuntimeError(f"Menu popup de Edificação ({source}) não abriu.")

        needle_item = item_text.strip().lower()
        clicked = None
        available = []
        for mi in self.app_uia.window(handle=popups[0]).descendants(control_type="MenuItem"):
            txt = (mi.window_text() or "").strip()
            if not txt:
                continue
            available.append(txt)
            if txt.lower() == needle_item or needle_item in txt.lower():
                r = mi.rectangle()
                mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                clicked = txt
                break
        if not clicked:
            send_keys("{ESC}", pause=0.05)
            raise ValueError(f"Item '{item_text}' não encontrado no menu Edificação. Disponíveis: {available}")

        safe_sleep(0.55)
        new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not new_dlgs:
            raise RuntimeError(f"Diálogo para '{clicked}' não abriu.")
        return new_dlgs[0]

    def list_floors(self):
        """Read all floors (name, height_cm, level_cm) and ground level from 'Propriedades dos pavimentos'."""
        dh, dt, _ = self._open_edificacao_menu_item("props", "Propriedades dos pavimentos...")
        try:
            sc = self.dump_qt_dialog_schema(dh)
            data_items = [c["text"] for c in sc["controls"] if c.get("control_type") == "DataItem"]
            floors = []
            for i in range(0, len(data_items) - 2, 3):
                floors.append({
                    "nome": data_items[i],
                    "altura_cm": float(data_items[i + 1].replace(",", ".")),
                    "nivel_cm": float(data_items[i + 2].replace(",", ".")),
                })
            edits = [c["text"] for c in sc["controls"] if c.get("control_type") == "Edit"]
            ground = float(edits[0].replace(",", ".")) if edits and edits[0] else None
            return {
                "projeto": self.get_project_name(),
                "nivel_solo_cm": ground,
                "pavimentos": floors,
            }
        finally:
            self.close_dialog(dh)

    def get_building_properties(self):
        """Read all key/value metadata from 'Propriedades da edificação'."""
        dh, dt, _ = self._open_edificacao_menu_item("props", "Propriedades da edificação...")
        try:
            sc = self.dump_qt_dialog_schema(dh)
            titems = [c["text"] for c in sc["controls"] if c.get("control_type") == "TreeItem"]
            props = {}
            for i in range(0, len(titems) - 1, 2):
                k = titems[i].strip()
                v = titems[i + 1].strip()
                if k:
                    props[k] = v
            return {"projeto": self.get_project_name(), "propriedades": props}
        finally:
            self.close_dialog(dh)

    def inspect_location_3d(self):
        """Open 'Propriedades dos pavimentos' -> 'Localização...' and inspect its controls (read-only)."""
        dh, _, _ = self._open_edificacao_menu_item("props", "Propriedades dos pavimentos...")
        try:
            before = {h for h, _, _ in self.list_dialogs()}
            qw = self.app_uia.window(handle=dh)
            clicked = False
            for b in qw.descendants(control_type="Button"):
                if "localiza" in (b.window_text() or "").lower():
                    b.click_input()
                    clicked = True
                    break
            if not clicked:
                raise RuntimeError("Botão 'Localização...' não encontrado.")
            safe_sleep(0.5)
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            if not new_dlgs:
                raise RuntimeError("Diálogo 'Localização' não abriu.")
            lh, lt, _ = new_dlgs[0]
            try:
                sc = self.dump_dialog_schema(lh, crawl_tabs=True)
                sc.pop("_subdialog_btn_hwnds", None)
                return sc
            finally:
                self.close_dialog(lh)
                safe_sleep(0.2)
        finally:
            self.close_dialog(dh)

    @staticmethod
    def _fmt_num(val):
        try:
            f = float(val)
            return str(int(f)) if f.is_integer() else str(f)
        except Exception:
            return str(val)

    def _confirm_followup_popups(self, parent_hwnd, accept_yes=False):
        """
        Handle any follow-up Yes/No or OK modal popup opened after clicking OK on a dialog.
        Uses real mouse click on the target button + verifies the popup actually closes;
        raises RuntimeError if a popup remains stuck (never continues blindly!).
        """
        safe_sleep(0.45)
        messages = []
        for _ in range(5):
            dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h != parent_hwnd and c == "#32770"]
            if not dlgs:
                break
            h, t, _ = dlgs[0]
            sc = self.dump_dialog_schema(h, crawl_tabs=False)
            txts = [c["text"] for c in sc.get("controls", []) if c.get("class", "").lower() == "static" and c.get("text")]

            # Locate target button by cleaned text (prefer Não/Sim on Yes/No dialogs, else OK)
            wanted_order = (["sim", "yes", "ok"] if accept_yes else ["não", "nao", "no", "ok"])
            chosen_btn = None
            chosen_label = None
            btns = []
            def cb_btn(ch, _):
                if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch).lower() == "button":
                    lbl = get_win_text(ch).replace("&", "").strip()
                    btns.append((ch, win32gui.GetDlgCtrlID(ch), lbl))
            win32gui.EnumChildWindows(h, cb_btn, None)

            for want in wanted_order:
                for ch, bid, lbl in btns:
                    if lbl.lower() == want:
                        chosen_btn = (ch, bid, lbl)
                        chosen_label = lbl
                        break
                if chosen_btn:
                    break
            if not chosen_btn and btns:
                chosen_btn = btns[0]
                chosen_label = btns[0][2]

            messages.append({"title": t, "texts": txts, "clicked": chosen_label})
            if chosen_btn:
                ch, bid, lbl = chosen_btn
                try:
                    win32gui.SetForegroundWindow(h)
                except Exception:
                    pass
                safe_sleep(0.08)
                l, top, r, bot = win32gui.GetWindowRect(ch)
                if r > l and bot > top:
                    mouse.click(coords=((l + r) // 2, (top + bot) // 2))
                else:
                    win32gui.SendMessage(h, WM_COMMAND, bid, ch)
                safe_sleep(0.45)
                if win32gui.IsWindowVisible(h):
                    # Fallback via WM_COMMAND
                    win32gui.SendMessage(h, WM_COMMAND, bid, ch)
                    safe_sleep(0.35)
                if win32gui.IsWindowVisible(h):
                    raise RuntimeError(f"Diálogo de confirmação '{t}' ({txts}) não fechou após clicar '{chosen_label}'.")
            else:
                raise RuntimeError(f"Diálogo inesperado '{t}' ({txts}) sem botões clicáveis.")
        return messages

    def add_floor(self, ref_floor, position, name, height_cm=300, repetitions=1, apply=False):
        """Add a new floor above ('above') or below ('below') `ref_floor`."""
        pos = position.strip().lower()
        item = "Novo pavimento acima..." if pos in ("above", "acima") else "Novo pavimento abaixo..."
        dh, dt, _ = self._open_edificacao_menu_item("new", item, floor_name=ref_floor)
        try:
            applied = self.fill_dialog(
                dh,
                {"109": str(name), "114": str(int(repetitions)), "110": self._fmt_num(height_cm)},
                confirm=apply,
            )
            level_ctrl = self._find_visible_ctrl(dh, 112)
            preview_level = get_win_text(level_ctrl) if (level_ctrl and not apply) else None
            popups = self._confirm_followup_popups(dh, accept_yes=True) if apply else []
            if not apply:
                self.close_dialog(dh)
            return {
                "ref_floor": ref_floor,
                "position": pos,
                "applied_mode": "OK (criado)" if apply else "dry-run (fechado com Cancelar; passe --apply para criar)",
                "fields": applied,
                "preview_nivel_cm": preview_level,
                "confirmations": popups,
            }
        except Exception:
            self.close_dialog(dh)
            raise

    def edit_floor(self, floor_name, new_name=None, height_cm=None, apply=False):
        """Edit an existing floor's name and/or height via 'Propriedades do pavimento...'."""
        dh, dt, _ = self._open_edificacao_menu_item("context", "Propriedades do pavimento...", floor_name=floor_name)
        try:
            fields = {}
            if new_name is not None:
                fields["103"] = str(new_name)
            if height_cm is not None:
                fields["104"] = self._fmt_num(height_cm)
            applied = self.fill_dialog(dh, fields, confirm=apply) if fields else {}
            popups = self._confirm_followup_popups(dh, accept_yes=True) if apply else []
            if not apply:
                self.close_dialog(dh)
            return {
                "floor": floor_name,
                "applied_mode": "OK (salvo)" if apply else "dry-run (fechado com Cancelar; passe --apply para salvar)",
                "fields": applied,
                "confirmations": popups,
            }
        except Exception:
            self.close_dialog(dh)
            raise

    def add_intermediate_level(self, floor_name, height_cm, copy_mode="pilares", copy_drawing=True, copy_starting_pillars=False, apply=False):
        """
        Insert an intermediate level under `floor_name` via 'Inserir nível intermediário...'.
        When pillars start ('nascendo') on the floor, Eberick asks whether to copy them too;
        default is `copy_starting_pillars=False` ('Não').
        """
        dh, dt, _ = self._open_edificacao_menu_item("tools", "Inserir nível intermediário...", floor_name=floor_name)
        try:
            radio_id = "539" if "viga" in copy_mode.lower() else "540"
            applied = self.fill_dialog(
                dh,
                {"584": self._fmt_num(height_cm), radio_id: True, "538": bool(copy_drawing)},
                confirm=apply,
            )
            popups = self._confirm_followup_popups(dh, accept_yes=bool(copy_starting_pillars)) if apply else []
            still_open = bool(apply and win32gui.IsWindowVisible(dh))
            if not apply or still_open:
                self.close_dialog(dh)
            return {
                "floor": floor_name,
                "success": (not still_open) if apply else True,
                "applied_mode": (
                    "REJEITADO pelo Eberick (fechado com Cancelar)" if still_open
                    else ("OK (inserido)" if apply else "dry-run (fechado com Cancelar; passe --apply para inserir)")
                ),
                "fields": applied,
                "confirmations": popups,
            }
        except Exception:
            self.close_dialog(dh)
            raise

    def copy_croqui(self, source_floor, dest_floors, copy_mode="toda", copy_drawing=False, keep_pillar_data=False, intermediate=False, apply=False):
        """Copy floor croqui (or intermediate levels) from `source_floor` to one or more `dest_floors`."""
        item = "Copiar níveis intermediários..." if intermediate else "Copiar croqui..."
        dh, dt, _ = self._open_edificacao_menu_item("tools", item, floor_name=source_floor)
        try:
            self.select_combo_item(dh, 536, source_floor)
            safe_sleep(0.15)
            # Select destinations in ListBox id=528
            lb = self._find_visible_ctrl(dh, 528)
            if not lb:
                raise RuntimeError("ListBox Destino (id=528) não encontrado.")
            LB_SETSEL = 0x0185
            LB_SETCURSEL = 0x0186
            lb_items = get_listbox_items(lb)
            selected = []
            for dest in dest_floors:
                dn = dest.strip().lower()
                for idx, it in enumerate(lb_items):
                    if it.strip().lower() == dn:
                        res = win32gui.SendMessage(lb, LB_SETSEL, 1, idx)
                        if res == -1:
                            win32gui.SendMessage(lb, LB_SETCURSEL, idx, 0)
                        selected.append(it)
                        break
            # Notify dialog of ListBox selection change (LBN_SELCHANGE = 1)
            win32gui.SendMessage(dh, WM_COMMAND, (1 << 16) | 528, lb)
            safe_sleep(0.1)
            cm = copy_mode.strip().lower()
            radio_id = "540" if cm == "pilares" else ("539" if "viga" in cm else "537")
            fields = {radio_id: True, "538": bool(copy_drawing)}
            if not intermediate:
                fields["515"] = bool(keep_pillar_data)
            applied = self.fill_dialog(dh, fields, confirm=apply)
            popups = self._confirm_followup_popups(dh, accept_yes=True) if apply else []
            if not apply:
                self.close_dialog(dh)
            return {
                "source": source_floor,
                "destinations_selected": selected,
                "intermediate": intermediate,
                "applied_mode": "OK (copiado)" if apply else "dry-run (fechado com Cancelar; passe --apply para copiar)",
                "fields": applied,
                "confirmations": popups,
            }
        except Exception:
            self.close_dialog(dh)
            raise

    def _fill_file_dialog(self, dlg_hwnd, file_path, confirm=True):
        """Set file path in a standard Win32 #32770 Open/Save File Dialog."""
        edit_hwnd = None
        def find_edit(ch, _):
            nonlocal edit_hwnd
            if edit_hwnd is None and win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch).lower() == "edit":
                edit_hwnd = ch
        win32gui.EnumChildWindows(dlg_hwnd, find_edit, None)
        if not edit_hwnd:
            raise RuntimeError("Campo Edit do diálogo de arquivo não encontrado.")
        user32.SendMessageW(edit_hwnd, WM_SETTEXT, 0, ctypes.c_wchar_p(os.path.abspath(file_path)))
        safe_sleep(0.15)
        if confirm:
            ok_btn = win32gui.GetDlgItem(dlg_hwnd, 1)
            if ok_btn:
                win32gui.PostMessage(ok_btn, BM_CLICK, 0, 0)
            else:
                send_keys("{ENTER}", pause=0.05)
            safe_sleep(0.6)
            # Handle optional overwrite confirmation ('Sim' = id 6)
            for h, t, c in self.list_dialogs():
                if c == "#32770" and h != dlg_hwnd:
                    try:
                        yes_btn = win32gui.GetDlgItem(h, 6)
                    except Exception:
                        yes_btn = 0
                    if yes_btn and win32gui.IsWindowVisible(yes_btn):
                        win32gui.PostMessage(yes_btn, BM_CLICK, 0, 0)
                        safe_sleep(0.4)
        else:
            self.close_dialog(dlg_hwnd)

    def import_croqui(self, floor_name, crq_path, apply=True):
        """Import a .crq file into `floor_name` via Edificação -> Importar croqui..."""
        abs_path = os.path.abspath(crq_path)
        if not os.path.exists(abs_path):
            raise FileNotFoundError(f"Arquivo CRQ não encontrado: {abs_path}")
        dh, dt, _ = self._open_edificacao_menu_item("context", "Importar croqui...", floor_name=floor_name)
        self._fill_file_dialog(dh, abs_path, confirm=apply)
        return {"floor": floor_name, "action": "import_croqui", "file": abs_path, "applied": apply}

    def export_croqui(self, floor_name, crq_path, sublevel=None, apply=True):
        """Export `floor_name`'s croqui (ou subnível, ex.: 'Croqui (altura 158.8)') to a .crq file via Edificação."""
        abs_path = os.path.abspath(crq_path)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        if apply and os.path.exists(abs_path):
            os.remove(abs_path)

        if sublevel:
            # Expand parent floor and right-click the exact sublevel child node via Win32 ClientToScreen!
            check_abort()
            self.ensure_project_open()
            self.cancel_all()
            self._bring_to_front_maximized()
            tv_w32 = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()

            def _find_floor(node):
                if (node.text() or "").strip().lower() == floor_name.strip().lower():
                    return node
                if (node.text() or "").strip().lower() == "pavimentos":
                    try:
                        node.expand()
                        safe_sleep(0.15)
                    except Exception:
                        pass
                for ch in node.children():
                    r = _find_floor(ch)
                    if r is not None:
                        return r
                return None

            rt = tv_w32.tree_root()
            fl_node = None
            while rt is not None and fl_node is None:
                fl_node = _find_floor(rt)
                rt = rt.next_item() if hasattr(rt, "next_item") else None
            if fl_node is None:
                raise ValueError(f"Pavimento '{floor_name}' não encontrado na árvore Edificação.")
            try:
                fl_node.expand()
                safe_sleep(0.2)
            except Exception:
                pass

            sub_needle = sublevel.strip().lower()
            sub_node = None
            for ch in fl_node.children():
                t = (ch.text() or "").strip()
                if t.lower() == sub_needle or sub_needle in t.lower():
                    sub_node = ch
                    break
            if sub_node is None:
                raise ValueError(f"Subnível '{sublevel}' não encontrado sob '{floor_name}'.")
            sub_node.ensure_visible()
            sub_node.select()
            safe_sleep(0.18)
            cr = sub_node.client_rect()
            sx, sy = win32gui.ClientToScreen(self.tree_hwnd, ((cr.left + cr.right) // 2, (cr.top + cr.bottom) // 2))
            before = {h for h, _, _ in self.list_dialogs()}
            # Select sublevel node and open Edificação toolbar 'Ferramentas' (tools -> Exportar croqui...)
            mouse.click(coords=(sx, sy))
            safe_sleep(0.15)
            sub_node.select()
            safe_sleep(0.15)
            p1 = win32gui.GetParent(self.tree_hwnd)
            tb = []
            win32gui.EnumChildWindows(
                p1,
                lambda c, _: tb.append(c) if win32gui.GetClassName(c) == "OWL_Window:F" else None,
                None,
            )
            if not tb:
                raise RuntimeError("Barra de ferramentas 'OWL_Window:F' da Edificação não encontrada.")
            l, t, r, b = win32gui.GetWindowRect(tb[0])
            mouse.click(coords=(l + 78, (t + b) // 2))
            safe_sleep(0.35)
            popups = []
            def cb_pop(h, _):
                if win32gui.IsWindowVisible(h):
                    _, p = win32process.GetWindowThreadProcessId(h)
                    if p == self.pid and win32gui.GetClassName(h) in ("#32768", "Qt672QWindowPopupDropShadowSaveBits"):
                        popups.append(h)
            win32gui.EnumWindows(cb_pop, None)
            if not popups:
                raise RuntimeError(f"Menu 'Ferramentas' da Edificação não abriu para o subnível '{sublevel}'.")
            clicked = None
            for mi in self.app_uia.window(handle=popups[0]).descendants(control_type="MenuItem"):
                txt = (mi.window_text() or "").strip()
                if "exportar croqui" in txt.lower():
                    mr = mi.rectangle()
                    mouse.click(coords=(mr.mid_point().x, mr.mid_point().y))
                    clicked = txt
                    break
            if not clicked:
                send_keys("{ESC}", pause=0.05)
                raise ValueError(f"'Exportar croqui...' não encontrado no menu Ferramentas para '{sublevel}'.")
            safe_sleep(0.55)
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            if not new_dlgs:
                raise RuntimeError("Diálogo de exportação de croqui não abriu para o subnível.")
            dh = new_dlgs[0][0]
        else:
            dh, dt, _ = self._open_edificacao_menu_item("context", "Exportar croqui...", floor_name=floor_name)

        self._fill_file_dialog(dh, abs_path, confirm=apply)
        return {
            "floor": floor_name,
            "sublevel": sublevel,
            "action": "export_croqui",
            "file": abs_path,
            "applied": apply,
            "exists_after": os.path.exists(abs_path),
        }

    # ------------------------------------------------------------------
    # Nova Edificação Wizard (Ctrl+Alt+N — 3-step Qt6 Wizard)
    # ------------------------------------------------------------------

    def _find_qt_popups(self, exclude_hwnd=None):
        pops = []
        def cb(h, _):
            if win32gui.IsWindowVisible(h):
                _, p = win32process.GetWindowThreadProcessId(h)
                if (
                    p == self.pid
                    and h not in (self.main_hwnd, exclude_hwnd)
                    and win32gui.GetClassName(h) == "Qt672QWindowPopupDropShadowSaveBits"
                ):
                    pops.append(h)
        win32gui.EnumWindows(cb, None)
        return pops

    def select_qt_list_item(self, container_uia, target_substr, send_enter=True):
        """
        Seletor universal sem mouse para dropdowns/popups Qt6:
          1. Lê via Windows UI Automation (somente-leitura) todos os `ListItem` e o índice
             corrente (`is_selected()`).
          2. Navega com setas exatas (`{DOWN}`/`{UP}` × delta) + `{ENTER}` (ou digitação
             type-ahead + `{ENTER}` para listas longas com |delta| > 30).
        IMPORTANTE: Não usa UIA `it.select()`, pois no Qt6 `QComboBox` o `SelectionItemPattern`
        destaca visualmente o item sem mover `QListView::currentIndex()`, fazendo o `{ENTER}`
        ativar o item antigo em vez do novo! Setas + Enter movem `currentIndex()` e disparam
        `QComboBox::activated(int)` de verdade.
        """
        check_abort()
        litems = [it for it in container_uia.descendants(control_type="ListItem") if (it.window_text() or "").strip()]
        needle = str(target_substr).strip().lower()

        target_idx = None
        target_txt = None
        for exact in (True, False):
            for idx, it in enumerate(litems):
                txt = (it.window_text() or "").strip()
                if (txt.lower() == needle) if exact else (needle in txt.lower()):
                    target_idx = idx
                    target_txt = txt
                    break
            if target_idx is not None:
                break

        if target_idx is None:
            return None

        cur_idx = 0
        for idx, it in enumerate(litems):
            try:
                if it.is_selected():
                    cur_idx = idx
                    break
            except Exception:
                pass

        delta = target_idx - cur_idx
        if abs(delta) <= 30:
            key = "{DOWN}" if delta > 0 else "{UP}"
            for _ in range(abs(delta)):
                send_keys(key, pause=0.04)
            safe_sleep(0.12)
            if send_enter:
                send_keys("{ENTER}", pause=0.05)
                safe_sleep(0.3)
            return {"mode": "keyboard_arrows", "index": target_idx, "delta": delta, "value": target_txt}

        send_keys(target_txt, with_spaces=True, pause=0.01)
        safe_sleep(0.25)
        if send_enter:
            send_keys("{ENTER}", pause=0.05)
            safe_sleep(0.3)
        return {"mode": "keyboard_typeahead", "index": target_idx, "value": target_txt}

    def _select_qt_prop_dropdown(self, dlg_hwnd, qw, label, target_substr):
        """
        Universal resolution/DPI-safe selector for QtPropertyEditorView dropdowns:
          1. Open Qt popup ListView on the property's value cell
          2. Select matching ListItem via native Windows UIA `SelectionItemPattern.Select()` + Enter
             (or exact arrow-key / type-ahead fallback — zero mouse clicking on dropdown rows!)
        """
        check_abort()
        its = qw.descendants(control_type="TreeItem")
        vi = None
        for i, it in enumerate(its):
            if (it.window_text() or "").strip().lower() == label.lower() and i + 1 < len(its):
                vi = its[i + 1]
                break
        if vi is None:
            raise RuntimeError(f"Propriedade '{label}' não encontrada na tabela do Passo 2.")

        r = vi.rectangle()
        mouse.click(coords=(r.left + 40, r.mid_point().y))
        safe_sleep(0.3)
        pops = self._find_qt_popups(exclude_hwnd=dlg_hwnd)
        if not pops:
            mouse.click(coords=(r.right - 20, r.mid_point().y))
            safe_sleep(0.3)
            pops = self._find_qt_popups(exclude_hwnd=dlg_hwnd)
        if not pops:
            raise RuntimeError(f"Popup dropdown de '{label}' não abriu.")

        pw = self.app_uia.window(handle=pops[0])
        res = self.select_qt_list_item(pw, target_substr, send_enter=True)
        if res:
            return res

        # Final fallback if item is virtualized until typed
        send_keys(target_substr, with_spaces=True, pause=0.01)
        safe_sleep(0.3)
        send_keys("{ENTER}", pause=0.05)
        safe_sleep(0.25)
        return {"mode": "typed+enter", "value": target_substr}

    def new_project(
        self,
        name,
        directory=None,
        modelo=None,
        empreendimento=None,
        tipo="Residencial",
        categoria="Multifamiliar/Condomínios",
        iniciativa="Privada",
        endereco="",
        pais="Brasil",
        estado="Acre (AC)",
        municipio="Acrelândia",
        floors=None,
        nivel_solo_cm=None,
        save_current=False,
        apply=False,
        timeout=20.0,
    ):
        """
        Create a new AltoQi Eberick structural project via the 3-step 'Nova edificação' wizard.
        Only `name` is required; all other Step 2 mandatory fields use clean defaults.
        `floors`: optional bottom-to-top list of dicts, e.g.:
            [{"name": "Baldrame", "height_cm": 150, "repetitions": 1},
             {"name": "Térreo", "height_cm": 300, "repetitions": 1}, ...]
            (supports `level_cm` instead of `height_cm` if desired).
        Defaults to dry-run (stops at Step 3 and clicks Cancelar) unless `apply=True`.
        """
        check_abort()
        if not name or not str(name).strip():
            raise ValueError("O nome do projeto ('name') é obrigatório.")
        name = str(name).strip()
        empreendimento = str(empreendimento).strip() if empreendimento else name

        self.cancel_all()
        self.focus()

        # Try Ctrl+Alt+N first; fallback to Arquivo -> Novo -> Nova edificação... (works even on Notícias tab!)
        send_keys("^%n", pause=0.05)
        safe_sleep(0.75)

        for h, t, c in self.list_dialogs():
            if "nova edifica" not in t.lower():
                self._confirm_followup_popups(0, accept_yes=bool(save_current))
                safe_sleep(0.45)

        wiz = [x for x in self.list_dialogs() if "nova edifica" in x[1].lower()]
        if not wiz:
            self.focus()
            mouse.click(coords=(44, 48))
            safe_sleep(0.35)
            for ph in self._find_qt_popups():
                for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                    if (mi.window_text() or "").strip() == "Novo":
                        mr = mi.rectangle()
                        mouse.move(coords=(mr.mid_point().x, mr.mid_point().y))
                        break
            safe_sleep(0.35)
            clicked_new = False
            for ph in self._find_qt_popups():
                for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                    if (mi.window_text() or "").strip() == "Nova edificação...":
                        mr = mi.rectangle()
                        mouse.click(coords=(mr.mid_point().x, mr.mid_point().y))
                        clicked_new = True
                        break
                if clicked_new:
                    break
            safe_sleep(0.8)
            for h, t, c in self.list_dialogs():
                if "nova edifica" not in t.lower():
                    self._confirm_followup_popups(0, accept_yes=bool(save_current))
                    safe_sleep(0.45)
            wiz = [x for x in self.list_dialogs() if "nova edifica" in x[1].lower()]

        if not wiz:
            raise RuntimeError(f"Assistente 'Nova edificação' não abriu. Diálogos: {self.list_dialogs()}")
        dh = wiz[0][0]

        def click_wizard_btn(text_substr, auto_id=None):
            qw_cur = self.app_uia.window(handle=dh)
            for b in qw_cur.descendants(control_type="Button"):
                if auto_id and b.element_info.automation_id == auto_id:
                    b.click_input()
                    return True
                if text_substr and text_substr.lower() in (b.window_text() or "").lower():
                    b.click_input()
                    return True
            return False

        try:
            qw = self.app_uia.window(handle=dh)

            # --- STEP 1: Identificação + Criar em + Modelo ---
            chosen_dir = None
            if directory:
                abs_dir = os.path.abspath(directory)
                os.makedirs(abs_dir, exist_ok=True)
                path_lbl = None
                for t in qw.descendants(control_type="Text"):
                    if ":\\" in (t.window_text() or ""):
                        path_lbl = t
                        break
                if not path_lbl:
                    raise RuntimeError("Link 'Criar em' não encontrado no Passo 1.")
                before = {h for h, _, _ in self.list_dialogs()}
                pr = path_lbl.rectangle()
                mouse.click(coords=(pr.left + 30, pr.mid_point().y))
                safe_sleep(0.6)
                new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
                if not new_dlgs:
                    raise RuntimeError("Diálogo 'Criar em' não abriu.")
                fh = new_dlgs[0][0]
                ed_h = self._find_visible_ctrl(fh, 1152)
                if not ed_h:
                    self.close_dialog(fh)
                    raise RuntimeError("Campo Edit 'Pasta:' (id=1152) não encontrado em 'Criar em'.")
                user32.SendMessageW(ed_h, WM_SETTEXT, 0, ctypes.c_wchar_p(abs_dir))
                safe_sleep(0.15)
                ok_h = win32gui.GetDlgItem(fh, 1)
                win32gui.PostMessage(ok_h, BM_CLICK, 0, 0)
                safe_sleep(0.5)

            for t in qw.descendants(control_type="Text"):
                txt = (t.window_text() or "").strip()
                if ":\\" in txt:
                    chosen_dir = txt
                    break

            # Fill project Name
            ed = qw.descendants(control_type="Edit")[0]
            er = ed.rectangle()
            mouse.click(coords=(er.mid_point().x, er.mid_point().y))
            safe_sleep(0.1)
            send_keys("{END}+{HOME}{BACKSPACE}" + name, with_spaces=True, pause=0.015)
            safe_sleep(0.2)

            # Optional Modelo selection
            chosen_modelo = None
            if modelo:
                cbs = qw.descendants(control_type="ComboBox")
                if cbs:
                    cbs[0].expand()
                    safe_sleep(0.25)
                    for it in cbs[0].descendants(control_type="ListItem"):
                        if modelo.lower() in (it.window_text() or "").lower():
                            ir = it.rectangle()
                            mouse.click(coords=(ir.mid_point().x, ir.mid_point().y))
                            chosen_modelo = it.window_text()
                            break
                    safe_sleep(0.2)

            # Advance Step 1 -> Step 2
            click_wizard_btn("avançar", auto_id="__qt__passive_wizardbutton1")
            safe_sleep(0.7)

            # --- STEP 2: Propriedades da edificação ---
            qw = self.app_uia.window(handle=dh)

            def set_text_prop(lbl, val):
                its = qw.descendants(control_type="TreeItem")
                for i, it in enumerate(its):
                    if (it.window_text() or "").strip().lower() == lbl.lower() and i + 1 < len(its):
                        vr = its[i + 1].rectangle()
                        mouse.click(coords=(vr.left + 40, vr.mid_point().y))
                        safe_sleep(0.2)
                        send_keys("{END}+{HOME}{BACKSPACE}" + str(val), with_spaces=True, pause=0.015)
                        safe_sleep(0.15)
                        return True
                return False

            set_text_prop("Nome do empreendimento", empreendimento)
            if endereco:
                set_text_prop("Endereço", endereco)

            step2_selected = {}
            for lbl, val in [
                ("Tipo", tipo),
                ("Categoria", categoria),
                ("Iniciativa", iniciativa),
                ("País", pais),
                ("Estado", estado),
                ("Município", municipio),
            ]:
                step2_selected[lbl] = self._select_qt_prop_dropdown(dh, qw, lbl, val)

            # Read back Step 2 table before advancing
            its = qw.descendants(control_type="TreeItem")
            step2_table = {}
            for i in range(0, len(its) - 1, 2):
                k = (its[i].window_text() or "").strip()
                v = (its[i + 1].window_text() or "").strip()
                if k:
                    step2_table[k] = v

            # Advance Step 2 -> Step 3
            click_wizard_btn("avançar", auto_id="__qt__passive_wizardbutton1")
            safe_sleep(0.7)

            # Check if any validation popup blocked Step 2 -> Step 3
            for h, t, c in self.list_dialogs():
                if h != dh:
                    sc = self.dump_dialog_schema(h, crawl_tabs=False)
                    txts = [x.get("text") for x in sc.get("controls", []) if x.get("text")]
                    self.close_dialog(h)
                    raise ValueError(f"Validação do Passo 2 recusou avanço: {txts}")

            # --- STEP 3: Pavimentos (TQtGrid) + Nível do solo + OK ---
            qw = self.app_uia.window(handle=dh)

            if floors:
                def edit_grid_cell(row_idx, col_idx, val_str):
                    dis = qw.descendants(control_type="DataItem")
                    idx = row_idx * 4 + col_idx
                    if idx >= len(dis):
                        raise RuntimeError(f"Célula TQtGrid ({row_idx},{col_idx}) fora do intervalo (total={len(dis)}).")
                    cr = dis[idx].rectangle()
                    mouse.double_click(coords=(cr.mid_point().x, cr.mid_point().y))
                    safe_sleep(0.2)
                    send_keys("{END}+{HOME}{BACKSPACE}" + str(val_str) + "{ENTER}", with_spaces=True, pause=0.015)
                    safe_sleep(0.25)

                tbtns = [b for b in qw.descendants(control_type="Button") if b.element_info.class_name == "QToolButton"]
                for i, fl in enumerate(floors):
                    check_abort()
                    if i > 0:
                        # Select current top row (row 0) and click ToolButton[0] ('Inserir acima')
                        dis = qw.descendants(control_type="DataItem")
                        r0 = dis[0].rectangle()
                        mouse.click(coords=(r0.mid_point().x, r0.mid_point().y))
                        safe_sleep(0.15)
                        tbtns[0].click_input()
                        safe_sleep(0.3)

                    edit_grid_cell(0, 0, fl["name"])
                    reps = fl.get("repetitions", 1)
                    if reps is not None and int(reps) != 1:
                        edit_grid_cell(0, 1, str(int(reps)))
                    if fl.get("height_cm") is not None:
                        edit_grid_cell(0, 2, self._fmt_num(fl["height_cm"]))
                    elif fl.get("level_cm") is not None:
                        edit_grid_cell(0, 3, self._fmt_num(fl["level_cm"]))
                    if i == 0 and fl.get("height_cm") is not None and fl.get("level_cm") is not None and float(fl["level_cm"]) != 0.0:
                        edit_grid_cell(0, 3, self._fmt_num(fl["level_cm"]))

            if nivel_solo_cm is not None:
                eds = qw.descendants(control_type="Edit")
                if eds:
                    r = eds[0].rectangle()
                    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                    safe_sleep(0.1)
                    send_keys("{END}+{HOME}{BACKSPACE}" + self._fmt_num(nivel_solo_cm), pause=0.015)
                    safe_sleep(0.15)

            s3 = self.dump_qt_dialog_schema(dh)
            data_items = [c["text"] for c in s3["controls"] if c.get("control_type") == "DataItem"]
            init_floors = []
            for i in range(0, len(data_items) - 3, 4):
                init_floors.append({
                    "nome": data_items[i],
                    "repeticoes": int(data_items[i + 1]) if data_items[i + 1].isdigit() else data_items[i + 1],
                    "altura_cm": float(data_items[i + 2].replace(",", ".")),
                    "nivel_cm": float(data_items[i + 3].replace(",", ".")),
                })

            if not apply:
                click_wizard_btn("cancelar", auto_id="qt_wizard_cancel")
                safe_sleep(0.35)
                return {
                    "applied_mode": "dry-run (parou no Passo 3 e fechou com Cancelar; passe --apply para criar)",
                    "name": name,
                    "directory": chosen_dir,
                    "modelo": chosen_modelo,
                    "step2_selected": step2_selected,
                    "step2_table": step2_table,
                    "step3_initial_floors": init_floors,
                }

            # Click OK (qt_wizard_finish) to create the project!
            click_wizard_btn("ok", auto_id="qt_wizard_finish")
            safe_sleep(0.6)
            popups = self._confirm_followup_popups(dh, accept_yes=True)

            # Wait until the new project opens in Eberick's title bar
            end = time.time() + timeout
            while time.time() < end:
                check_abort()
                cur_prj = self.get_project_name()
                if cur_prj and name.lower() in cur_prj.lower() and not win32gui.IsWindowVisible(dh):
                    safe_sleep(1.0)
                    self.tree_hwnd = None
                    def cb_ch(ch, _):
                        if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch) == "SysTreeView32":
                            self.tree_hwnd = ch
                    win32gui.EnumChildWindows(self.main_hwnd, cb_ch, None)
                    self._refresh_status_bar()
                    return {
                        "applied_mode": "OK (projeto criado e aberto)",
                        "opened_project": cur_prj,
                        "name": name,
                        "directory": chosen_dir,
                        "modelo": chosen_modelo,
                        "step2_selected": step2_selected,
                        "step3_initial_floors": init_floors,
                        "confirmations": popups,
                    }
                safe_sleep(0.25)

            raise RuntimeError(f"Timeout aguardando abertura da nova edificação '{name}'. Título atual: '{self.get_window_title()}'")
        except Exception:
            if win32gui.IsWindow(dh) and win32gui.IsWindowVisible(dh):
                self.close_dialog(dh)
            raise

    # ------------------------------------------------------------------
    # CAD Guide Lines & Cleanup Helpers + High-level Staircase Launch
    # ------------------------------------------------------------------

    def draw_line(self, p1, p2):
        """Draw a single CAD construction/guide line from p1=(x1,y1) to p2=(x2,y2) using native `linha`."""
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self.send_command("linha", wait_after=0.35)
        self.send_coord(p1[0], p1[1], wait_after=0.3)
        self.send_coord(p2[0], p2[1], wait_after=0.3)
        self.cancel_all()
        return {"start": list(p1), "end": list(p2)}

    def delete_at_points(self, points):
        """Delete CAD elements at the given (x,y) coordinates using native `apagar` + Enter."""
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self.send_command("apagar", wait_after=0.35)
        for pt in points:
            self.send_coord(pt[0], pt[1], wait_after=0.3)
        self.focus()
        send_keys("{ENTER}", pause=0.05)
        safe_sleep(0.4)
        self.cancel_all()
        return {"deleted_at": [list(p) for p in points]}

    @staticmethod
    def _extend_guide_segment(p1, p2, ext_cm=45.0):
        """
        Extend segment p1->p2 past p2 by `ext_cm` so the cleanup pick point lies strictly
        on the temporary guide line tail (never overlapping structural bars created along p1->p2!).
        Returns (p1, p2_extended, mid_pick, cleanup_pick).
        """
        import math
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        L = math.hypot(dx, dy)
        if L < 1e-6:
            raise ValueError(f"Linha guia de comprimento zero: {p1} -> {p2}")
        ux, uy = dx / L, dy / L
        p2_ext = (round(p2[0] + ux * ext_cm, 3), round(p2[1] + uy * ext_cm, 3))
        mid_pick = (round((p1[0] + p2[0]) / 2.0, 3), round((p1[1] + p2[1]) / 2.0, 3))
        cleanup_pick = (round(p2[0] + ux * (ext_cm * 0.6), 3), round(p2[1] + uy * (ext_cm * 0.6), 3))
        return p1, p2_ext, mid_pick, cleanup_pick

    def launch_stair_flight(
        self,
        floor_top,
        stair_name,
        pt_apoio,
        pt_lat1=None,
        pt_lat2=None,
        pt_base=None,
        floor_base=None,
        create_stair=False,
        flight_name=None,
        grupo=None,
        tipo=None,
        espessura=None,
        piso=None,
        espelho=None,
        primeira_face=None,
        revestimento=None,
        acidental=None,
        clear_extra=False,
        clear_temp=False,
        lateral_width=0,
        adjust_steps=True,
        guide_lat1=None,
        guide_lat2=None,
        cleanup_guides=True,
    ):
        """
        Launch a complete staircase flight ('lance') from `floor_top` down to `floor_base` purely by coordinates:
          0. Optionally draws temporary extended guide lines (`guide_lat1`=(p1,p2), `guide_lat2`=(p1,p2))
             when lateral beams/architecture lines don't exist on `floor_top`!
          1. Opens `floor_top` croqui and invokes `lance`
          2. Idempotently clicks '+' (id=996) -> sub-dialog 'Escada' (id=801) ONLY if `stair_name` is missing
          3. Selects `stair_name` in ComboBox id=995, applies all flight parameters, confirms OK
          4. Feeds exact coordinates: apoio -> lateral 1 -> lateral 2 (verifying prompt advancement each step!)
          5. Handles mid-dialog 'Barra' (id=803 Largura, id=806 Nível inferior) -> OK
          6. Feeds `pt_base` coordinate on the lower floor croqui
          7. If 'Ajustar degraus' opens (not opened for Tipo='Rampa'), optionally clicks id=109 'Ajustar' -> OK
          8. If guide lines were drawn and `cleanup_guides=True`, switches back to `floor_top` and deletes
             the temporary guide lines cleanly at their non-overlapping extension tails!
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        active_tab = self.open_pavimento_croqui(floor_top)

        # Step 0: Draw temporary extended guide lines if requested
        guides_drawn = []
        cleanup_pts = []
        if guide_lat1 is not None:
            g1_s, g1_e, g1_mid, g1_clean = self._extend_guide_segment(guide_lat1[0], guide_lat1[1])
            guides_drawn.append(self.draw_line(g1_s, g1_e))
            cleanup_pts.append(g1_clean)
            if pt_lat1 is None:
                pt_lat1 = g1_mid
        if guide_lat2 is not None:
            g2_s, g2_e, g2_mid, g2_clean = self._extend_guide_segment(guide_lat2[0], guide_lat2[1])
            guides_drawn.append(self.draw_line(g2_s, g2_e))
            cleanup_pts.append(g2_clean)
            if pt_lat2 is None:
                pt_lat2 = g2_mid
        if pt_lat1 is None or pt_lat2 is None or pt_base is None:
            raise ValueError("Informe pt_lat1/guide_lat1, pt_lat2/guide_lat2 e pt_base.")

        before = {h for h, _, _ in self.list_dialogs()}
        self.send_command("lance", wait_after=0.55)
        new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not new_dlgs:
            raise RuntimeError(f"Diálogo 'Lance de escada' não abriu em '{floor_top}'. Prompt='{self.get_prompt()}'")
        dh, dt, _ = new_dlgs[0]

        created_stair = False
        cb_hwnd = self._find_visible_ctrl(dh, 995)
        existing_stairs = get_combo_items(cb_hwnd) if cb_hwnd else []
        already_exists = bool(stair_name and stair_name.lower() in [s.lower() for s in existing_stairs])
        if (create_stair or stair_name) and not already_exists:
            plus_btn = self._find_visible_ctrl(dh, 996)
            if not plus_btn:
                self.close_dialog(dh)
                raise RuntimeError("Botão '+' (id=996) ao lado do dropdown 'Escada' não encontrado.")
            before_plus = {h for h, _, _ in self.list_dialogs()}
            win32gui.PostMessage(plus_btn, BM_CLICK, 0, 0)
            safe_sleep(0.5)
            plus_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_plus]
            if plus_dlgs:
                ph = plus_dlgs[0][0]
                self.set_edit_value(ph, 801, stair_name)
                self.click_button(ph, 1)
                safe_sleep(0.35)
                created_stair = True

        # Clear Extra / Temperatura e retração if requested and Remover button is enabled
        if clear_extra:
            rem_ex = self._find_visible_ctrl(dh, 1112)
            if rem_ex and win32gui.IsWindowEnabled(rem_ex):
                win32gui.PostMessage(rem_ex, BM_CLICK, 0, 0)
                safe_sleep(0.2)
        if clear_temp:
            rem_tm = self._find_visible_ctrl(dh, 1281)
            if rem_tm and win32gui.IsWindowEnabled(rem_tm):
                win32gui.PostMessage(rem_tm, BM_CLICK, 0, 0)
                safe_sleep(0.2)

        # Apply Tipo FIRST because switching Tipo (e.g. Rampa vs Plissada) enables/disables Piso/Espelho/Primeira face!
        fields = {"995": stair_name}
        if flight_name is not None:
            fields["993"] = str(flight_name)
        if grupo is not None:
            fields["1235"] = str(grupo)
        if tipo is not None:
            fields["1122"] = str(tipo)
        if espessura is not None:
            fields["1124"] = self._fmt_num(espessura)
        if revestimento is not None:
            fields["1105"] = self._fmt_num(revestimento)
        if acidental is not None:
            fields["1102"] = self._fmt_num(acidental)

        is_rampa = bool(tipo and "rampa" in str(tipo).lower())
        if not is_rampa:
            if piso is not None:
                fields["1127"] = self._fmt_num(piso)
            if espelho is not None:
                fields["1130"] = self._fmt_num(espelho)
            if primeira_face is not None:
                fields["1133"] = self._fmt_num(primeira_face)

        applied_lance = self.fill_dialog(dh, fields, confirm=True)
        safe_sleep(0.45)

        # Feed the 3 top-floor lines (apoio, lateral 1, lateral 2) with strict prompt-advancement checks!
        prompts_trace = []
        for idx_pt, (tag, pt) in enumerate([("apoio", pt_apoio), ("lateral_1", pt_lat1), ("lateral_2", pt_lat2)]):
            pb = self.get_prompt()
            self.send_coord(pt[0], pt[1], wait_after=0.5)
            pa = self.get_prompt()
            dlgs_now = self.list_dialogs()
            prompts_trace.append({
                "step": tag,
                "coord": list(pt),
                "prompt_before": pb,
                "prompt_after": pa,
                "dialogs": [t for _, t, _ in dlgs_now],
            })
            # Check for unexpected alert popup (e.g. 'As linhas são paralelas.')
            if idx_pt < 2 and dlgs_now:
                ah, at, _ = dlgs_now[0]
                asc = self.dump_dialog_schema(ah, crawl_tabs=False)
                txts = [c.get("text") for c in asc.get("controls", []) if c.get("class", "").lower() == "static" and c.get("text")]
                self.close_dialog(ah)
                self.cancel_all()
                raise RuntimeError(f"Erro no passo '{tag}' coord={pt}: '{at}' -> {txts}")
            # Verify prompt actually advanced (or Barra opened on lateral_2)
            if idx_pt < 2 and pa == pb:
                self.cancel_all()
                raise RuntimeError(
                    f"Coordenada {pt} no passo '{tag}' não selecionou nenhuma viga/barra (prompt permaneceu em '{pb}'). "
                    f"Verifique o eixo geométrico real (incluindo excentricidades 644..647 do CRQ)."
                )
            if idx_pt == 2 and not dlgs_now and pa == pb:
                self.cancel_all()
                raise RuntimeError(
                    f"Coordenada {pt} no passo 'lateral_2' não selecionou a 3ª linha e o diálogo 'Barra' não abriu (prompt='{pb}')."
                )

        # Handle mid-dialog 'Barra' (Largura id=803, Nível inferior id=806)
        barra_applied = None
        mid_dlgs = self.list_dialogs()
        if mid_dlgs:
            mh = mid_dlgs[0][0]
            bfields = {"803": self._fmt_num(lateral_width)}
            if floor_base:
                bfields["806"] = floor_base
            barra_applied = self.fill_dialog(mh, bfields, confirm=True)
            safe_sleep(0.55)

        # Feed base line coordinate on lower floor croqui
        pb_base = self.get_prompt()
        self.send_coord(pt_base[0], pt_base[1], wait_after=0.65)
        prompts_trace.append({"step": "base", "coord": list(pt_base), "prompt_before": pb_base, "prompt_after": self.get_prompt()})

        # Handle 'Ajustar degraus' dialog (skipped automatically for Tipo='Rampa')
        adjusted_values = None
        followups = []
        adj_dlgs = self.list_dialogs()
        if adj_dlgs:
            ah, at, _ = adj_dlgs[0]
            if "ajustar" in at.lower():
                if adjust_steps:
                    self.click_button(ah, 109)  # 'Ajustar'
                    safe_sleep(0.4)
                asc = self.dump_dialog_schema(ah, crawl_tabs=False)
                adjusted_values = {c.get("label") or str(c["id"]): c.get("value") for c in asc.get("controls", []) if c.get("class") == "Edit"}
                self.click_button(ah, 1)
                safe_sleep(0.45)
                followups = self._confirm_followup_popups(ah, accept_yes=True)
            else:
                asc = self.dump_dialog_schema(ah, crawl_tabs=False)
                txts = [c.get("text") for c in asc.get("controls", []) if c.get("class", "").lower() == "static" and c.get("text")]
                self.close_dialog(ah)
                self.cancel_all()
                raise RuntimeError(f"Diálogo inesperado após selecionar base: '{at}' -> {txts}")

        self.cancel_all()

        # Step 8: Clean up temporary guide lines on `floor_top` (safe tail pick!)
        guides_cleaned = None
        if cleanup_pts and cleanup_guides:
            self.open_pavimento_croqui(floor_top)
            guides_cleaned = self.delete_at_points(cleanup_pts)

        return {
            "floor_top": floor_top,
            "active_tab": active_tab,
            "stair_name": stair_name,
            "created_new_stair": created_stair,
            "guides_drawn": guides_drawn,
            "guides_cleaned": guides_cleaned,
            "lance_applied": applied_lance,
            "barra_applied": barra_applied,
            "adjusted_steps": adjusted_values,
            "adjust_clicked": bool(adj_dlgs and adjust_steps),
            "confirmations": followups,
            "trace": prompts_trace,
        }

    def launch_stair_landing(
        self,
        floor,
        stair_name,
        pt_interior,
        landing_name=None,
        grupo=None,
        espessura=None,
        elevacao=None,
        revestimento=None,
        acidental=None,
        clear_extra=False,
        clear_temp=False,
        create_stair=False,
    ):
        """
        Launch a staircase landing ('patamar') on `floor` at `pt_interior=(x,y)`:
          1. Opens `floor` croqui and invokes `patamar`
          2. Idempotently clicks '+' (id=578) if `stair_name` is missing in ComboBox id=577
          3. Applies parameters (id=801 Nome, 577 Escada, 1235 Grupo, 562 Acidental, 561 Revestimento,
             558 Espessura, 572 Elevação), confirms OK
          4. Sends `pt_interior` to 'Patamar de escada-Ponto no interior' and cancels cleanly
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        active_tab = self.open_pavimento_croqui(floor)

        before = {h for h, _, _ in self.list_dialogs()}
        self.send_command("patamar", wait_after=0.55)
        new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not new_dlgs:
            raise RuntimeError(f"Diálogo 'Patamar de escada' não abriu em '{floor}'. Prompt='{self.get_prompt()}'")
        dh, dt, _ = new_dlgs[0]

        created_stair = False
        cb_hwnd = self._find_visible_ctrl(dh, 577)
        existing_stairs = get_combo_items(cb_hwnd) if cb_hwnd else []
        already_exists = bool(stair_name and stair_name.lower() in [s.lower() for s in existing_stairs])
        if (create_stair or stair_name) and not already_exists:
            plus_btn = self._find_visible_ctrl(dh, 578)
            if not plus_btn:
                self.close_dialog(dh)
                raise RuntimeError("Botão '+' (id=578) ao lado de Escada em Patamar não encontrado.")
            before_plus = {h for h, _, _ in self.list_dialogs()}
            win32gui.PostMessage(plus_btn, BM_CLICK, 0, 0)
            safe_sleep(0.5)
            plus_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_plus]
            if plus_dlgs:
                ph = plus_dlgs[0][0]
                self.set_edit_value(ph, 801, stair_name)
                self.click_button(ph, 1)
                safe_sleep(0.35)
                created_stair = True

        if clear_extra:
            rem_ex = self._find_visible_ctrl(dh, 651)
            if rem_ex and win32gui.IsWindowEnabled(rem_ex):
                win32gui.PostMessage(rem_ex, BM_CLICK, 0, 0)
                safe_sleep(0.2)
        if clear_temp:
            rem_tm = self._find_visible_ctrl(dh, 1281)
            if rem_tm and win32gui.IsWindowEnabled(rem_tm):
                win32gui.PostMessage(rem_tm, BM_CLICK, 0, 0)
                safe_sleep(0.2)

        fields = {"577": stair_name}
        if landing_name is not None:
            fields["801"] = str(landing_name)
        if grupo is not None:
            fields["1235"] = str(grupo)
        if espessura is not None:
            fields["558"] = self._fmt_num(espessura)
        if elevacao is not None:
            fields["572"] = self._fmt_num(elevacao)
        if revestimento is not None:
            fields["561"] = self._fmt_num(revestimento)
        if acidental is not None:
            fields["562"] = self._fmt_num(acidental)

        applied = self.fill_dialog(dh, fields, confirm=True)
        safe_sleep(0.45)

        pb = self.get_prompt()
        self.send_coord(pt_interior[0], pt_interior[1], wait_after=0.5)
        pa = self.get_prompt()
        dlgs_after = self.list_dialogs()
        if dlgs_after:
            ah, at, _ = dlgs_after[0]
            asc = self.dump_dialog_schema(ah, crawl_tabs=False)
            txts = [c.get("text") for c in asc.get("controls", []) if c.get("class", "").lower() == "static" and c.get("text")]
            self.close_dialog(ah)
            self.cancel_all()
            raise RuntimeError(f"Erro ao lançar patamar em {pt_interior}: '{at}' -> {txts}")

        self.cancel_all()
        return {
            "floor": floor,
            "active_tab": active_tab,
            "stair_name": stair_name,
            "created_new_stair": created_stair,
            "patamar_applied": applied,
            "point": list(pt_interior),
            "prompt_before": pb,
            "prompt_after": pa,
        }

    # ------------------------------------------------------------------
    # BIM / IFC Models ('Modelos 3D' & 'Arquivo -> Interoperabilidade BIM')
    # ------------------------------------------------------------------

    def _open_arquivo_submenu_item(self, submenu_substr, item_substr, wait_dialog=True):
        """Open Arquivo (44, 48) -> <submenu> -> <item> via UIA MenuItems (works for all Principal commands)."""
        check_abort()
        self.cancel_all()
        self.focus()
        before = {h for h, _, _ in self.list_dialogs()}
        mouse.click(coords=(44, 48))
        safe_sleep(0.4)
        sub_low = submenu_substr.strip().lower()
        hovered = False
        for exact in (True, False):
            for ph in self._find_qt_popups():
                for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                    txt = (mi.window_text() or "").strip()
                    if (txt.lower() == sub_low) if exact else (sub_low in txt.lower()):
                        r = mi.rectangle()
                        if r.left > 0 and r.top > 0:
                            mouse.move(coords=(r.mid_point().x, r.mid_point().y))
                            hovered = True
                            break
                if hovered:
                    break
            if hovered:
                break
        safe_sleep(0.45)
        clicked = None
        item_low = item_substr.strip().lower()
        for ph in self._find_qt_popups():
            for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                txt = (mi.window_text() or "").strip()
                if item_low in txt.lower():
                    r = mi.rectangle()
                    if r.left > 0 and r.top > 0:
                        mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                        clicked = txt
                        break
            if clicked:
                break
        if not clicked:
            send_keys("{ESC}{ESC}", pause=0.05)
            raise ValueError(f"Item '{item_substr}' não encontrado em Arquivo -> {submenu_substr}.")
        if not wait_dialog:
            safe_sleep(0.4)
            return None
        for _ in range(15):
            safe_sleep(0.15)
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            if new_dlgs:
                return new_dlgs[0]
        raise RuntimeError(f"Diálogo para '{clicked}' não abriu.")

    def list_ifc_models(self):
        """List all linked 3D/IFC models under 'Modelos 3D' in the Edificação SysTreeView32."""
        check_abort()
        self.ensure_project_open()
        if not self.tree_hwnd:
            return {"projeto": self.get_project_name(), "modelos_3d": []}
        tv = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()

        def find_m3d(node):
            if (node.text() or "").strip().lower() == "modelos 3d":
                return node
            for ch in node.children():
                res = find_m3d(ch)
                if res is not None:
                    return res
            return None

        root = tv.tree_root()
        m3d = None
        while root is not None and m3d is None:
            m3d = find_m3d(root)
            root = root.next_item() if hasattr(root, "next_item") else None

        models = []
        if m3d is not None:
            try:
                m3d.expand()
                safe_sleep(0.15)
            except Exception:
                pass
            for ch in m3d.children():
                txt = (ch.text() or "").strip()
                if txt:
                    models.append(txt)
        return {"projeto": self.get_project_name(), "modelos_3d": models}

    def link_ifc(self, ifc_path, apply=True, timeout=30.0):
        """
        Link an external .ifc / 3D model into the open Eberick project via
        'Arquivo -> Interoperabilidade BIM -> Vincular modelo 3D...' (or Edificação -> Modelos 3D -> Vincular...).
        """
        check_abort()
        self.ensure_project_open()
        abs_path = os.path.abspath(ifc_path)
        if not os.path.exists(abs_path):
            raise FileNotFoundError(f"Arquivo IFC não encontrado: {abs_path}")

        expected_stem = os.path.splitext(os.path.basename(abs_path))[0]
        dh, dt, _ = self._open_arquivo_submenu_item("Interoperabilidade BIM", "Vincular modelo 3D")
        self._fill_file_dialog(dh, abs_path, confirm=apply)

        if not apply:
            return {
                "action": "link_ifc",
                "file": abs_path,
                "applied_mode": "dry-run (fechado com Cancelar)",
            }

        # Wait until the linked model appears under 'Modelos 3D' in Edificação tree
        end = time.time() + timeout
        linked_list = []
        while time.time() < end:
            check_abort()
            linked_list = self.list_ifc_models().get("modelos_3d", [])
            if any(expected_stem.lower() in m.lower() for m in linked_list):
                break
            safe_sleep(0.5)

        return {
            "action": "link_ifc",
            "file": abs_path,
            "applied": True,
            "found_in_tree": any(expected_stem.lower() in m.lower() for m in linked_list),
            "modelos_3d": linked_list,
        }

    def get_ifc_options(self):
        """Read live settings from 'Arquivo -> Interoperabilidade BIM -> Opções modelos 3D...' (read-only)."""
        dh, dt, _ = self._open_arquivo_submenu_item("Interoperabilidade BIM", "Opções modelos 3D")
        try:
            sc = self.dump_dialog_schema(dh, crawl_tabs=True)
            sc.pop("_subdialog_btn_hwnds", None)
            return sc
        finally:
            self.close_dialog(dh)

    def export_ifc(self, name=None, destination_dir=None, fmt="IFC", profile=None, apply=False):
        """
        Export the structural 3D model via 'Arquivo -> Interoperabilidade BIM -> Exportar modelo 3D...'
        (TQtExport3DModelsForm). Defaults to dry-run (Cancelar) unless `apply=True`.
        """
        dh, dt, _ = self._open_arquivo_submenu_item("Interoperabilidade BIM", "Exportar modelo 3D")
        try:
            qw = self.app_uia.window(handle=dh)

            def by_aid(aid_suffix):
                for c in qw.descendants():
                    if (c.element_info.automation_id or "").endswith(aid_suffix):
                        return c
                return None

            applied = {}
            if name:
                ed = by_aid("groupIdentification.lineEdit")
                if ed:
                    r = ed.rectangle()
                    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                    safe_sleep(0.1)
                    send_keys("{END}+{HOME}{BACKSPACE}" + str(name), with_spaces=True, pause=0.015)
                    applied["name"] = name

            if fmt:
                rb_id = "radioButtonOQ3D" if fmt.strip().upper() == "OQ3D" else "radioButtonIFC"
                rb = by_aid(rb_id)
                if rb:
                    rb.click_input()
                    applied["format"] = fmt.strip().upper()

            if profile:
                cb = by_aid("comboBoxProfile")
                if cb:
                    cb.expand()
                    safe_sleep(0.25)
                    sel_p = self.select_qt_list_item(cb, profile, send_enter=True)
                    if sel_p:
                        applied["profile"] = sel_p["value"]
                    else:
                        cb.collapse()
                    safe_sleep(0.2)

            if destination_dir:
                abs_dest = os.path.abspath(destination_dir)
                os.makedirs(abs_dest, exist_ok=True)
                ed_dest = by_aid("lineEditDestination")
                if ed_dest:
                    r = ed_dest.rectangle()
                    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                    safe_sleep(0.1)
                    send_keys("{END}+{HOME}{BACKSPACE}" + abs_dest, with_spaces=True, pause=0.01)
                    applied["destination_dir"] = abs_dest

            if apply:
                btn = by_aid("buttonGenerate")
                if not btn:
                    raise RuntimeError("Botão 'Gerar' não encontrado em Exportar modelo 3D.")
                btn.click_input()
                safe_sleep(1.0)
                popups = self._confirm_followup_popups(dh, accept_yes=True)
                return {"action": "export_ifc", "applied_mode": "Gerar (executado)", "fields": applied, "confirmations": popups}
            else:
                btn = by_aid("buttonCancel")
                if btn:
                    btn.click_input()
                else:
                    self.close_dialog(dh)
                return {"action": "export_ifc", "applied_mode": "dry-run (fechado com Cancelar; passe --apply para gerar)", "fields": applied}
        except Exception:
            if win32gui.IsWindow(dh) and win32gui.IsWindowVisible(dh):
                self.close_dialog(dh)
            raise

    def _open_ifc_model_context_item(self, model_name, item_substr):
        """Right-click a linked 3D/IFC model under 'Modelos 3D' in Edificação tree and click `item_substr`."""
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self.focus()
        self.ensure_edificacao_visible()
        if not self.tree_hwnd:
            raise RuntimeError("Árvore 'Edificação' (SysTreeView32) não encontrada.")

        # Expand 'Modelos 3D' via Win32 and locate target model node
        tv_w32 = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()

        def find_m3d(node):
            if (node.text() or "").strip().lower() == "modelos 3d":
                return node
            for ch in node.children():
                res = find_m3d(ch)
                if res is not None:
                    return res
            return None

        root = tv_w32.tree_root()
        m3d = None
        while root is not None and m3d is None:
            m3d = find_m3d(root)
            root = root.next_item() if hasattr(root, "next_item") else None
        if m3d is None:
            raise RuntimeError("Nó 'Modelos 3D' não encontrado na árvore Edificação.")
        try:
            m3d.expand()
            safe_sleep(0.2)
        except Exception:
            pass

        children = list(m3d.children())
        if not children:
            raise RuntimeError("Nenhum modelo 3D/IFC vinculado em 'Modelos 3D'. Use `ifc link` primeiro.")

        target_node = None
        if model_name:
            needle = model_name.strip().lower()
            for ch in children:
                if needle in (ch.text() or "").strip().lower():
                    target_node = ch
                    break
            if target_node is None:
                avail = [(ch.text() or "").strip() for ch in children]
                raise ValueError(f"Modelo 3D '{model_name}' não encontrado. Disponíveis: {avail}")
        else:
            target_node = children[0]

        chosen_name = (target_node.text() or "").strip()
        target_node.ensure_visible()
        safe_sleep(0.15)

        # Locate screen rect via UIA TreeItem strictly BELOW 'Modelos 3D' header
        # (because generated 2D cut-plane drawings under floors share the same model name!)
        tv_uia = self.app_uia.window(handle=self.tree_hwnd)
        m3d_top = 0
        for ti in tv_uia.descendants(control_type="TreeItem"):
            if (ti.window_text() or "").strip().lower() == "modelos 3d":
                mr = ti.rectangle()
                if mr.left > 5 and mr.top > 5:
                    m3d_top = mr.top
                    break
        target_rect = None
        for ti in tv_uia.descendants(control_type="TreeItem"):
            if (ti.window_text() or "").strip().lower() == chosen_name.lower():
                r = ti.rectangle()
                if r.left > 5 and r.top > m3d_top:
                    target_rect = r
                    break
        if not target_rect:
            raise RuntimeError(f"Retângulo visível do modelo '{chosen_name}' não encontrado na árvore.")

        before = {h for h, _, _ in self.list_dialogs()}
        mouse.right_click(coords=(target_rect.mid_point().x, target_rect.mid_point().y))
        safe_sleep(0.4)

        clicked = None
        needle_item = item_substr.strip().lower()
        popups = []
        def cb_pop(h, _):
            if win32gui.IsWindowVisible(h):
                _, p = win32process.GetWindowThreadProcessId(h)
                if p == self.pid and win32gui.GetClassName(h) in ("#32768", "Qt672QWindowPopupDropShadowSaveBits"):
                    popups.append(h)
        win32gui.EnumWindows(cb_pop, None)

        for ph in popups:
            for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                txt = (mi.window_text() or "").strip()
                if needle_item in txt.lower():
                    mr = mi.rectangle()
                    if mr.left > 0 and mr.top > 0:
                        mouse.click(coords=(mr.mid_point().x, mr.mid_point().y))
                        clicked = txt
                        break
            if clicked:
                break

        if not clicked:
            send_keys("{ESC}", pause=0.05)
            raise ValueError(f"Opção '{item_substr}' não encontrada no menu de contexto de '{chosen_name}'.")

        for _ in range(20):
            safe_sleep(0.15)
            new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
            if new_dlgs:
                return chosen_name, new_dlgs[0]
        raise RuntimeError(f"Diálogo para '{clicked}' não abriu.")

    def ifc_cut_plane(
        self,
        model_name=None,
        scope=None,
        groups=None,
        exclude_groups=None,
        floors=None,
        cut_overrides=None,
        inspect_only=False,
        apply=False,
        timeout=120.0,
    ):
        """
        Inspect, configure, or execute 'Plano de corte...' (TQtPlanoCorteEmPlantaForm) on a linked IFC/3D model
        to automatically generate 2D reference plans under each selected floor in Edificação.

        - inspect_only=True: reads available models, IFC element groups ('Elementos 3D'), and floor cut table, then cancels.
        - scope: 'all' ('Todos os objetos') or 'groups' ('Apenas os objetos dos grupos definidos').
          Automatically set to 'groups' if `groups` or `exclude_groups` is provided.
        - groups: list of IFC group names to INCLUDE exclusively (case-insensitive exact or substring match).
        - exclude_groups: list of IFC group names to EXCLUDE (all other groups enabled).
        - floors: list of floor names to check in 'Seleção' (others unchecked). Omit to keep current selection.
        - cut_overrides: dict {floor_name_or_'*': {'sup': float, 'inf': float}} for 'Corte sup. (cm)' / 'Corte inf. (cm)'.
        - apply=True: clicks 'OK' to generate the 2D reference plans (default False = dry-run, clicks 'Cancelar').
        """
        chosen_model, (dh, dt, dc) = self._open_ifc_model_context_item(model_name, "Plano de corte")
        qw = self.app_uia.window(handle=dh)

        def by_aid(win, suffix):
            for c in win.descendants():
                if (c.element_info.automation_id or "").endswith(suffix):
                    return c
            return None

        def click_qt_btn(win, label):
            for b in win.descendants(control_type="Button"):
                if (b.window_text() or "").strip().lower() == label.lower():
                    b.click_input()
                    safe_sleep(0.3)
                    return True
            return False

        def select_qt_combo(cb, target_substr):
            cb.expand()
            safe_sleep(0.25)
            sel = self.select_qt_list_item(cb, target_substr, send_enter=True)
            if not sel:
                cb.collapse()
                return None
            safe_sleep(0.2)
            return sel["value"]

        def read_grid_rows():
            tbl = next(c for c in qw.descendants(control_type="Table"))
            dis = tbl.descendants(control_type="DataItem")
            rows = []
            for i in range(0, len(dis) - 7, 8):
                sel = None
                try:
                    sel = bool(dis[i].iface_toggle.CurrentToggleState)
                except Exception:
                    pass
                rows.append({
                    "row_index": i // 8,
                    "selected": sel,
                    "pavimento": (dis[i + 1].window_text() or "").strip(),
                    "altura_cm": (dis[i + 2].window_text() or "").strip(),
                    "corte_sup_cm": (dis[i + 3].window_text() or "").strip(),
                    "corte_inf_cm": (dis[i + 4].window_text() or "").strip(),
                    "nivel_cm": (dis[i + 5].window_text() or "").strip(),
                    "nivel_sup_cm": (dis[i + 6].window_text() or "").strip(),
                    "nivel_inf_cm": (dis[i + 7].window_text() or "").strip(),
                })
            return tbl, dis, rows

        def set_toggle_item(item, desired_bool):
            cur = None
            try:
                cur = item.iface_toggle.CurrentToggleState
            except Exception:
                return None
            want = 1 if desired_bool else 0
            if cur == want:
                return bool(cur)
            try:
                item.iface_toggle.Toggle()
                safe_sleep(0.1)
                if item.iface_toggle.CurrentToggleState == want:
                    return bool(want)
            except Exception:
                pass
            # Fallback: click checkbox left area (TreeItem) or cell center (DataItem)
            r = item.rectangle()
            if r.left > 5 and r.top > 5:
                cx = (r.left + 10) if item.element_info.control_type == "TreeItem" else r.mid_point().x
                mouse.click(coords=(cx, r.mid_point().y))
                safe_sleep(0.12)
            try:
                return bool(item.iface_toggle.CurrentToggleState)
            except Exception:
                return desired_bool

        def match_group(leaf_name, patterns):
            ln = leaf_name.strip().lower()
            for pat in patterns:
                pl = pat.strip().lower()
                if ln == pl or pl in ln:
                    return True
            return False

        try:
            cb_mod = by_aid(qw, "cbModelo")
            cb_pad = by_aid(qw, "cbPadraoAbrangencia")
            pb_pers = by_aid(qw, "pbPersonalizar")

            # Read available models
            cb_mod.expand()
            safe_sleep(0.2)
            avail_models = [(it.window_text() or "").strip() for it in cb_mod.descendants(control_type="ListItem")]
            cb_mod.collapse()
            safe_sleep(0.15)
            if model_name:
                sel_m = select_qt_combo(cb_mod, model_name)
                if sel_m:
                    chosen_model = sel_m

            # Decide scope
            effective_scope = scope
            if groups is not None or exclude_groups is not None:
                effective_scope = "groups"

            # Inspect mode: read groups + grid and cancel cleanly
            if inspect_only:
                _, _, rows = read_grid_rows()
                # Ensure 'Personalizar...' is enabled to inspect IFC element groups
                if not pb_pers.is_enabled():
                    select_qt_combo(cb_pad, "Apenas os objetos dos grupos definidos")
                before_sub = {h for h, _, _ in self.list_dialogs()}
                pb_pers.click_input()
                safe_sleep(0.7)
                sub_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_sub]
                elem_groups = []
                if sub_dlgs:
                    sh = sub_dlgs[0][0]
                    sw = self.app_uia.window(handle=sh)
                    for ti in sw.descendants(control_type="TreeItem"):
                        nm = (ti.window_text() or "").strip()
                        if nm.lower() in ("elementos 3d", "modelo ifc", ""):
                            continue
                        st = None
                        try:
                            st = bool(ti.iface_toggle.CurrentToggleState)
                        except Exception:
                            pass
                        elem_groups.append({"name": nm, "checked": st})
                    click_qt_btn(sw, "Cancelar")
                click_qt_btn(qw, "Cancelar")
                return {
                    "action": "ifc_cut_plane_inspect",
                    "model": chosen_model,
                    "available_models": avail_models,
                    "element_groups": elem_groups,
                    "floors": rows,
                }

            # Apply scope
            chosen_scope = None
            if effective_scope == "all":
                chosen_scope = select_qt_combo(cb_pad, "Todos os objetos")
            elif effective_scope == "groups":
                chosen_scope = select_qt_combo(cb_pad, "Apenas os objetos dos grupos definidos")

            # Configure 'Elementos 3D' groups if requested
            groups_summary = None
            if groups is not None or exclude_groups is not None:
                before_sub = {h for h, _, _ in self.list_dialogs()}
                pb_pers.click_input()
                safe_sleep(0.7)
                sub_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_sub]
                if not sub_dlgs:
                    raise RuntimeError("Sub-diálogo 'Elementos 3D' não abriu após clicar em 'Personalizar...'.")
                sh = sub_dlgs[0][0]
                sw = self.app_uia.window(handle=sh)

                # Step 1: Snapshot all leaf items BEFORE clicking (prevents Qt6 UIA wrapper staleness!)
                snapshot = []
                for ti in sw.descendants(control_type="TreeItem"):
                    nm = (ti.window_text() or "").strip()
                    if nm.lower() in ("elementos 3d", "modelo ifc", ""):
                        continue
                    cur_st = 0
                    try:
                        cur_st = int(ti.iface_toggle.CurrentToggleState)
                    except Exception:
                        pass
                    r = ti.rectangle()
                    if r.left > 5 and r.top > 5:
                        snapshot.append((nm, r, cur_st == 1))

                # Step 2: Click checkbox square (r.left + 8, mid_y) ONLY for items needing flip
                for nm, r, cur_checked in snapshot:
                    if groups is not None:
                        want = match_group(nm, groups)
                        if exclude_groups and want and match_group(nm, exclude_groups):
                            want = False
                    else:
                        want = not match_group(nm, exclude_groups)
                    if cur_checked != want:
                        mouse.click(coords=(r.left + 8, r.mid_point().y))
                        safe_sleep(0.1)

                safe_sleep(0.15)
                # Step 3: Fresh UIA read to verify final checked state of every group
                selected_g, unselected_g = [], []
                for ti in sw.descendants(control_type="TreeItem"):
                    nm = (ti.window_text() or "").strip()
                    if nm.lower() in ("elementos 3d", "modelo ifc", ""):
                        continue
                    st_val = 0
                    try:
                        st_val = int(ti.iface_toggle.CurrentToggleState)
                    except Exception:
                        pass
                    if st_val == 1:
                        selected_g.append(nm)
                    else:
                        unselected_g.append(nm)

                click_qt_btn(sw, "OK")
                safe_sleep(0.3)
                groups_summary = {"selected": selected_g, "unselected": unselected_g}

            # Configure floor selection and cut heights in TQtGrid
            _, dis, rows = read_grid_rows()
            if floors is not None:
                fl_low = [f.strip().lower() for f in floors]
                for r in rows:
                    want = r["pavimento"].lower() in fl_low
                    set_toggle_item(dis[r["row_index"] * 8], want)

            if cut_overrides:
                # Re-fetch dis after toggles
                _, dis, rows = read_grid_rows()
                ov_low = {k.strip().lower(): v for k, v in cut_overrides.items()}
                for r in rows:
                    cfg = ov_low.get(r["pavimento"].lower()) or ov_low.get("*")
                    if not cfg:
                        continue
                    base_idx = r["row_index"] * 8
                    for key, col_off in (("sup", 3), ("inf", 4)):
                        if key in cfg and cfg[key] is not None:
                            cell = dis[base_idx + col_off]
                            cr = cell.rectangle()
                            if cr.left > 5 and cr.top > 5:
                                mouse.double_click(coords=(cr.mid_point().x, cr.mid_point().y))
                                safe_sleep(0.15)
                                send_keys("{END}+{HOME}{BACKSPACE}" + self._fmt_num(cfg[key]) + "{ENTER}", pause=0.02)
                                safe_sleep(0.2)

            _, _, final_rows = read_grid_rows()

            if not apply:
                click_qt_btn(qw, "Cancelar")
                return {
                    "action": "ifc_cut_plane",
                    "model": chosen_model,
                    "scope": chosen_scope,
                    "groups": groups_summary,
                    "floors": final_rows,
                    "applied_mode": "dry-run (fechado com Cancelar; passe --apply para gerar)",
                }

            # Confirm OK and wait for BOTH 'Plano de corte' AND any 'Planificando modelo 3D' progress window to finish!
            click_qt_btn(qw, "OK")
            end = time.time() + timeout
            progress_seen = False
            while time.time() < end:
                check_abort()
                open_dlgs = self.list_dialogs()
                still_main = any(h == dh for h, _, _ in open_dlgs)
                prog_dlgs = [
                    (h, t) for h, t, _ in open_dlgs
                    if any(k in (t or "").lower() for k in ("planificando", "carregando", "processando", "gerando", "aguarde"))
                ]
                if prog_dlgs:
                    progress_seen = True
                if not still_main and not prog_dlgs:
                    # Wait briefly once after main closes in case progress window appears 0.3s later
                    if not progress_seen:
                        safe_sleep(0.7)
                        again = self.list_dialogs()
                        if any(any(k in (t or "").lower() for k in ("planificando", "carregando", "processando", "gerando", "aguarde")) for _, t, _ in again):
                            progress_seen = True
                            continue
                    break
                safe_sleep(0.5)
            safe_sleep(0.5)
            popups = self._confirm_followup_popups(dh, accept_yes=True)
            tree_after = self.read_edificacao_tree()
            return {
                "action": "ifc_cut_plane",
                "model": chosen_model,
                "scope": chosen_scope,
                "groups": groups_summary,
                "floors": final_rows,
                "applied_mode": "OK (plantas de referência 2D geradas)",
                "progress_dialog_waited": progress_seen,
                "confirmations": popups,
                "tree_after": tree_after,
            }
        except Exception:
            if win32gui.IsWindow(dh) and win32gui.IsWindowVisible(dh):
                try:
                    click_qt_btn(qw, "Cancelar")
                except Exception:
                    self.close_dialog(dh)
            raise

    def align_ifc(
        self,
        model_name=None,
        dx=None,
        dy=None,
        dz=None,
        angle=None,
        positioning=None,
        from_ifc=None,
        to_struct=None,
        from_ifc2=None,
        to_struct2=None,
        reset=False,
        inspect_only=False,
        apply=False,
    ):
        """
        Inspect or align a linked external 3D/IFC model to an existing structural model via
        'Edificação -> Propriedades -> Propriedades dos pavimentos... -> Localização...'.

        Supports three alignment workflows:
          1. inspect_only=True: reads positioning mode and current (X, Y, Z, Rotação) of every model.
          2. Direct offset: dx, dy, dz (cm) and/or angle (degrees) — or reset=True to zero all 4.
          3. Reference-point fit:
             - 1-point: from_ifc=(x1,y1[,z1]) & to_struct=(u1,v1[,w1]) [+ optional angle]
             - 2-point: also pass from_ifc2=(x2,y2) & to_struct2=(u2,v2) -> auto-computes angle + (dx, dy)
               and checks distance ratio between IFC and structure (warns on scale mismatch > 2%).
        Default apply=False performs dry-run (cancels 'Propriedades dos pavimentos'); pass apply=True to commit OK.
        """
        import math

        check_abort()
        self.ensure_project_open()

        computed = {}
        scale_warning = None

        if reset:
            dx = 0.0 if dx is None else dx
            dy = 0.0 if dy is None else dy
            dz = 0.0 if dz is None else dz
            angle = 0.0 if angle is None else angle

        # Compute offset/rotation from reference points if provided
        if from_ifc is not None and to_struct is not None:
            x1, y1 = float(from_ifc[0]), float(from_ifc[1])
            z1 = float(from_ifc[2]) if len(from_ifc) >= 3 else None
            u1, v1 = float(to_struct[0]), float(to_struct[1])
            w1 = float(to_struct[2]) if len(to_struct) >= 3 else None

            if from_ifc2 is not None and to_struct2 is not None:
                x2, y2 = float(from_ifc2[0]), float(from_ifc2[1])
                u2, v2 = float(to_struct2[0]), float(to_struct2[1])
                ax, ay = x2 - x1, y2 - y1
                bx, by = u2 - u1, v2 - v1
                la, lb = math.hypot(ax, ay), math.hypot(bx, by)
                if la < 1e-6 or lb < 1e-6:
                    raise ValueError("Os dois pontos de referência não podem coincidir.")
                ang_rad = math.atan2(by, bx) - math.atan2(ay, ax)
                ang_deg = math.degrees(ang_rad)
                # Normalize to (-180, 180]
                while ang_deg <= -180.0:
                    ang_deg += 360.0
                while ang_deg > 180.0:
                    ang_deg -= 360.0
                if angle is None:
                    angle = round(ang_deg, 3)
                ratio = lb / la
                computed["distance_ifc_cm"] = round(la, 2)
                computed["distance_struct_cm"] = round(lb, 2)
                computed["scale_ratio"] = round(ratio, 4)
                if abs(ratio - 1.0) > 0.02:
                    scale_warning = (
                        f"Atenção: razão de escala estrutura/IFC = {ratio:.4f} "
                        f"(distância IFC={la:.2f}cm vs estrutura={lb:.2f}cm). Verifique a escala das plantas!"
                    )

            theta = math.radians(float(angle or 0.0))
            rx1 = x1 * math.cos(theta) - y1 * math.sin(theta)
            ry1 = x1 * math.sin(theta) + y1 * math.cos(theta)
            if dx is None:
                dx = round(u1 - rx1, 2)
            if dy is None:
                dy = round(v1 - ry1, 2)
            if dz is None and z1 is not None and w1 is not None:
                dz = round(w1 - z1, 2)
            if angle is None:
                angle = 0.0
            computed["computed_dx_cm"] = dx
            computed["computed_dy_cm"] = dy
            if dz is not None:
                computed["computed_dz_cm"] = dz
            computed["computed_angle_deg"] = angle

        # Open Propriedades dos pavimentos -> Localização...
        ph, _, _ = self._open_edificacao_menu_item("props", "Propriedades dos pavimentos...")
        pw = self.app_uia.window(handle=ph)
        lh = None

        def click_btn_text(win, text_low, min_top=0):
            for b in win.descendants(control_type="Button"):
                if (b.window_text() or "").strip().lower() == text_low and b.rectangle().top >= min_top:
                    b.click_input()
                    safe_sleep(0.3)
                    return True
            return False

        def read_group_edits(win, grp_name):
            for g in win.descendants(control_type="Group"):
                if (g.window_text() or "").strip().lower() == grp_name.lower():
                    eds = g.descendants(control_type="Edit")
                    return eds, [e.window_text() for e in eds]
            return [], []

        try:
            before = {h for h, _, _ in self.list_dialogs()}
            clicked_loc = False
            for b in pw.descendants(control_type="Button"):
                if "localiza" in (b.window_text() or "").lower():
                    b.click_input()
                    clicked_loc = True
                    break
            if not clicked_loc:
                raise RuntimeError("Botão 'Localização...' não encontrado em 'Propriedades dos pavimentos'.")

            for _ in range(15):
                safe_sleep(0.15)
                new_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
                if new_dlgs:
                    lh = new_dlgs[0][0]
                    break
            if not lh:
                raise RuntimeError("Diálogo 'Localização' não abriu.")

            lw = self.app_uia.window(handle=lh)
            cb_pos = next((c for c in lw.descendants(control_type="ComboBox")), None)
            cur_pos = None
            try:
                if cb_pos and hasattr(cb_pos, "iface_value"):
                    cur_pos = cb_pos.iface_value.CurrentValue
            except Exception:
                pass

            list_items = [li for li in lw.descendants(control_type="ListItem") if (li.window_text() or "").strip()]
            model_names = [(li.window_text() or "").strip() for li in list_items]

            if inspect_only:
                models_info = []
                for li in list_items:
                    nm = (li.window_text() or "").strip()
                    r = li.rectangle()
                    if r.left > 5 and r.top > 5:
                        mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                        safe_sleep(0.2)
                    _, d_vals = read_group_edits(lw, "Deslocamento do modelo")
                    _, t_vals = read_group_edits(lw, "Posição do terreno")
                    models_info.append({
                        "name": nm,
                        "is_native": nm.lower() == "nativo",
                        "deslocamento": {
                            "x_cm": d_vals[0] if len(d_vals) > 0 else None,
                            "y_cm": d_vals[1] if len(d_vals) > 1 else None,
                            "z_cm": d_vals[2] if len(d_vals) > 2 else None,
                            "rotacao_deg": d_vals[3] if len(d_vals) > 3 else None,
                        },
                        "terreno": {
                            "x_cm": t_vals[0] if len(t_vals) > 0 else None,
                            "y_cm": t_vals[1] if len(t_vals) > 1 else None,
                            "z_cm": t_vals[2] if len(t_vals) > 2 else None,
                            "rotacao_deg": t_vals[3] if len(t_vals) > 3 else None,
                        },
                    })
                click_btn_text(lw, "fechar", min_top=400)
                click_btn_text(pw, "cancelar", min_top=400)
                return {
                    "action": "ifc_align_inspect",
                    "positioning": cur_pos,
                    "models": models_info,
                }

            # Optional positioning mode switch ('local' or 'global')
            chosen_pos = cur_pos
            if positioning and cb_pos:
                p_low = positioning.strip().lower()
                want_sub = "global" if "global" in p_low else "local"
                cb_pos.expand()
                safe_sleep(0.25)
                sel_pos = self.select_qt_list_item(cb_pos, want_sub, send_enter=True)
                if sel_pos:
                    chosen_pos = sel_pos["value"]
                else:
                    cb_pos.collapse()
                safe_sleep(0.2)

            # Pick target external model (never 'Nativo' since Nativo offset is read-only)
            ext_items = [li for li in list_items if (li.window_text() or "").strip().lower() != "nativo"]
            if not ext_items:
                raise RuntimeError("Nenhum modelo externo IFC encontrado em 'Localização -> Modelos'. Vincule um IFC primeiro.")
            target_li = None
            if model_name:
                needle = model_name.strip().lower()
                for li in ext_items:
                    if needle in (li.window_text() or "").strip().lower():
                        target_li = li
                        break
                if target_li is None:
                    raise ValueError(f"Modelo externo '{model_name}' não encontrado. Disponíveis: {[x.window_text() for x in ext_items]}")
            else:
                target_li = ext_items[0]

            chosen_model = (target_li.window_text() or "").strip()
            tr = target_li.rectangle()
            if tr.left > 5 and tr.top > 5:
                mouse.click(coords=(tr.mid_point().x, tr.mid_point().y))
                safe_sleep(0.25)

            eds, before_vals = read_group_edits(lw, "Deslocamento do modelo")
            if len(eds) < 4:
                raise RuntimeError(f"Esperados 4 campos em 'Deslocamento do modelo', encontrados {len(eds)}.")

            updates = [(0, "x_cm", dx), (1, "y_cm", dy), (2, "z_cm", dz), (3, "rotacao_deg", angle)]
            if not apply:
                # NOTE: Eberick's 'Localização' commits edits immediately on 'Fechar' even if the parent
                # 'Propriedades dos pavimentos' is canceled! So in dry-run mode we compute planned values
                # WITHOUT mutating any Edit box.
                planned = list(before_vals[:4])
                for idx, _, val in updates:
                    if val is not None:
                        planned[idx] = f"{float(val):.2f}"
                click_btn_text(lw, "fechar", min_top=400)
                safe_sleep(0.25)
                click_btn_text(pw, "cancelar", min_top=400)
                after_vals = planned
                popups = []
                mode_str = "dry-run (sem alterações aplicadas; passe --apply para salvar)"
            else:
                for idx, _, val in updates:
                    if val is None:
                        continue
                    ed = eds[idx]
                    if not ed.is_enabled():
                        raise RuntimeError(f"Campo de deslocamento índice {idx} está desabilitado para '{chosen_model}'.")
                    er = ed.rectangle()
                    mouse.click(coords=(er.mid_point().x, er.mid_point().y))
                    safe_sleep(0.1)
                    send_keys("{END}+{HOME}{BACKSPACE}" + self._fmt_num(val) + "{TAB}", pause=0.015)
                    safe_sleep(0.15)

                _, after_vals = read_group_edits(lw, "Deslocamento do modelo")
                click_btn_text(lw, "fechar", min_top=400)
                safe_sleep(0.3)
                click_btn_text(pw, "ok", min_top=400)
                safe_sleep(0.8)
                popups = self._confirm_followup_popups(ph, accept_yes=True)
                mode_str = "OK (alinhamento aplicado ao modelo IFC)"

            out = {
                "action": "ifc_align",
                "model": chosen_model,
                "positioning": chosen_pos,
                "before": {
                    "x_cm": before_vals[0], "y_cm": before_vals[1],
                    "z_cm": before_vals[2], "rotacao_deg": before_vals[3],
                },
                "after": {
                    "x_cm": after_vals[0], "y_cm": after_vals[1],
                    "z_cm": after_vals[2], "rotacao_deg": after_vals[3],
                },
                "applied_mode": mode_str,
                "confirmations": popups,
            }
            if computed:
                out["reference_fit"] = computed
            if scale_warning:
                out["warning"] = scale_warning
            return out
        except Exception:
            if lh and win32gui.IsWindow(lh) and win32gui.IsWindowVisible(lh):
                try:
                    click_btn_text(self.app_uia.window(handle=lh), "fechar", min_top=400)
                except Exception:
                    self.close_dialog(lh)
            if win32gui.IsWindow(ph) and win32gui.IsWindowVisible(ph):
                try:
                    click_btn_text(pw, "cancelar", min_top=400)
                except Exception:
                    self.close_dialog(ph)
            raise

    # ------------------------------------------------------------------
    # Análise Estrutural (Processar), Erros de Dimensionamento e Relatórios
    # ------------------------------------------------------------------

    DIMENSIONAR_XY = (475, 118)
    RELATORIOS_ANALISE_XY = (1010, 118)
    DIAGNOSTICO_REL_XY = (1110, 118)
    PLANILHA_RESUMO_XY = (1302, 110)
    PLANILHA_CARGAS_FUND_XY = (1390, 110)
    PLANILHA_DIAGNOSTICO_XY = (1490, 110)

    def _bring_to_front_maximized(self):
        """Ensure Eberick main window is maximized and focused (even if Excel/Browser opened over it)."""
        try:
            win32gui.ShowWindow(self.main_hwnd, win32con.SW_MAXIMIZE)
            self.win_uia.set_focus()
        except Exception:
            self.focus()
        safe_sleep(0.25)

    def process_structure(
        self,
        analise_estatica=True,
        etapas_construtivas=False,
        dimensionar=True,
        verificar_redistribuicao=True,
        flechas_portico=True,
        flechas_portico_fissurada=True,
        flechas_lajes=True,
        flechas_lajes_fissurada=True,
        dinamica_portico=False,
        dinamica_lajes=False,
        generate_diagnostico=False,
        apply=False,
        timeout=300.0,
    ):
        """
        Configures and runs 'Estrutura -> Análise -> Processar' ('Análise da estrutura' #32770),
        waits for processing completion (id=1 'OK' / id=924 'Resultados' enabled), reads status
        (id=529) + 'Análise Estática Linear' RichEdit20A results text & 'Avisos' tab!
        Default apply=False performs dry-run (configures checkboxes and cancels).
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self._bring_to_front_maximized()
        mouse.click(coords=self.ESTRUTURA_TAB_XY)
        safe_sleep(0.25)

        before = {h for h, _, _ in self.list_dialogs()}
        mouse.click(coords=self.PROCESSAR_XY)
        safe_sleep(0.6)
        dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not dlgs:
            raise RuntimeError("Diálogo 'Análise da estrutura' (Processar) não abriu.")
        dh, dt, _ = dlgs[0]

        opts_applied = {}
        try:
            opts_applied["analise_estatica"] = self.set_checkbox(dh, 102, bool(analise_estatica))
            opts_applied["etapas_construtivas"] = self.set_checkbox(dh, 103, bool(etapas_construtivas))
            opts_applied["dimensionar"] = self.set_checkbox(dh, 104, bool(dimensionar))
            opts_applied["verificar_redistribuicao"] = self.set_checkbox(dh, 107, bool(verificar_redistribuicao))
            opts_applied["flechas_portico"] = self.set_checkbox(dh, 109, bool(flechas_portico))
            if flechas_portico:
                self.click_button(dh, 111 if flechas_portico_fissurada else 110)
                opts_applied["flechas_portico_rigidez"] = "fissurada" if flechas_portico_fissurada else "configurada"
            opts_applied["flechas_lajes"] = self.set_checkbox(dh, 112, bool(flechas_lajes))
            if flechas_lajes:
                self.click_button(dh, 114 if flechas_lajes_fissurada else 113)
                opts_applied["flechas_lajes_rigidez"] = "fissurada" if flechas_lajes_fissurada else "configurada"
            opts_applied["dinamica_portico"] = self.set_checkbox(dh, 118, bool(dinamica_portico))
            opts_applied["dinamica_lajes"] = self.set_checkbox(dh, 119, bool(dinamica_lajes))

            if not apply:
                self.close_dialog(dh)
                return {
                    "action": "process_structure",
                    "options": opts_applied,
                    "applied_mode": "dry-run (fechado com Cancelar; passe --apply para processar)",
                }

            # Click OK (id=1) to start processing!
            self.click_button(dh, 1)
            safe_sleep(0.5)

            # Wait for 2nd 'Análise da estrutura' progress dialog to appear and finish (OK id=1 enabled)
            prog_hwnd = None
            status_text = ""
            end = time.time() + timeout
            while time.time() < end:
                check_abort()
                cur = self.list_dialogs()
                for h, t, c in cur:
                    if h != dh and "análise da estrutura" in (t or "").lower():
                        prog_hwnd = h
                        break
                if prog_hwnd:
                    ok_h = self._find_visible_ctrl(prog_hwnd, 1)
                    res_h = self._find_visible_ctrl(prog_hwnd, 924)
                    st_h = self._find_visible_ctrl(prog_hwnd, 529)
                    if st_h:
                        status_text = get_win_text(st_h).strip()
                    if (ok_h and win32gui.IsWindowEnabled(ok_h)) or (res_h and win32gui.IsWindowEnabled(res_h)):
                        break
                safe_sleep(0.4)

            if not prog_hwnd:
                raise RuntimeError("Timeout aguardando conclusão do processamento ('Análise da estrutura').")

            results_text = ""
            avisos_items = []
            # Open 'Resultados' (id=924) -> 'Análise Estática Linear'
            res_btn = self._find_visible_ctrl(prog_hwnd, 924)
            if res_btn and win32gui.IsWindowEnabled(res_btn):
                before_r = {h for h, _, _ in self.list_dialogs()}
                self.click_button(prog_hwnd, 924)
                safe_sleep(0.7)
                r_dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_r]
                if r_dlgs:
                    rh = r_dlgs[0][0]
                    try:
                        # Read RichEdit20A on Tab 0 ('Resultados')
                        def cb_re(ch, _):
                            nonlocal results_text
                            if win32gui.IsWindowVisible(ch) and win32gui.GetClassName(ch).lower() in ("richedit20a", "richedit20w", "edit"):
                                txt = get_win_text(ch)
                                if len(txt) > len(results_text):
                                    results_text = txt
                        win32gui.EnumChildWindows(rh, cb_re, None)

                        # Switch to Tab 1 ('Avisos') if present on SysTabControl32 id=634
                        tc_h = self._find_visible_ctrl(rh, 634)
                        if tc_h:
                            try:
                                tw = self.app_w32.window(handle=tc_h).wrapper_object()
                                if tw.tab_count() > 1:
                                    tw.select(1)
                                    safe_sleep(0.3)
                                    def cb_av(ch, _):
                                        if win32gui.IsWindowVisible(ch):
                                            cls = win32gui.GetClassName(ch).lower()
                                            if cls == "systreeview32":
                                                tv = self.app_w32.window(handle=ch).wrapper_object()
                                                def w(n, d=0):
                                                    avisos_items.append(("  " * d) + n.text())
                                                    try:
                                                        n.expand()
                                                    except Exception:
                                                        pass
                                                    for k in n.children():
                                                        w(k, d + 1)
                                                rn = tv.tree_root()
                                                while rn is not None:
                                                    w(rn)
                                                    rn = rn.next_item() if hasattr(rn, "next_item") else None
                                            elif cls in ("richedit20a", "richedit20w", "edit"):
                                                txt = get_win_text(ch).strip()
                                                if txt and txt != results_text.strip():
                                                    avisos_items.extend([l.strip() for l in txt.splitlines() if l.strip()])
                                    win32gui.EnumChildWindows(rh, cb_av, None)
                            except Exception:
                                pass

                        if generate_diagnostico:
                            diag_btn = self._find_visible_ctrl(rh, 1347)
                            if diag_btn and win32gui.IsWindowEnabled(diag_btn):
                                self.click_button(rh, 1347)
                                safe_sleep(2.5)
                                self._bring_to_front_maximized()
                    finally:
                        self.close_dialog(rh)
                        safe_sleep(0.25)

            # Close 'Análise da estrutura' progress summary via OK (id=1)
            if win32gui.IsWindow(prog_hwnd) and win32gui.IsWindowVisible(prog_hwnd):
                self.click_button(prog_hwnd, 1)
                safe_sleep(0.4)

            return {
                "action": "process_structure",
                "options": opts_applied,
                "applied_mode": "OK (processamento concluído)",
                "status_text": status_text,
                "results_text": results_text,
                "avisos": avisos_items,
            }
        except Exception:
            if win32gui.IsWindow(dh) and win32gui.IsWindowVisible(dh):
                self.close_dialog(dh)
            raise

    def get_sizing_errors(self, close_after=True, timeout=60.0):
        """
        Runs 'Estrutura -> Dimensionamento -> Dimensionar elementos' (Todos + OK),
        locates the floating 'Dimensionamento dos elementos' ('OWL_Window:F') window,
        expands its SysTreeView32 (id=1001), and returns every element's ELU/rebar errors
        (Erro Dxx + per-bar Erro Axx details) as structured JSON!
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self._bring_to_front_maximized()
        mouse.click(coords=self.ESTRUTURA_TAB_XY)
        safe_sleep(0.25)

        def find_err_window():
            found = []
            def cb(h, _):
                try:
                    if win32gui.IsWindowVisible(h):
                        _, p = win32process.GetWindowThreadProcessId(h)
                        if p == self.pid and "dimensionamento dos elementos" in get_win_text(h).lower():
                            found.append(h)
                except Exception:
                    pass
            win32gui.EnumWindows(cb, None)
            return found[0] if found else None

        # Close any stale floating 'Dimensionamento dos elementos' first
        old_w = find_err_window()
        if old_w:
            win32gui.PostMessage(old_w, win32con.WM_CLOSE, 0, 0)
            safe_sleep(0.25)

        before = {h for h, _, _ in self.list_dialogs()}
        mouse.click(coords=self.DIMENSIONAR_XY)
        safe_sleep(0.55)
        dlgs = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before]
        if not dlgs:
            raise RuntimeError("Diálogo 'Dimensionar elementos' não abriu.")
        dh = dlgs[0][0]
        self.click_button(dh, 202)  # Todos
        safe_sleep(0.2)
        self.click_button(dh, 1)    # OK

        # Wait for 'Cálculo' progress dialog (if any) to close and floating error window to appear
        err_hwnd = None
        end = time.time() + timeout
        saw_calc = False
        while time.time() < end:
            check_abort()
            err_hwnd = find_err_window()
            if err_hwnd:
                break
            cur = self.list_dialogs()
            if any("cálculo" in (t or "").lower() or "calculo" in (t or "").lower() for _, t, _ in cur):
                saw_calc = True
                safe_sleep(0.3)
                continue
            # If modal dialog closed and no progress / no error window after 2s -> 0 sizing errors!
            if not any(h == dh for h, _, _ in cur):
                safe_sleep(1.5 if not saw_calc else 0.8)
                err_hwnd = find_err_window()
                break
            safe_sleep(0.25)

        if not err_hwnd:
            return {"action": "get_sizing_errors", "total_elements_with_errors": 0, "errors": []}

        # Expand and read SysTreeView32 (id=1001) inside 'Dimensionamento dos elementos'
        tvs = []
        win32gui.EnumChildWindows(
            err_hwnd,
            lambda ch, _: tvs.append(ch) if win32gui.GetClassName(ch) == "SysTreeView32" else None,
            None,
        )
        errors_list = []
        seen_sigs = set()
        if tvs:
            tv = self.app_w32.window(handle=tvs[0]).wrapper_object()

            def expand_all(node, depth=0):
                txt = (node.text() or "").strip()
                try:
                    node.expand()
                    safe_sleep(0.04)
                except Exception:
                    pass
                kids = [expand_all(ch, depth + 1) for ch in node.children()]
                return {"text": txt, "children": kids}

            def collect_errors(node_dict, ancestors):
                txt = node_dict["text"]
                kids = node_dict["children"]
                # Match main error lines ("Erro Dxx - ..." or "Aviso ...")
                if txt.lower().startswith("erro ") or (not kids and len(ancestors) >= 2):
                    # Determine pavimento / categoria / elemento from ancestors
                    # Possible chains:
                    #   [Pavimento, Categoria, Elemento] (e.g. ["Laje 1", "Viga(s)", "V7"])
                    #   [Categoria, Elemento]            (e.g. ["Viga(s)", "V7"])
                    #   [Pavimento, Elemento]            (e.g. ["Baldrame", "SS1"])
                    if len(ancestors) >= 3:
                        pav, cat, elem = ancestors[0], ancestors[1], ancestors[-1]
                    elif len(ancestors) == 2:
                        a0 = ancestors[0]
                        if a0.endswith("(s)") or a0.lower() in ("vigas", "pilares", "lajes", "escadas", "sapatas", "blocos", "continuidades"):
                            pav, cat, elem = "", a0, ancestors[1]
                        else:
                            pav, cat, elem = a0, "", ancestors[1]
                    elif len(ancestors) == 1:
                        pav, cat, elem = "", "", ancestors[0]
                    else:
                        pav, cat, elem = "", "", ""
                    detalhes = [k["text"] for k in kids]
                    sig = (pav, cat, elem, txt, tuple(detalhes))
                    if sig not in seen_sigs:
                        seen_sigs.add(sig)
                        errors_list.append({
                            "pavimento": pav or cat or "-",
                            "categoria": cat or None,
                            "elemento": elem,
                            "erro": txt,
                            "detalhes": detalhes,
                        })
                    return
                for ch in kids:
                    collect_errors(ch, ancestors + [txt])

            rn = tv.tree_root()
            while rn is not None:
                tree_obj = expand_all(rn, 0)
                collect_errors(tree_obj, [])
                rn = rn.next_item() if hasattr(rn, "next_item") else None

        if close_after:
            win32gui.PostMessage(err_hwnd, win32con.WM_CLOSE, 0, 0)
            safe_sleep(0.25)

        return {
            "action": "get_sizing_errors",
            "total_elements_with_errors": len(errors_list),
            "errors": errors_list,
        }

    def close_floating_owl_windows(self):
        """Fecha janelas flutuantes OWL_Window:F (ex: 'Deslocamentos - ...', 'Dimensionamento dos elementos')
        que podem sobrepor as grades esquerda/superior das janelas MDI."""
        closed = []

        def cb(h, _):
            try:
                if win32gui.IsWindowVisible(h):
                    _, p = win32process.GetWindowThreadProcessId(h)
                    if p == self.pid and win32gui.GetClassName(h) == "OWL_Window:F":
                        ttl = get_win_text(h).strip()
                        win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
                        closed.append(ttl)
            except Exception:
                pass

        win32gui.EnumWindows(cb, None)
        if closed:
            safe_sleep(0.3)
        return closed

    def generate_eberick_report(self, report_kind="diagnostico", analysis_item=None, wait_s=3.5):
        """
        Triggers native Eberick HTML/XLSX report generation from the 'Estrutura' ribbon:
          - report_kind='diagnostico'       -> Relatórios -> Diagnóstico da estrutura (Diagnostico_estrutura.html)
          - report_kind='analise'           -> Relatórios da análise -> <analysis_item> (ex: 'Mensagens da análise', 'Verificação de estabilidade (Gama-Z)', 'Análise P-Delta', 'Cargas nas fundações')
          - report_kind='planilha_cargas'   -> Planilhas -> Cargas nas fundações (Projeto_CargasFundacao.xlsx)
          - report_kind='planilha_diag'     -> Planilhas -> Diagnóstico da estrutura (.xlsx)
        """
        check_abort()
        self.ensure_project_open()
        self.cancel_all()
        self._bring_to_front_maximized()
        mouse.click(coords=self.ESTRUTURA_TAB_XY)
        safe_sleep(0.25)

        rk = report_kind.strip().lower()
        if rk == "diagnostico":
            mouse.click(coords=self.DIAGNOSTICO_REL_XY)
        elif rk == "analise":
            target = (analysis_item or "Mensagens da análise").strip().lower()
            mouse.click(coords=self.RELATORIOS_ANALISE_XY)
            safe_sleep(0.4)
            clicked = None
            for ph in self._find_qt_popups():
                for mi in self.app_uia.window(handle=ph).descendants(control_type="MenuItem"):
                    txt = (mi.window_text() or "").strip()
                    if target in txt.lower():
                        mr = mi.rectangle()
                        if mr.left > 0 and mr.top > 0:
                            mouse.click(coords=(mr.mid_point().x, mr.mid_point().y))
                            clicked = txt
                            break
                if clicked:
                    break
            if not clicked:
                send_keys("{ESC}", pause=0.05)
                raise ValueError(f"Relatório '{analysis_item}' não encontrado em Relatórios da análise.")
        elif rk == "planilha_cargas":
            mouse.click(coords=self.PLANILHA_CARGAS_FUND_XY)
        elif rk == "planilha_diag":
            mouse.click(coords=self.PLANILHA_DIAGNOSTICO_XY)
        else:
            raise ValueError(f"report_kind inválido: '{report_kind}'.")

        # Wait for any transient 'Cálculo' progress dialog to finish
        end = time.time() + max(wait_s, 15.0)
        safe_sleep(0.8)
        while time.time() < end:
            cur = self.list_dialogs()
            if not any("cálculo" in (t or "").lower() or "calculo" in (t or "").lower() for _, t, _ in cur):
                break
            safe_sleep(0.4)
        safe_sleep(1.0)
        self._bring_to_front_maximized()
        return {"action": "generate_eberick_report", "report_kind": report_kind, "analysis_item": analysis_item}

    def select_desenho_tab(self, pavimento_name):
        """Activate an already-open 'Desenho-<pavimento>' tab and focus its CAD canvas."""
        check_abort()
        target = pavimento_name.strip().lower()
        for title, tab in self.list_croqui_tabs():
            tl = title.lower()
            if tl.startswith("desenho") and target in tl:
                r = tab.rectangle()
                if r.left > 5 and r.top > 5:
                    mouse.click(coords=(r.mid_point().x, r.mid_point().y))
                else:
                    tab.select()
                safe_sleep(0.25)
                # Click inside CAD canvas so MDI child owns focus (enables Arquivo -> Importar DWG/DXF)
                wr = self.win_uia.rectangle()
                mouse.click(coords=(wr.left + 400, wr.top + 450))
                safe_sleep(0.2)
                self._refresh_status_bar()
                return title
        return None

    def open_pavimento_desenho(self, pavimento_name):
        """Open a floor's 'Desenho' CAD window (under Pavimentos -> <pav> -> Croqui -> Forma -> Desenho)."""
        check_abort()
        self.ensure_project_open()
        self.focus()
        existing = self.select_desenho_tab(pavimento_name)
        if existing:
            return existing
        if not self.tree_hwnd:
            raise RuntimeError("Árvore 'Edificação' (SysTreeView32) não encontrada.")

        wrapper = self.app_w32.window(handle=self.tree_hwnd).wrapper_object()

        def find_pav_node(node):
            txt = (node.text() or "").strip()
            if txt.lower() == pavimento_name.strip().lower():
                return node
            if txt.lower() == "pavimentos":
                try:
                    node.expand()
                    safe_sleep(0.15)
                except Exception:
                    pass
            for ch in node.children():
                res = find_pav_node(ch)
                if res is not None:
                    return res
            return None

        root = wrapper.tree_root() if hasattr(wrapper, "tree_root") else None
        pav_node = None
        while root is not None and pav_node is None:
            pav_node = find_pav_node(root)
            root = root.next_item() if hasattr(root, "next_item") else None

        if pav_node is None:
            raise ValueError(f"Pavimento '{pavimento_name}' não encontrado na árvore Edificação.")

        try:
            pav_node.expand()
            safe_sleep(0.2)
        except Exception:
            pass

        des_node = None
        for ch in pav_node.children():
            if (ch.text() or "").strip().lower() == "desenho":
                des_node = ch
                break
        if des_node is None:
            raise RuntimeError(f"Nó 'Desenho' não encontrado sob o pavimento '{pavimento_name}'.")

        des_node.ensure_visible()
        safe_sleep(0.15)
        des_node.click_input(double=True)
        safe_sleep(0.7)
        tab_title = self.select_desenho_tab(pavimento_name)
        if not tab_title:
            self._refresh_status_bar()
            tab_title = f"Desenho-{pavimento_name}"
        return tab_title

    def set_desenho_origin(self, floor_name, x, y):
        """Run 'origem' ('Posicionar origem') in Desenho-<floor_name> at (x, y) to align the drawing with (0, 0)."""
        check_abort()
        tab = self.open_pavimento_desenho(floor_name)
        self.cancel_all()
        pb = self.get_prompt()
        self.send_command("origem", wait_after=0.4)
        p_cmd = self.get_prompt()
        self.send_coord(x, y, wait_after=0.45)
        pa = self.get_prompt()
        self.cancel_all()
        return {
            "floor": floor_name,
            "active_tab": tab,
            "origin_point": [float(x), float(y)],
            "prompt_before": pb,
            "prompt_command": p_cmd,
            "prompt_after": pa,
        }

    def import_dxf_to_desenho(
        self,
        floor_name,
        dxf_path,
        scale_mode="auto",
        orig_scale="1:1",
        orig_unit="Centímetros",
        layer_mode="keep",
        target_layer="Arquitetura",
        import_hatches=False,
        origin_xy=None,
        apply=True,
    ):
        """
        Import a DWG/DXF architectural floor plan into 'Desenho-<floor_name>' (under Croqui -> Forma -> Desenho),
        which Eberick displays directly beneath the structural Croqui as a reference background.

        scale_mode:
          - 'auto'  -> id=205 'Converter automaticamente' + id=207 orig_scale + id=209 orig_unit
                       (DEFAULT: '1:1' + 'Centímetros' -> exact 1:1 cm match with CRQ/IFC even in 1:50 drawings!)
          - 'none'  -> id=203 'Não converter' (note: Eberick applies current drawing scale, e.g. 50x in 1:50!)
          - 'after' -> id=204 'Converter logo após a leitura'
        layer_mode:
          - 'keep'   -> id=221 'Manter do desenho original'
          - 'single' -> id=222 'Inserir todos no nível' + id=223 target_layer
        """
        check_abort()
        self.ensure_project_open()
        abs_dxf = os.path.abspath(dxf_path)
        if not os.path.exists(abs_dxf):
            raise FileNotFoundError(f"Arquivo DXF/DWG não encontrado: {abs_dxf}")

        tab = self.open_pavimento_desenho(floor_name)
        dh, dt, _ = self._open_arquivo_submenu_item("Importar", "Importar DWG/DXF")

        # 1. Select file in 'Importar arquivo' (#32770 COM File Dialog)
        before_ins = {h for h, _, _ in self.list_dialogs()}
        self._fill_file_dialog(dh, abs_dxf, confirm=True)

        # Wait for 'DXF' (#32770) insertion options dialog
        ih = None
        it = None
        for _ in range(25):
            safe_sleep(0.2)
            cands = [(h, t, c) for h, t, c in self.list_dialogs() if h not in before_ins and h != dh]
            if cands:
                ih, it, _ = cands[0]
                break
        if not ih:
            raise RuntimeError("Diálogo 'DXF' (opções de inserção) não abriu após selecionar o arquivo.")

        # 2. Configure 'DXF' dialog controls
        sm = (scale_mode or "none").strip().lower()
        lm = (layer_mode or "keep").strip().lower()
        applied = {}
        try:
            scale_id = {"none": 203, "after": 204, "auto": 205}.get(sm, 203)
            self.click_button(ih, scale_id)
            safe_sleep(0.2)
            applied["scale_mode"] = sm
            if sm == "auto":
                if orig_scale:
                    applied["orig_scale"] = self.select_combo_item(ih, 207, orig_scale)
                if orig_unit:
                    applied["orig_unit"] = self.select_combo_item(ih, 209, orig_unit)

            layer_id = 221 if lm == "keep" else 222
            self.click_button(ih, layer_id)
            safe_sleep(0.2)
            applied["layer_mode"] = lm
            if lm == "single" and target_layer:
                applied["target_layer"] = self.select_combo_item(ih, 223, target_layer)

            applied["import_hatches"] = self.set_checkbox(ih, 232, bool(import_hatches))

            if not apply:
                self.close_dialog(ih)
                return {
                    "action": "import_dxf_to_desenho",
                    "floor": floor_name,
                    "active_tab": tab,
                    "file": abs_dxf,
                    "applied_mode": "dry-run (fechado com Cancelar)",
                    "settings": applied,
                }

            # Confirm OK (id=1)
            self.click_button(ih, 1)
            safe_sleep(0.8)
            popups = self._confirm_followup_popups(ih, accept_yes=True)

            # Wait briefly for import completion (prompt returns to 'Comando' or similar)
            for _ in range(15):
                if not (win32gui.IsWindow(ih) and win32gui.IsWindowVisible(ih)):
                    break
                safe_sleep(0.25)

            origin_res = None
            if origin_xy is not None:
                origin_res = self.set_desenho_origin(floor_name, origin_xy[0], origin_xy[1])

            return {
                "action": "import_dxf_to_desenho",
                "floor": floor_name,
                "active_tab": tab,
                "file": abs_dxf,
                "applied_mode": "OK (importado)",
                "settings": applied,
                "confirmations": popups,
                "origin": origin_res,
                "prompt_after": self.get_prompt(),
            }
        except Exception:
            if win32gui.IsWindow(ih) and win32gui.IsWindowVisible(ih):
                self.close_dialog(ih)
            raise
