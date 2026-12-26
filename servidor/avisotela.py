"""Mensagem grande na tela de um computador com Windows (7 ao 11): um cartão nosso, por cima de tudo, sem roubar o teclado.
Só usa a API do Windows (ctypes), porque o Python portátil do Windows 7 não tem tkinter."""
import ctypes
import queue
import sys
import threading
import time

_fila = queue.Queue(maxsize=20)
_fio = None
_trava = threading.Lock()


def mostrar(texto, de="", segundos=20):
    """Põe a mensagem na tela. Só devolve True depois que o cartão apareceu de verdade."""
    global _fio
    texto = " ".join(str(texto).split())[:300]
    if sys.platform != "win32" or not texto:
        return False, "Mensagem vazia" if not texto else "Só funciona no Windows."
    pedido = {"texto": texto, "de": str(de)[:40], "segundos": segundos, "pronto": threading.Event(), "erro": ""}
    try:
        _fila.put_nowait(pedido)
    except queue.Full:
        return False, "Já tem mensagens demais esperando nesse computador."
    with _trava:
        if _fio is None or not _fio.is_alive():
            _fio = threading.Thread(target=_rodar, daemon=True)
            _fio.start()
    if not pedido["pronto"].wait(8):
        return True, "vai aparecer depois da mensagem que já está na tela"
    return (False, pedido["erro"]) if pedido["erro"] else (True, "ok")


def _rodar():
    while True:
        p = _fila.get()
        try:
            _cartao(p)
        except Exception as e:  # noqa: BLE001 - a próxima mensagem ainda pode funcionar
            p["erro"] = p["erro"] or str(e)[:150] or "erro"
        p["pronto"].set()


