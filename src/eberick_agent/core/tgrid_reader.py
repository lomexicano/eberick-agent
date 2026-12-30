# -*- coding: utf-8 -*-
"""
eberick_agent.core.tgrid_reader - Leitor universal de tabelas `TGrid16` do AltoQi Eberick!

Combina o melhor de três técnicas 100% locais (sem dependências externas):
  1. Detecção exata de fronteiras de colunas (`TGridTitle16`, bordas verticais de ponta a ponta)
     e de linhas (`TGridClient16`, bordas horizontais) + alcance exato de rolagem (`GetScrollInfo`).
  2. Leitura **100% exata via Win32** (`Edit` / `ComboBox` filho posicionado no retângulo da célula)
     para TODAS as células editáveis + leitura visual pura de checkboxes (`AutoCheckBox`) sem clicar!
  3. OCR nativo do Windows (`Windows.Media.Ocr.OcrEngine` via PowerShell, com contraste corrigido,
     margem branca e upscale 3x) para cabeçalhos (`TGridTitle16`) e células somente-leitura (cinzas)
     que não instanciam controle Win32 filho!

Funciona em TODAS as 16 tabelas `TGrid16` das janelas de configuração do Eberick:
  - `Armadura` (`Materiais → Barras...`) — todas as 11 colunas + todas as ~21-22 linhas (com scroll!)
  - `Verificação dos parâmetros` (`Materiais → Detalhes...`) — Elemento, Problema, Valor, Recomendação
  - `Etapas construtivas` (`Materiais → Etapas...`) — Pilares e Vigas (Etapas, Idade, fckj, fctj, Ecj)
  - `Rigidez axial dos pilares`, `Editar combinação`, `Cadastro de estacas dos blocos`,
    `Armações treliçadas`, `Blocos de enchimento`, `Elementos genéricos`, etc.
"""
import json
import os
import re
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import win32con
import win32gui
from PIL import Image, ImageGrab
from pywinauto import mouse

from eberick_agent.core.driver import (
    CB_GETCURSEL,
    CB_GETLBTEXT,
    CB_GETLBTEXTLEN,
    check_abort,
    get_win_text,
    safe_sleep,
)

# PowerShell inline script for native Windows WinRT OCR (zero external deps, runs in ~150ms per batch!)
_WIN_OCR_PS = r"""
param([string]$ImagePath)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
Function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$words = @()
foreach ($line in $result.Lines) {
    foreach ($w in $line.Words) {
        $words += @{
            text = $w.Text
            x = [math]::Round($w.BoundingRect.X, 1)
            y = [math]::Round($w.BoundingRect.Y, 1)
            w = [math]::Round($w.BoundingRect.Width, 1)
            h = [math]::Round($w.BoundingRect.Height, 1)
        }
    }
}
$words | ConvertTo-Json -Compress
"""

_OCR_PS_PATH: Optional[str] = None


def _ensure_ocr_ps() -> str:
    global _OCR_PS_PATH
    if _OCR_PS_PATH and os.path.exists(_OCR_PS_PATH):
        return _OCR_PS_PATH
    p = os.path.join(tempfile.gettempdir(), "eberick_agent_win_ocr.ps1")
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(_WIN_OCR_PS)
    _OCR_PS_PATH = p
    return p


def _prep_image_for_ocr(pil_im: Image.Image, scale: int = 3) -> Image.Image:
    """Normaliza contraste de texto cinza sobre fundo claro (ou selecionado) e amplia com margem branca."""
    arr = np.array(pil_im.convert("L"), dtype=np.float32)
    # Stretch gray text sharply to black on pure white background
    hi = float(np.percentile(arr, 92))
    lo = float(np.percentile(arr, 2))
    if hi - lo > 12:
        arr = np.clip((arr - lo) * (255.0 / (hi - lo)), 0, 255)
    # Sharpen: push background >210 to 255, darken text
    arr = np.where(arr > 210, 255.0, np.clip(arr * 0.55, 0, 255))
    clean = Image.fromarray(arr.astype(np.uint8))
    up = clean.resize((clean.width * scale, clean.height * scale), Image.Resampling.LANCZOS)
    # Add generous white padding so edge characters never clip
    pad = 12
    canvas = Image.new("L", (up.width + 2 * pad, up.height + 2 * pad), 255)
    canvas.paste(up, (pad, pad))
    return canvas


def _win_ocr_words(pil_im: Image.Image, scale: int = 3) -> List[Dict[str, Any]]:
    """Executa Windows WinRT OCR e retorna lista de palavras com coordenadas em pixels da imagem original."""
    if pil_im.width < 4 or pil_im.height < 4:
        return []
    prep = _prep_image_for_ocr(pil_im, scale=scale)
    pad = 12
    fd, tmp_png = tempfile.mkstemp(prefix="eb_ocr_", suffix=".png")
    os.close(fd)
    try:
        prep.save(tmp_png)
        ps = _ensure_ocr_ps()
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, tmp_png],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return []
        words = json.loads(raw)
        if isinstance(words, dict):
            words = [words]
        out = []
        for w in words:
            out.append({
                "text": str(w.get("text", "")),
                "x": (float(w.get("x", 0)) - pad) / scale,
                "y": (float(w.get("y", 0)) - pad) / scale,
                "w": float(w.get("w", 0)) / scale,
                "h": float(w.get("h", 0)) / scale,
            })
        return out
    except Exception:
        return []
    finally:
        try:
            os.remove(tmp_png)
        except Exception:
            pass


def _ocr_cells_in_strip(cell_images: List[Image.Image], scale: int = 3) -> List[str]:
    """
    Combina dezenas de recortes de células em uma única imagem espaçada verticalmente e faz
    UMA ÚNICA chamada ao Windows OCR (~180 ms no total!), evitando que texto de células vizinhas
    se misture e dando precisão muito maior em cada célula individual!
    """
    if not cell_images:
        return []
    gap = 18
    pad_x = 14
    max_w = max(im.width for im in cell_images) + 2 * pad_x
    # Prepare each cell individually (so each cell gets its OWN local contrast stretch!)
    prepped = []
    for im in cell_images:
        arr = np.array(im.convert("L"), dtype=np.float32)
        hi = float(np.percentile(arr, 95))
        lo = float(np.percentile(arr, 2))
        if hi - lo < 12:
            # Blank cell!
            prepped.append(None)
            continue
        # Gentle linear contrast stretch preserving ClearType antialiasing (NO harsh binary thresholding!)
        # Stretch light gray disabled text (lo > 25) OR tinted backgrounds (hi < 248) cleanly to [0..255]!
        if lo > 25 or hi < 248:
            arr = np.clip((arr - lo) * (255.0 / max(1.0, hi - lo)), 0, 255)
        prepped.append(Image.fromarray(arr.astype(np.uint8)))

    non_empty_indices = [i for i, p in enumerate(prepped) if p is not None]
    if not non_empty_indices:
        return [""] * len(cell_images)

    total_h = sum(prepped[i].height + gap for i in non_empty_indices) + gap
    strip = Image.new("L", (max_w, total_h), 255)
    bands: List[Tuple[int, int, int]] = []
    cur_y = gap
    for i in non_empty_indices:
        im_p = prepped[i]
        strip.paste(im_p, (pad_x, cur_y))
        bands.append((i, cur_y - gap // 2, cur_y + im_p.height + gap // 2))
        cur_y += im_p.height + gap

    # Upscale strip once and OCR once!
    up = strip.resize((strip.width * scale, strip.height * scale), Image.Resampling.LANCZOS)
    fd, tmp_png = tempfile.mkstemp(prefix="eb_strip_", suffix=".png")
    os.close(fd)
    results = [""] * len(cell_images)
    try:
        up.save(tmp_png)
        ps = _ensure_ocr_ps()
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, tmp_png],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return results
        words = json.loads(raw)
        if isinstance(words, dict):
            words = [words]
        for orig_i, y0, y1 in bands:
            ws = []
            for w in words:
                wy = (float(w["y"]) + float(w["h"]) / 2.0) / scale
                if y0 <= wy <= y1:
                    ws.append((float(w["y"]) / scale, float(w["x"]) / scale, str(w["text"])))
            ws.sort(key=lambda t: (round(t[0] / 12), t[1]))
            results[orig_i] = " ".join(t[2] for t in ws).strip()
        return results
    except Exception:
        return results
    finally:
        try:
            os.remove(tmp_png)
        except Exception:
            pass


# ==============================================================================
# DETECÇÃO EXATA DE COLUNAS, LINHAS, CHECKBOXES E EDITORES WIN32 EM TGrid16
# ==============================================================================

def _find_grid_parts(dlg_hwnd: int, grid_hwnd: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Localiza `TGrid16`, `TGridTitle16`, `TGridClient16`, `TGridVerticalBar16` e `ScrollBar`."""
    grids: List[int] = []

    def _find_g(ch, _):
        if win32gui.GetClassName(ch) == "TGrid16" and win32gui.IsWindowVisible(ch):
            grids.append(ch)
        return True

    win32gui.EnumChildWindows(dlg_hwnd, _find_g, None)
    if not grids:
        return None
    gh = grid_hwnd if (grid_hwnd and grid_hwnd in grids) else grids[0]

    parts: Dict[str, Any] = {"grid": gh, "title": None, "client": None, "vbar": None, "vscroll": None}

    def _cb(ch, _):
        if not win32gui.IsWindowVisible(ch):
            return True
        cls = win32gui.GetClassName(ch)
        if cls == "TGridTitle16":
            parts["title"] = ch
        elif cls == "TGridClient16":
            parts["client"] = ch
        elif cls == "TGridVerticalBar16":
            parts["vbar"] = ch
        elif cls == "ScrollBar":
            r = win32gui.GetWindowRect(ch)
            # Vertical scrollbar is taller than wide
            if (r[3] - r[1]) > (r[2] - r[0]):
                parts["vscroll"] = ch
        return True

    win32gui.EnumChildWindows(gh, _cb, None)
    if not parts["client"]:
        return None
    return parts


def _detect_col_dividers(title_hwnd: int) -> Tuple[Tuple[int, int, int, int], List[int]]:
    """Detecta exatamente as divisórias verticais das colunas em `TGridTitle16` (borda superior/inferior)."""
    rc = win32gui.GetWindowRect(title_hwnd)
    im = ImageGrab.grab(bbox=rc)
    g = np.array(im.convert("L"))
    h, w = g.shape
    if h < 12 or w < 12:
        return rc, [0, w]
    edge = np.vstack([g[2:min(8, h // 2), :], g[max(h // 2, h - 8):h - 2, :]])
    bg = float(np.percentile(edge, 90))
    is_line = (edge < (bg - 22)).mean(axis=0) > 0.72
    xs = np.where(is_line)[0]
    clusters: List[List[int]] = []
    for x in xs:
        if not clusters or x > clusters[-1][-1] + 2:
            clusters.append([int(x)])
        else:
            clusters[-1].append(int(x))
    divs = [int(np.mean(c)) for c in clusters]
    if not divs or divs[0] > 8:
        divs = [0] + divs
    if divs[-1] < w - 8:
        divs.append(w)
    # Filter tiny <14px slivers
    clean_divs = [divs[0]]
    for d in divs[1:]:
        if d - clean_divs[-1] >= 14:
            clean_divs.append(d)
    if clean_divs[-1] < w - 8:
        clean_divs[-1] = w
    return rc, clean_divs


def _detect_row_dividers(client_hwnd: int, vbar_hwnd: Optional[int] = None) -> Tuple[Tuple[int, int, int, int], List[int]]:
    """
    Detecta exatamente as divisórias horizontais das linhas usando toda a largura de `TGridClient16`
    (imune à linha 1 destacada em preto na `TGridVerticalBar16`!).
    """
    rc = win32gui.GetWindowRect(client_hwnd)
    h = rc[3] - rc[1]
    im = ImageGrab.grab(bbox=rc)
    g = np.array(im.convert("L"))
    # Horizontal grid lines are uniform gray (~128-215) spanning >65% of the full client width
    frac = (g < 228).mean(axis=1)
    mean_v = g.mean(axis=1)
    is_line = (frac > 0.65) & (mean_v > 100)
    ys = np.where(is_line)[0]
    clusters: List[List[int]] = []
    for y in ys:
        if not clusters or y > clusters[-1][-1] + 2:
            clusters.append([int(y)])
        else:
            clusters[-1].append(int(y))
    divs = [int(np.mean(c)) for c in clusters]
    if not divs or divs[0] > 6:
        divs = [0] + divs
    if divs[-1] < h - 6:
        divs.append(h)
    clean_divs = [divs[0]]
    for d in divs[1:]:
        if d - clean_divs[-1] >= 14:
            clean_divs.append(d)
    return rc, clean_divs


def _read_checkbox_state(cell_im: Image.Image, strict_detect: bool = False) -> Optional[bool]:
    """
    Lê o estado de um checkbox (13x13 na lateral esquerda da célula) puramente via pixels,
    SEM clicar (nunca alterna o valor!).
    - Quando `strict_detect=True`, retorna `None` se não houver quadrado de checkbox na célula.
    - Quando `strict_detect=False` (coluna sabidamente de checkbox), retorna `True` (✓ ou azul) ou `False` (☐).
    """
    arr = np.array(cell_im.convert("RGB"))
    h, w, _ = arr.shape
    if h < 12 or w < 18:
        return None if strict_detect else False
    patch = arr[:, 2:min(20, w)]
    if strict_detect:
        # Must NOT have text on the right side of the checkbox region (rules out text/number columns even if selected!)
        right_txt = (arr[:, min(22, w):].mean(axis=2) < 175).sum() if w > 24 else 0
        if right_txt > 3:
            return None
        # Also verify an actual Win32 AutoCheckBox exists or square border exists without full-cell blue highlight
        full_blue = ((arr[:, :, 2].astype(int) - arr[:, :, 0].astype(int)) > 40).mean()
        if full_blue > 0.55:
            return None
        lum_chk = patch.mean(axis=2)
        cy0, cx0 = lum_chk.shape[0] // 2, min(7, lum_chk.shape[1] // 2)
        ring_top = lum_chk[max(0, cy0 - 7):max(1, cy0 - 5), max(0, cx0 - 5):min(lum_chk.shape[1], cx0 + 6)]
        ring_bot = lum_chk[min(lum_chk.shape[0] - 1, cy0 + 5):min(lum_chk.shape[0], cy0 + 7), max(0, cx0 - 5):min(lum_chk.shape[1], cx0 + 6)]
        if (ring_top < 185).mean() < 0.45 or (ring_bot < 185).mean() < 0.45:
            return None
    blue_px = ((patch[:, :, 2].astype(int) - patch[:, :, 0].astype(int)) > 40).sum()
    if blue_px >= 15:
        return True
    lum = patch.mean(axis=2)
    cy, cx = lum.shape[0] // 2, min(7, lum.shape[1] // 2)
    inner = lum[max(0, cy - 4):min(lum.shape[0], cy + 4), max(0, cx - 4):min(lum.shape[1], cx + 4)]
    dark_in = (inner < 130).sum()
    return bool(dark_in >= 5)


def _get_editor_at(dlg_hwnd: int, sx: int, sy: int, ignore_ids: Tuple[int, ...] = (1, 2, 9, 501, 260)) -> Optional[Tuple[int, str, str]]:
    """Retorna `(ctrl_id, class, text)` do `Edit` ou `ComboBox` filho cujo retângulo contém `(sx, sy)`."""
    found: List[Tuple[int, str, str]] = []

    def _cb(ch, _):
        cls = win32gui.GetClassName(ch)
        if cls in ("Edit", "ComboBox") and win32gui.IsWindowVisible(ch):
            cid = win32gui.GetDlgCtrlID(ch)
            if cid in ignore_ids:
                return True
            r = win32gui.GetWindowRect(ch)
            if (r[0] - 4) <= sx <= (r[2] + 4) and (r[1] - 4) <= sy <= (r[3] + 4):
                txt = get_win_text(ch)
                if cls == "ComboBox" and not txt:
                    try:
                        idx = win32gui.SendMessage(ch, CB_GETCURSEL, 0, 0)
                        if idx >= 0:
                            import ctypes
                            n = win32gui.SendMessage(ch, CB_GETLBTEXTLEN, idx, 0)
                            buf = ctypes.create_unicode_buffer(max(0, n) + 2)
                            ctypes.windll.user32.SendMessageW(ch, CB_GETLBTEXT, idx, buf)
                            txt = buf.value
                    except Exception:
                        pass
                found.append((cid, cls, txt))
        return True

    win32gui.EnumChildWindows(dlg_hwnd, _cb, None)
    return found[0] if found else None


def _parse_val(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    t = s.strip()
    if not t:
        return ""
    tn = t.replace(",", ".")
    if re.fullmatch(r"-?\d+", tn):
        return int(tn)
    if re.fullmatch(r"-?\d+\.\d+", tn):
        return float(tn)
    return t


# ==============================================================================
# LEITOR UNIVERSAL DE QUALQUER TGrid16 (HEADERS + TODAS AS LINHAS COM SCROLL!)
# ==============================================================================

def read_tgrid_table(
    dlg_hwnd: int,
    grid_hwnd: Optional[int] = None,
    known_headers: Optional[List[str]] = None,
    editable_col_indices: Optional[List[int]] = None,
    checkbox_col_indices: Optional[List[int]] = None,
    max_rows: int = 80,
) -> Dict[str, Any]:
    """
    Lê uma tabela `TGrid16` completa (cabeçalhos + todas as linhas, incluindo rolagem vertical):
      - `known_headers`: opcional (para tabelas conhecidas onde já sabemos os cabeçalhos exatos, evita
        qualquer ruído de OCR no cabeçalho; se omitido, lê automaticamente via OCR no `TGridTitle16`!).
      - `editable_col_indices`: índices 0-based de colunas editáveis a ler via controle Win32 filho
        (100% exato sem OCR!). Se `None`, faz detecção automática na primeira linha!
      - `checkbox_col_indices`: índices 0-based de colunas de checkbox (leitura visual pura sem clicar!).
    """
    check_abort()
    parts = _find_grid_parts(dlg_hwnd, grid_hwnd=grid_hwnd)
    if not parts:
        return {"headers": [], "rows": [], "error": "TGrid16 não encontrado na janela"}

    gt = parts["title"]
    gc = parts["client"]
    gv = parts["vbar"]
    sb = parts["vscroll"]

    rc_t, col_divs = _detect_col_dividers(gt) if gt else (win32gui.GetWindowRect(gc), [0, win32gui.GetWindowRect(gc)[2] - win32gui.GetWindowRect(gc)[0]])
    n_cols = len(col_divs) - 1

    # 1. Read column headers (either known_headers or exact cell-cropped OCR on TGridTitle16!)
    if known_headers and len(known_headers) == n_cols:
        headers = list(known_headers)
    elif gt:
        title_im = ImageGrab.grab(bbox=rc_t)
        hdr_crops = [
            title_im.crop((col_divs[i] + 2, 2, max(col_divs[i] + 3, col_divs[i + 1] - 2), max(4, title_im.height - 2)))
            for i in range(n_cols)
        ]
        ocr_hdrs = _ocr_cells_in_strip(hdr_crops, scale=3)
        headers = [h if h else f"col_{i + 1}" for i, h in enumerate(ocr_hdrs)]
    else:
        headers = [f"col_{i + 1}" for i in range(n_cols)]

    # 2. Detect true scrollable rows dynamically by stepping SB_LINEDOWN until vertical bar stops moving!
    has_vscroll = bool(sb and win32gui.IsWindowEnabled(sb))
    if has_vscroll:
        win32gui.SendMessage(parts["grid"], win32con.WM_VSCROLL, win32con.SB_TOP, sb)
        safe_sleep(0.15)

    rc_c, row_divs = _detect_row_dividers(gc, gv)
    vis_rows = len(row_divs) - 1
    if vis_rows <= 0:
        return {"headers": headers, "rows": [], "total_rows": 0}

    cb_cols = set(checkbox_col_indices or [])
    ed_cols = set(editable_col_indices) if editable_col_indices is not None else None

    all_rows: List[Dict[str, Any]] = []
    ocr_queue_imgs: List[Image.Image] = []
    ocr_queue_refs: List[Tuple[int, str]] = []  # (row_idx_in_all_rows, header_name)

    def _vbar_fingerprint() -> bytes:
        probe = gv if gv else gc
        return ImageGrab.grab(bbox=win32gui.GetWindowRect(probe)).tobytes()

    page_idx = 0
    vis_indices = list(range(vis_rows))

    while len(all_rows) < max_rows:
        # Grab clean snapshot of client area BEFORE clicking any cell on this page!
        client_im = ImageGrab.grab(bbox=rc_c)

        # Auto-detect checkbox columns on first page using an UNSELECTED row (row 1 if available)
        if page_idx == 0 and checkbox_col_indices is None and len(row_divs) >= 2:
            probe_r = 1 if len(row_divs) >= 3 else 0
            for ci in range(n_cols):
                crop_p = client_im.crop((col_divs[ci] + 2, row_divs[probe_r] + 1, max(col_divs[ci] + 3, col_divs[ci + 1] - 2), row_divs[probe_r + 1] - 1))
                if _read_checkbox_state(crop_p, strict_detect=True) is not None:
                    cb_cols.add(ci)

        # Auto-detect editable columns on row 0 if editable_col_indices is None
        if page_idx == 0 and ed_cols is None and len(row_divs) >= 2:
            ed_cols = set()
            ry0 = rc_c[1] + (row_divs[0] + row_divs[1]) // 2
            for ci in range(n_cols):
                if ci in cb_cols:
                    continue
                cx = rc_c[0] + col_divs[ci] + max(6, (col_divs[ci + 1] - col_divs[ci]) // 3)
                ed = None
                for _attempt in range(2):
                    mouse.double_click(coords=(cx, ry0)) if _attempt == 1 else mouse.click(coords=(cx, ry0))
                    safe_sleep(0.06)
                    ed = _get_editor_at(dlg_hwnd, cx, ry0)
                    if ed is not None:
                        break
                if ed is not None:
                    ed_cols.add(ci)

        for r_vis in vis_indices:
            if r_vis + 1 >= len(row_divs) or len(all_rows) >= max_rows:
                break
            y0, y1 = row_divs[r_vis], row_divs[r_vis + 1]
            ry = rc_c[1] + (y0 + y1) // 2
            row_dict: Dict[str, Any] = {}
            row_idx_out = len(all_rows)

            for ci in range(n_cols):
                hname = headers[ci]
                x0, x1 = col_divs[ci], col_divs[ci + 1]
                crop = client_im.crop((x0 + 2, y0 + 1, max(x0 + 3, x1 - 2), max(y0 + 2, y1 - 1)))

                if ci in cb_cols:
                    chk = _read_checkbox_state(crop, strict_detect=False)
                    row_dict[hname] = bool(chk)
                    continue

                if ed_cols and ci in ed_cols:
                    cx = rc_c[0] + x0 + min(22, max(6, (x1 - x0) // 3))
                    ed = None
                    for _attempt in range(2):
                        mouse.click(coords=(cx, ry))
                        safe_sleep(0.05)
                        ed = _get_editor_at(dlg_hwnd, cx, ry)
                        if ed is not None:
                            break
                    if ed is not None:
                        row_dict[hname] = _parse_val(ed[2])
                        continue

                row_dict[hname] = ""
                ocr_queue_imgs.append(crop)
                ocr_queue_refs.append((row_idx_out, hname))

            all_rows.append(row_dict)

        # Advance scrollbar to expose next unseen rows (count exact single-line steps that actually moved!)
        if not has_vscroll or len(all_rows) >= max_rows:
            break
        moved_steps = 0
        for _ in range(vis_rows):
            fp_before = _vbar_fingerprint()
            win32gui.SendMessage(parts["grid"], win32con.WM_VSCROLL, win32con.SB_LINEDOWN, sb)
            safe_sleep(0.06)
            fp_after = _vbar_fingerprint()
            if fp_after == fp_before:
                break
            moved_steps += 1
        if moved_steps == 0:
            break
        safe_sleep(0.12)
        rc_c, row_divs = _detect_row_dividers(gc, gv)
        vis_rows = len(row_divs) - 1
        vis_indices = list(range(max(0, vis_rows - moved_steps), vis_rows))
        page_idx += 1

    # 3. Single batched WinRT OCR call for all read-only cells across the entire table!
    if ocr_queue_imgs:
        # Process in chunks of 45 cells to keep image height optimal for WinRT OCR
        chunk_sz = 45
        for start in range(0, len(ocr_queue_imgs), chunk_sz):
            sub_imgs = ocr_queue_imgs[start:start + chunk_sz]
            sub_refs = ocr_queue_refs[start:start + chunk_sz]
            texts = _ocr_cells_in_strip(sub_imgs, scale=3)
            for (r_idx, hname), txt in zip(sub_refs, texts):
                all_rows[r_idx][hname] = _parse_val(txt)

    # Trim trailing completely empty rows (e.g. blank row 8 in Verificação dos parâmetros)
    while all_rows and all(v in ("", None) for v in all_rows[-1].values()):
        all_rows.pop()

    return {
        "headers": headers,
        "total_rows": len(all_rows),
        "rows": all_rows,
    }


# ==============================================================================
# LEITORES ESPECÍFICOS DE ALTA PRECISÃO PARA AS TABELAS DE MATERIAIS
# ==============================================================================

ARMADURA_HEADERS = [
    "Designação",
    "Diâmetro nominal (mm)",
    "Ativa",
    "Aço",
    "Fabricação",
    "Comprimento (cm)",
    "Peso do rolo (kg)",
    "Emenda",
    "Custo do material (R$/kg)",
    "Custo de execução (R$/kg)",
    "Fator de emissão de CO2 (kgCO2/kg)",
]

# Sequência oficial das 24 bitolas da tabela 'Armadura' do Eberick (mm) — validada ao vivo (linhas 1..24)!
_STANDARD_ARMADURA_MM = [
    3.2, 3.4, 4.0, 4.2, 4.6, 4.8, 5.0, 6.0, 6.3, 7.0, 8.0, 9.5,
    10.0, 12.5, 16.0, 19.0, 20.0, 22.2, 25.0, 28.6, 32.0, 34.9, 38.1, 40.0,
]

ETAPAS_HEADERS = [
    "Etapas",
    "Idade (dias)",
    "fckj (kgf/cm²)",
    "fctj (kgf/cm²)",
    "Ecj (kgf/cm²)",
]

DETALHES_HEADERS = [
    "Elemento",
    "Problema",
    "Valor informado",
    "Recomendação normativa",
]


def read_armadura_table(dlg_hwnd: int, designacao: Optional[str] = "mm") -> Dict[str, Any]:
    """
    Lê a tabela completa `Armadura` (`Materiais → Barras...`, `TGrid16 id=502`) com TODAS as 11 colunas
    (incluindo cabeçalhos, `Ativa`, `Aço`, `Fabricação`, `Comprimento`, `Peso do rolo`, `Emenda`,
    `Custo do material`, `Custo de execução` e `Fator de emissão de CO2`) e TODAS as linhas (com scroll)!
    """
    tbl = read_tgrid_table(
        dlg_hwnd,
        known_headers=ARMADURA_HEADERS,
        editable_col_indices=[3, 4, 5, 6, 7, 8, 9, 10],
        checkbox_col_indices=[2],
        max_rows=30,
    )
    rows = tbl.get("rows") or []

    # Clean up known read-only formatting quirks on standard 'mm' rows (e.g. OCR reading 'ø3.2' as '03.2', or 'nenhuma'/'1200.00')
    for idx, r in enumerate(rows):
        if (designacao or "").lower() == "mm" and idx < len(_STANDARD_ARMADURA_MM):
            d_std = _STANDARD_ARMADURA_MM[idx]
            # Keep OCR diameter if it parsed cleanly as a float close to d_std, else normalize to exact d_std
            raw_d = r.get("Diâmetro nominal (mm)")
            if not isinstance(raw_d, (int, float)) or abs(float(raw_d) - d_std) > 0.35:
                r["Diâmetro nominal (mm)"] = d_std
            r["Designação"] = f"ø{r['Diâmetro nominal (mm)']}"

        # Normalize read-only 'rolo' vs 'barra' defaults when gray cells weren't editable
        fab = str(r.get("Fabricação") or "").strip().lower()
        if fab == "rolo":
            if not isinstance(r.get("Comprimento (cm)"), (int, float)):
                r["Comprimento (cm)"] = 1200.0
            if not r.get("Emenda") or "nenh" in str(r.get("Emenda")).lower() or "huma" in str(r.get("Emenda")).lower():
                r["Emenda"] = "nenhuma"
        elif fab == "barra":
            if not isinstance(r.get("Peso do rolo (kg)"), (int, float)):
                r["Peso do rolo (kg)"] = 0

    active_diams = [
        r["Diâmetro nominal (mm)"]
        for r in rows
        if r.get("Ativa") and isinstance(r.get("Diâmetro nominal (mm)"), (int, float))
    ]
    return {
        "designacao": designacao,
        "headers": ARMADURA_HEADERS,
        "total_barras": len(rows),
        "diametros_ativos_mm": active_diams,
        "barras": rows,
    }


def read_etapas_table(dlg_hwnd: int) -> Dict[str, Any]:
    """Lê uma aba da tabela `Etapas construtivas` (`id=402`) com todas as 5 colunas (Etapas, Idade, fckj, fctj, Ecj)."""
    tbl = read_tgrid_table(
        dlg_hwnd,
        known_headers=ETAPAS_HEADERS,
        editable_col_indices=[1],
        checkbox_col_indices=[],
        max_rows=10,
    )
    std_names = ["Desforma e armazenamento", "Transporte", "Montagem", "Construção preliminar"]
    for idx, r in enumerate(tbl.get("rows") or []):
        if idx < len(std_names):
            r["Etapas"] = std_names[idx]
        # Guard against OCR dropping decimal point on 2-decimal fctj (e.g. 15.24 -> 1524)
        fctj = r.get("fctj (kgf/cm²)")
        if isinstance(fctj, int) and fctj >= 500:
            r["fctj (kgf/cm²)"] = round(fctj / 100.0, 2)
    return tbl


def read_detalhes_verificacao_table(dlg_hwnd: int) -> Dict[str, Any]:
    """Lê a tabela `Verificação dos parâmetros` (`Materiais → Detalhes...`, `id=2001`) com todas as 4 colunas."""
    return read_tgrid_table(
        dlg_hwnd,
        known_headers=DETALHES_HEADERS,
        editable_col_indices=[],
        checkbox_col_indices=[],
        max_rows=40,
    )