def _cartao(p):
    from ctypes import wintypes as W
    u, g, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32"), ctypes.WinDLL("kernel32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class CLASSE(ctypes.Structure):
        _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("inst", W.HINSTANCE),
                    ("icone", W.HICON), ("seta", W.HANDLE), ("fundo", W.HBRUSH), ("menu", W.LPCWSTR), ("nome", W.LPCWSTR)]

    class PINTURA(ctypes.Structure):
        _fields_ = [("hdc", W.HDC), ("apagar", W.BOOL), ("rc", W.RECT), ("r", W.BOOL), ("i", W.BOOL), ("res", ctypes.c_byte * 32)]
    u.DefWindowProcW.restype, u.DefWindowProcW.argtypes = LRESULT, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    u.CreateWindowExW.restype = W.HWND
    u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
    u.GetDC.restype, u.GetDC.argtypes = W.HDC, [W.HWND]
    u.ReleaseDC.argtypes = [W.HWND, W.HDC]
    u.BeginPaint.restype, u.BeginPaint.argtypes = W.HDC, [W.HWND, ctypes.POINTER(PINTURA)]
    u.EndPaint.argtypes = [W.HWND, ctypes.POINTER(PINTURA)]
    u.DrawTextW.argtypes = [W.HDC, W.LPCWSTR, ctypes.c_int, ctypes.POINTER(W.RECT), W.UINT]
    u.FillRect.argtypes = [W.HDC, ctypes.POINTER(W.RECT), W.HBRUSH]
    u.SetWindowRgn.argtypes = [W.HWND, W.HRGN, W.BOOL]
    u.SetLayeredWindowAttributes.argtypes = [W.HWND, W.DWORD, ctypes.c_ubyte, W.DWORD]
    u.SetWindowPos.argtypes = [W.HWND, W.HWND] + [ctypes.c_int] * 4 + [W.UINT]
    u.PeekMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
    for f in (u.DestroyWindow, u.IsWindow, u.UpdateWindow, u.IsWindowVisible):
        f.argtypes = [W.HWND]
    u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
    u.LoadCursorW.restype, u.LoadCursorW.argtypes = W.HANDLE, [W.HINSTANCE, W.LPVOID]
    k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = W.HMODULE, [W.LPCWSTR]
    g.CreateFontW.restype = W.HFONT
    g.CreateFontW.argtypes = [ctypes.c_int] * 5 + [W.DWORD] * 8 + [W.LPCWSTR]
    g.CreateSolidBrush.restype = W.HBRUSH
    g.CreateRoundRectRgn.restype = W.HRGN
    g.SelectObject.restype, g.SelectObject.argtypes = W.HGDIOBJ, [W.HDC, W.HGDIOBJ]
    g.DeleteObject.argtypes = [W.HGDIOBJ]
    g.SetTextColor.argtypes, g.SetBkMode.argtypes = [W.HDC, W.DWORD], [W.HDC, ctypes.c_int]
    g.GetDeviceCaps.argtypes = [W.HDC, ctypes.c_int]

    tw, th = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    un = max(0.8, min(2.5, th / 900))  # tudo cresce junto com a tela
    larg, folga = int(min(tw * 0.8, 760 * un)), int(34 * un)
    fonte = lambda t, peso: g.CreateFontW(-int(t * un), 0, 0, 0, peso, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")  # noqa: E731
    tam = 38 if len(p["texto"]) < 60 else (30 if len(p["texto"]) < 140 else 24)
    f_msg, f_peq = fonte(tam, 600), fonte(16, 400)
    dc = u.GetDC(None)
    velha = g.SelectObject(dc, f_msg)
    r = W.RECT(0, 0, larg - folga * 2, 0)
    u.DrawTextW(dc, p["texto"], -1, ctypes.byref(r), 0x0410)  # medir, quebrando linha
    g.SelectObject(dc, velha)
    u.ReleaseDC(None, dc)
    alt_msg = min(r.bottom, int(th * 0.6))
    alt = folga * 2 + int(34 * un) + alt_msg + int(40 * un)
    cores = {"fundo": g.CreateSolidBrush(0x4A2316), "barra": g.CreateSolidBrush(0x97DC3D)}
    titulo = f"Mensagem de {p['de']}" if p["de"] else "Casa Conectada"
    fechar = [False]

    def proc(h, m, wp, lp):
        if m == 0x000F:
            ps = PINTURA()
            d = u.BeginPaint(h, ctypes.byref(ps))
            u.FillRect(d, ctypes.byref(W.RECT(0, 0, larg, alt)), cores["fundo"])
            u.FillRect(d, ctypes.byref(W.RECT(0, 0, int(8 * un), alt)), cores["barra"])
            g.SetBkMode(d, 1)
            antes = g.SelectObject(d, f_peq)
            g.SetTextColor(d, 0x97DC3D)
            u.DrawTextW(d, titulo, -1, ctypes.byref(W.RECT(folga, folga, larg - folga, alt)), 0x0820)
            g.SetTextColor(d, 0xD3AB9A)
            u.DrawTextW(d, "Clique para fechar", -1, ctypes.byref(W.RECT(folga, alt - folga - int(20 * un), larg - folga, alt)), 0x0820)
            g.SelectObject(d, f_msg)
            g.SetTextColor(d, 0xFFFFFF)
            y = folga + int(34 * un)
            u.DrawTextW(d, p["texto"], -1, ctypes.byref(W.RECT(folga, y, larg - folga, y + alt_msg)), 0x0810)
            g.SelectObject(d, antes)
            u.EndPaint(h, ctypes.byref(ps))
            return 0
        if m in (0x0202, 0x0010):  # clicou / fechar
            fechar[0] = True
            return 0
        if m == 0x0021:
            return 3  # clicar não tira o foco do que a pessoa está fazendo
        return u.DefWindowProcW(h, m, wp, lp)
    guarda = WNDPROC(proc)
    inst = k.GetModuleHandleW(None)
    nome = f"CasaMensagem{time.time_ns()}"
    u.RegisterClassW(ctypes.byref(CLASSE(proc=guarda, inst=inst, nome=nome, seta=u.LoadCursorW(None, 32649))))
    # por cima de tudo, sem botão na barra de tarefas, sem pegar o foco
    h = u.CreateWindowExW(0x08080088, nome, "Mensagem da Casa Conectada", 0x80000000, (tw - larg) // 2, int(th * 0.12), larg, alt, None, None, inst, None)
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        raio = int(26 * un)
        u.SetWindowRgn(h, g.CreateRoundRectRgn(0, 0, larg + 1, alt + 1, raio, raio), True)
        u.SetLayeredWindowAttributes(h, 0, 0, 2)
        u.ShowWindow(h, 4)
        u.UpdateWindow(h)
        u.MessageBeep(0x40)
        if not u.IsWindowVisible(h):
            raise OSError("o Windows não deixou mostrar a mensagem")
        p["pronto"].set()
        msg, inicio, fim, por_cima = W.MSG(), time.monotonic(), None, 0
        while True:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            agora = time.monotonic()
            if fim is None and (fechar[0] or agora - inicio > p["segundos"]):
                fim = agora
            opaco = min(1.0, (agora - inicio) / 0.25) if fim is None else max(0.0, 1 - (agora - fim) / 0.25)
            u.SetLayeredWindowAttributes(h, 0, int(250 * opaco), 2)
            if fim is not None and opaco <= 0:
                break
            if agora - por_cima > 1:  # vídeo em tela cheia e outros "sempre por cima": volta pra frente
                por_cima = agora
                u.SetWindowPos(h, W.HWND(-1), 0, 0, 0, 0, 0x13)
            time.sleep(0.02 if opaco < 1 else 0.06)
    finally:
        u.DestroyWindow(h)
        u.UnregisterClassW(nome, W.HINSTANCE(inst))
        for o in (f_msg, f_peq, cores["fundo"], cores["barra"]):
            g.DeleteObject(o)
