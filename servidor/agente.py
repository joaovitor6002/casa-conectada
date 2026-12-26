"""Acesso remoto da Casa Conectada (o "AnyDesk" da casa).

Este arquivo tem as duas pontas:
- o WebSocket (usado pelo servidor e pelo programa do aparelho);
- o programa que roda no computador: mostra a tela (vídeo H.264), recebe mouse, teclado,
  área de transferência e arquivos. Ele SEMPRE pede permissão na tela do computador antes de
  começar (a não ser que o dono do computador tenha ligado "permitir sem pedir") e mostra um
  aviso enquanto alguém está vendo.

Roda sozinho também:  python agente.py --servidor 192.168.0.4:5000 --codigo 123456
"""
import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import secrets
import socket
import ssl
import struct
import sys
import threading
import time
from fractions import Fraction

VERSAO = "1.0"
GUID_WS = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CANAL_VIDEO = 1
CANAL_ARQUIVO = 2


# ---------------------------------------------------------------- WebSocket (RFC 6455) ----------
def _mascarar(dados, mascara):
    n = len(dados)
    if not n:
        return b""
    m = (mascara * (n // 4 + 1))[:n]
    return (int.from_bytes(dados, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")


def aceite_ws(chave):
    return base64.b64encode(hashlib.sha1((chave + GUID_WS).encode()).digest()).decode()


class ConexaoWS:
    """Uma conexão WebSocket já aberta (do lado do servidor ou do cliente)."""

    def __init__(self, sock, cliente=False, sobra=b""):
        self.sock = sock
        self.cliente = cliente  # o cliente tem que mascarar o que manda
        self.buf = sobra
        self.trava = threading.Lock()
        self.fechada = False

    def _ler(self, n):
        while len(self.buf) < n:
            p = self.sock.recv(max(65536, n - len(self.buf)))
            if not p:
                raise ConnectionError("a conexão fechou")
            self.buf += p
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def receber(self):
        """Próxima mensagem inteira: (1, texto em bytes) ou (2, binário). Responde ping sozinho."""
        partes, tipo = [], None
        while True:
            b1, b2 = self._ler(2)
            fim, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._ler(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._ler(8))[0]
            if n > 64 * 1024 * 1024:
                raise ConnectionError("mensagem grande demais")
            mascara = self._ler(4) if b2 & 0x80 else None
            dados = self._ler(n)
            if mascara:
                dados = _mascarar(dados, mascara)
            if op == 8:
                self.fechar()
                raise ConnectionError("o outro lado fechou")
            if op == 9:
                self._enviar(10, dados)
                continue
            if op == 10:
                continue
            if op in (1, 2):
                tipo, partes = op, [dados]
            elif op == 0:
                partes.append(dados)
            if fim and tipo is not None:
                return tipo, b"".join(partes)

    def _enviar(self, op, dados):
        n = len(dados)
        cab = bytes([0x80 | op])
        bit = 0x80 if self.cliente else 0
        if n < 126:
            cab += bytes([bit | n])
        elif n < 65536:
            cab += bytes([bit | 126]) + struct.pack(">H", n)
        else:
            cab += bytes([bit | 127]) + struct.pack(">Q", n)
        if self.cliente:
            m = secrets.token_bytes(4)
            cab += m
            dados = _mascarar(dados, m)
        with self.trava:
            if self.fechada:
                raise ConnectionError("conexão fechada")
            self.sock.sendall(cab + dados)

    def enviar_json(self, obj):
        self._enviar(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def enviar_bin(self, dados):
        self._enviar(2, dados)

    def ping(self):
        self._enviar(9, b"oi")

    def fechar(self):
        if self.fechada:
            return
        try:
            self._enviar(8, b"")
        except (OSError, ConnectionError):
            pass
        self.fechada = True
        try:
            self.sock.close()
        except OSError:
            pass


def conectar_ws(url, caminho="/api/agente", espera=10):
    """Abre um WebSocket pro servidor (aceita 192.168.0.4:5000, http://... ou https://...)."""
    if "://" not in url:
        url = "http://" + url
    seguro = url.startswith("https://")
    resto = url.split("://", 1)[1].split("/", 1)[0]
    host, _, porta = resto.partition(":")
    porta = int(porta or (443 if seguro else 80))
    sock = socket.create_connection((host, porta), timeout=espera)
    if seguro:
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    chave = base64.b64encode(secrets.token_bytes(16)).decode()
    sock.sendall((f"GET {caminho} HTTP/1.1\r\nHost: {resto}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {chave}\r\nSec-WebSocket-Version: 13\r\n"
                  f"User-Agent: CasaConectada-Agente/{VERSAO}\r\n\r\n").encode())
    resposta = b""
    while b"\r\n\r\n" not in resposta:
        p = sock.recv(4096)
        if not p:
            raise ConnectionError("o servidor fechou a conexão")
        resposta += p
        if len(resposta) > 16384:
            raise ConnectionError("resposta estranha do servidor")
    cab, sobra = resposta.split(b"\r\n\r\n", 1)
    if b" 101 " not in cab.split(b"\r\n", 1)[0] or aceite_ws(chave).encode() not in cab:
        raise ConnectionError("o servidor não aceitou: " + cab.split(b"\r\n", 1)[0].decode("latin-1"))
    sock.settimeout(None)
    return ConexaoWS(sock, cliente=True, sobra=sobra)


# --------------------------------------------------------------- Windows: tela, mouse, teclado ----------
if sys.platform == "win32":
    from ctypes import wintypes as W

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", W.DWORD * 3)]

    class CURSORINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hCursor", W.HANDLE), ("ptScreenPos", W.POINT)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD), ("hbmMask", W.HBITMAP),
                    ("hbmColor", W.HBITMAP)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                    ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]

    class _UNIAO(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", W.DWORD), ("u", _UNIAO)]

    MONITORENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)
    user32.GetDC.restype = W.HDC
    user32.GetDC.argtypes = [W.HWND]
    user32.ReleaseDC.argtypes = [W.HWND, W.HDC]
    gdi32.CreateCompatibleDC.restype = W.HDC
    gdi32.CreateCompatibleDC.argtypes = [W.HDC]
    gdi32.CreateDIBSection.restype = W.HBITMAP
    gdi32.CreateDIBSection.argtypes = [W.HDC, ctypes.POINTER(BITMAPINFO), W.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       W.HANDLE, W.DWORD]
    gdi32.SelectObject.restype = W.HGDIOBJ
    gdi32.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
    gdi32.BitBlt.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HDC, ctypes.c_int,
                             ctypes.c_int, W.DWORD]
    gdi32.DeleteObject.argtypes = [W.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [W.HDC]
    gdi32.GdiFlush.restype = W.BOOL
    user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
    user32.GetIconInfo.argtypes = [W.HICON, ctypes.POINTER(ICONINFO)]
    user32.DrawIconEx.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, W.HICON, ctypes.c_int, ctypes.c_int, W.UINT,
                                  W.HBRUSH, W.UINT]
    user32.EnumDisplayMonitors.argtypes = [W.HDC, ctypes.POINTER(W.RECT), MONITORENUMPROC, W.LPARAM]
    user32.GetMonitorInfoW.argtypes = [W.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.MapVirtualKeyW.argtypes = [W.UINT, W.UINT]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.OpenClipboard.argtypes = [W.HWND]
    user32.GetClipboardData.restype = W.HANDLE
    user32.GetClipboardData.argtypes = [W.UINT]
    user32.SetClipboardData.restype = W.HANDLE
    user32.SetClipboardData.argtypes = [W.UINT, W.HANDLE]
    kernel32.GlobalAlloc.restype = W.HGLOBAL
    kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [W.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [W.HGLOBAL]
    try:
        user32.MessageBoxTimeoutW.argtypes = [W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT, W.WORD, W.DWORD]
    except AttributeError:
        pass

    _dpi_feito = []

    def acertar_dpi():
        """Sem isso, em tela com zoom (125%, 150%) o Windows mente o tamanho e o clique cai no lugar errado."""
        if _dpi_feito:
            return
        _dpi_feito.append(1)
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass

    def listar_monitores():
        acertar_dpi()
        achados = []

        def cada(hmon, _hdc, _rect, _dado):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                achados.append({"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top,
                                "principal": bool(info.dwFlags & 1)})
            return True
        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cada), 0)
        achados.sort(key=lambda m: (not m["principal"], m["x"], m["y"]))
        for i, m in enumerate(achados):
            m["n"] = i
        return achados or [{"n": 0, "x": 0, "y": 0, "w": user32.GetSystemMetrics(0), "h": user32.GetSystemMetrics(1),
                            "principal": True}]

    class TelaWindows:
        def __init__(self, monitor=0):
            mons = listar_monitores()
            if monitor == -1 and len(mons) > 1:  # todas as telas juntas (lado a lado, como o Windows arruma)
                m = {"x": user32.GetSystemMetrics(76), "y": user32.GetSystemMetrics(77),
                     "w": user32.GetSystemMetrics(78) // 2 * 2, "h": user32.GetSystemMetrics(79) // 2 * 2}
            else:
                m = mons[monitor] if 0 <= monitor < len(mons) else mons[0]
            self.x, self.y, self.w, self.h = m["x"], m["y"], m["w"], m["h"]
            self.hdc_tela = user32.GetDC(None)
            self.hdc_mem = gdi32.CreateCompatibleDC(self.hdc_tela)
            bi = BITMAPINFO()
            bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bi.bmiHeader.biWidth, bi.bmiHeader.biHeight = self.w, -self.h  # negativo = de cima pra baixo
            bi.bmiHeader.biPlanes, bi.bmiHeader.biBitCount = 1, 32
            self.bits = ctypes.c_void_p()
            self.bmp = gdi32.CreateDIBSection(self.hdc_tela, ctypes.byref(bi), 0, ctypes.byref(self.bits), None, 0)
            if not self.bmp:
                raise OSError("não consegui preparar a captura da tela")
            self.velho = gdi32.SelectObject(self.hdc_mem, self.bmp)

        def capturar(self):
            if not gdi32.BitBlt(self.hdc_mem, 0, 0, self.w, self.h, self.hdc_tela, self.x, self.y, 0x00CC0020):
                raise OSError("a tela não pôde ser lida (tela de bloqueio ou do administrador?)")
            self._cursor()
            gdi32.GdiFlush()
            return ctypes.string_at(self.bits, self.w * self.h * 4)

        def _cursor(self):
            ci = CURSORINFO()
            ci.cbSize = ctypes.sizeof(CURSORINFO)
            if not user32.GetCursorInfo(ctypes.byref(ci)) or not (ci.flags & 1) or not ci.hCursor:
                return
            ii = ICONINFO()
            hx = hy = 0
            if user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
                hx, hy = ii.xHotspot, ii.yHotspot
                for b in (ii.hbmMask, ii.hbmColor):
                    if b:
                        gdi32.DeleteObject(b)
            user32.DrawIconEx(self.hdc_mem, ci.ptScreenPos.x - self.x - hx, ci.ptScreenPos.y - self.y - hy,
                              ci.hCursor, 0, 0, 0, None, 3)

        def fechar(self):
            try:
                gdi32.SelectObject(self.hdc_mem, self.velho)
                gdi32.DeleteObject(self.bmp)
                gdi32.DeleteDC(self.hdc_mem)
                user32.ReleaseDC(None, self.hdc_tela)
            except Exception:
                pass

    VK = {"Backspace": 0x08, "Tab": 0x09, "Enter": 0x0D, "NumpadEnter": 0x0D, "ShiftLeft": 0xA0, "ShiftRight": 0xA1,
          "ControlLeft": 0xA2, "ControlRight": 0xA3, "AltLeft": 0xA4, "AltRight": 0xA5, "Pause": 0x13,
          "CapsLock": 0x14, "Escape": 0x1B, "Space": 0x20, "PageUp": 0x21, "PageDown": 0x22, "End": 0x23,
          "Home": 0x24, "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27, "ArrowDown": 0x28,
          "PrintScreen": 0x2C, "Insert": 0x2D, "Delete": 0x2E, "MetaLeft": 0x5B, "MetaRight": 0x5C,
          "ContextMenu": 0x5D, "NumLock": 0x90, "ScrollLock": 0x91, "Semicolon": 0xBA, "Equal": 0xBB,
          "Comma": 0xBC, "Minus": 0xBD, "Period": 0xBE, "Slash": 0xBF, "Backquote": 0xC0, "BracketLeft": 0xDB,
          "Backslash": 0xDC, "BracketRight": 0xDD, "Quote": 0xDE, "IntlBackslash": 0xE2, "IntlRo": 0xC1,
          "NumpadMultiply": 0x6A, "NumpadAdd": 0x6B, "NumpadSubtract": 0x6D, "NumpadDecimal": 0x6E,
          "NumpadDivide": 0x6F, "NumpadComma": 0xC2, "AudioVolumeMute": 0xAD, "AudioVolumeDown": 0xAE,
          "AudioVolumeUp": 0xAF, "MediaTrackNext": 0xB0, "MediaTrackPrevious": 0xB1, "MediaPlayPause": 0xB3}
    for _i in range(26):
        VK["Key" + chr(65 + _i)] = 0x41 + _i
    for _i in range(10):
        VK[f"Digit{_i}"] = 0x30 + _i
        VK[f"Numpad{_i}"] = 0x60 + _i
    for _i in range(1, 25):
        VK[f"F{_i}"] = 0x6F + _i
    VK_ESTENDIDA = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5,
                    0x6F, 0x90}
    ATALHOS = {"win": [0x5B], "alt_tab": [0xA4, 0x09], "ctrl_shift_esc": [0xA2, 0xA0, 0x1B], "alt_f4": [0xA4, 0x73],
               "ctrl_c": [0xA2, 0x43], "ctrl_v": [0xA2, 0x56], "ctrl_z": [0xA2, 0x5A], "ctrl_a": [0xA2, 0x41],
               "win_d": [0x5B, 0x44], "win_e": [0x5B, 0x45], "win_r": [0x5B, 0x52], "print": [0x2C],
               "esc": [0x1B], "win_tab": [0x5B, 0x09], "ctrl_alt_del": [0xA2, 0xA0, 0x1B]}

    class EntradaWindows:
        """Mouse e teclado de verdade (SendInput), nas coordenadas da tela que está sendo mostrada."""

        def __init__(self, tela):
            self.tela = tela
            self.apertadas = set()
            self.botoes = set()

        def _mandar(self, *entradas):
            arr = (INPUT * len(entradas))(*entradas)
            user32.SendInput(len(entradas), arr, ctypes.sizeof(INPUT))

        def _ponto(self, x, y, w, h):
            sx = self.tela.x + x * self.tela.w / max(1, w)
            sy = self.tela.y + y * self.tela.h / max(1, h)
            vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            vw, vh = max(2, user32.GetSystemMetrics(78)), max(2, user32.GetSystemMetrics(79))
            return int((sx - vx) * 65535 / (vw - 1)), int((sy - vy) * 65535 / (vh - 1))

        def _mouse(self, flags, x=0, y=0, dado=0):
            e = INPUT(type=0)
            e.u.mi = MOUSEINPUT(x, y, dado & 0xFFFFFFFF, flags, 0, 0)
            self._mandar(e)

        def mouse(self, acao, botao, x, y, w, h):
            nx, ny = self._ponto(x, y, w, h)
            self._mouse(0x0001 | 0x8000 | 0x4000, nx, ny)  # move, absoluto, área de trabalho toda
            if acao in ("down", "up"):
                base = {0: 0x0002, 2: 0x0008, 1: 0x0020}.get(botao, 0x0002)
                if acao == "up":
                    base <<= 1
                    self.botoes.discard(botao)
                else:
                    self.botoes.add(botao)
                self._mouse(base)

        def roda(self, dy, dx):
            if dy:
                self._mouse(0x0800, dado=int(-dy))
            if dx:
                self._mouse(0x01000, dado=int(dx))

        def _tecla_vk(self, vk, solta):
            e = INPUT(type=1)
            flags = (0x0001 if vk in VK_ESTENDIDA else 0) | (0x0002 if solta else 0)
            e.u.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)
            self._mandar(e)
            (self.apertadas.discard if solta else self.apertadas.add)(vk)

        def tecla(self, codigo, chave, apertou):
            vk = VK.get(codigo)
            if vk:
                self._tecla_vk(vk, not apertou)
            elif apertou and chave and len(chave) == 1:
                self.texto(chave)

        def texto(self, s):
            entradas = []
            for ch in str(s)[:500]:
                cod = ord(ch)
                unidades = [cod] if cod < 0x10000 else [0xD800 + ((cod - 0x10000) >> 10), 0xDC00 + ((cod - 0x10000) & 0x3FF)]
                for u in unidades:
                    for solta in (0, 0x0002):
                        e = INPUT(type=1)
                        e.u.ki = KEYBDINPUT(0, u, 0x0004 | solta, 0, 0)
                        entradas.append(e)
            if entradas:
                self._mandar(*entradas)

        def atalho(self, nome):
            if nome == "bloquear":
                user32.LockWorkStation()
                return
            teclas = ATALHOS.get(nome)
            if not teclas:
                return
            for vk in teclas:
                self._tecla_vk(vk, False)
            for vk in reversed(teclas):
                self._tecla_vk(vk, True)

        def soltar_tudo(self):
            for vk in list(self.apertadas):
                self._tecla_vk(vk, True)
            for b in list(self.botoes):
                self._mouse({0: 0x0004, 2: 0x0010, 1: 0x0040}.get(b, 0x0004))
            self.botoes.clear()

    def ler_area():
        for _ in range(10):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return ""
        try:
            h = user32.GetClipboardData(13)
            if not h:
                return ""
            p = kernel32.GlobalLock(h)
            try:
                return ctypes.wstring_at(p) if p else ""
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()

    def escrever_area(texto):
        dados = (str(texto) + "\0").encode("utf-16-le")
        for _ in range(10):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return False
        try:
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(0x0002, len(dados))
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, dados, len(dados))
            kernel32.GlobalUnlock(h)
            return bool(user32.SetClipboardData(13, h))
        finally:
            user32.CloseClipboard()

    def perguntar_permissao(quem, segundos=30):
        """Janela na tela do computador: o dono decide. Sem resposta em 30 s = não."""
        texto = (f"{quem} quer ver e controlar este computador pelo Casa Conectada (acesso remoto).\n\n"
                 "Permitir agora?")
        flags = 0x04 | 0x20 | 0x40000 | 0x10000 | 0x1000  # sim/não, pergunta, por cima, em foco, do sistema
        try:
            r = user32.MessageBoxTimeoutW(None, texto, "Casa Conectada - acesso remoto", flags, 0, segundos * 1000)
        except AttributeError:
            r = user32.MessageBoxW(None, texto, "Casa Conectada - acesso remoto", flags)
        return r == 6

    TelaReal, EntradaReal = TelaWindows, EntradaWindows
else:
    def listar_monitores():
        return [{"n": 0, "x": 0, "y": 0, "w": 1280, "h": 720, "principal": True}]

    def ler_area():
        return _area_teste[0]

    def escrever_area(texto):
        _area_teste[0] = str(texto)
        return True

    def perguntar_permissao(quem, segundos=30):
        return os.environ.get("CASA_AGENTE_TESTE_RESPOSTA", "sim") == "sim"

    TelaReal = EntradaReal = None

_area_teste = [""]


class TelaTeste:
    """Tela de mentira pros testes: uma faixa que anda."""

    def __init__(self, monitor=0):
        self.x = self.y = 0
        self.w, self.h = 1280, 720
        self.n = 0

    def capturar(self):
        self.n += 1
        faixa = (self.n * 16) % self.w
        linha = bytes([40, 80, 160, 255]) * faixa + bytes([255, 255, 255, 255]) * 32 + bytes([40, 80, 160, 255]) * (self.w - faixa - 32)
        linha = linha[:self.w * 4]
        return linha * self.h

    def fechar(self):
        pass


class EntradaTeste:
    def __init__(self, tela):
        self.tela = tela
        self.arquivo = os.environ.get("CASA_AGENTE_TESTE_LOG", "")

    def _log(self, *coisas):
        if self.arquivo:
            with open(self.arquivo, "a", encoding="utf-8") as f:
                f.write(json.dumps(coisas, ensure_ascii=False) + "\n")

    def mouse(self, acao, botao, x, y, w, h):
        self._log("mouse", acao, botao, round(x * self.tela.w / max(1, w)), round(y * self.tela.h / max(1, h)))

    def roda(self, dy, dx):
        self._log("roda", dy, dx)

    def tecla(self, codigo, chave, apertou):
        self._log("tecla", codigo, chave, apertou)

    def texto(self, s):
        self._log("texto", s)

    def atalho(self, nome):
        self._log("atalho", nome)

    def soltar_tudo(self):
        self._log("soltar")


def modo_teste():
    return bool(os.environ.get("CASA_AGENTE_TESTE"))


# --------------------------------------------------------------- vídeo H.264 ----------
class Codificador:
    """Transforma as imagens da tela em vídeo H.264 (PyAV). Tenta o x264 e depois os da placa de vídeo."""
    ORDEM = ["libx264", "h264_nvenc", "h264_qsv", "h264_amf", "h264_mf"]

    def __init__(self, w, h, fps, taxa):
        import av
        self.av = av
        self.w, self.h = w, h
        self.nome = ""
        erros = []
        for nome in self.ORDEM:
            try:
                c = av.CodecContext.create(nome, "w")
                c.width, c.height, c.pix_fmt = w, h, "yuv420p"
                c.time_base = Fraction(1, 1000)
                c.framerate = Fraction(fps, 1)
                c.bit_rate = taxa
                c.gop_size = fps * 3
                c.max_b_frames = 0
                if nome == "libx264":
                    c.options = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline"}
                elif nome == "h264_nvenc":
                    c.options = {"preset": "p1", "tune": "ull", "zerolatency": "1", "profile": "baseline"}
                elif nome == "h264_qsv":
                    c.options = {"preset": "veryfast", "low_power": "1"}
                elif nome == "h264_amf":
                    c.options = {"usage": "ultralowlatency", "profile": "constrained_baseline"}
                c.open()
                q = av.VideoFrame(w, h, "yuv420p")
                q.pts = 0
                c.encode(q)
                self.c, self.nome = c, nome
                break
            except Exception as e:  # esse não tem / não funciona aqui: tenta o próximo
                erros.append(f"{nome}: {e}")
        if not self.nome:
            raise RuntimeError("sem codificador de vídeo: " + " | ".join(erros)[:300])
        self.pts = 1

    def codificar(self, quadro, chave=False):
        quadro.pts = self.pts
        self.pts += 1
        quadro.pict_type = self.av.video.frame.PictureType.I if chave else self.av.video.frame.PictureType.NONE
        return [(bytes(p), bool(p.is_keyframe)) for p in self.c.encode(quadro)]


def quadro_de_bgra(av, dados, w, h, ow, oh, rapido=False):
    """Imagem crua da tela (BGRA) -> quadro YUV já no tamanho do vídeo."""
    try:
        q = av.VideoFrame.from_bytes(dados, w, h, "bgra")
    except Exception:
        q = av.VideoFrame(w, h, "bgra")
        linha, passo = q.planes[0].line_size, w * 4
        if linha == passo:
            q.planes[0].update(dados)
        else:
            destino, mv = bytearray(linha * h), memoryview(dados)
            for i in range(h):
                destino[i * linha:i * linha + passo] = mv[i * passo:(i + 1) * passo]
            q.planes[0].update(destino)
    if rapido:
        return q.reformat(width=ow, height=oh, format="yuv420p", interpolation="FAST_BILINEAR")
    return q.reformat(width=ow, height=oh, format="yuv420p")


def tamanho_saida(w, h, maximo):
    esc = min(1.0, maximo / max(w, h))
    ow, oh = int(w * esc) // 8 * 8, int(h * esc) // 8 * 8
    return max(64, ow), max(64, oh)


# --------------------------------------------------------------- a sessão (alguém vendo a tela) ----------
class Aviso:
    """Barrinha por cima de tudo enquanto alguém está vendo a tela (e botão pra encerrar)."""

    def __init__(self, quem, ao_encerrar):
        self.fim = threading.Event()
        self.quem, self.ao_encerrar = quem, ao_encerrar
        if sys.platform == "win32" and not modo_teste():
            threading.Thread(target=self._rodar, daemon=True).start()

    def _rodar(self):
        try:
            import tkinter as tk
            raiz = tk.Tk()
            raiz.overrideredirect(True)
            raiz.attributes("-topmost", True)
            try:
                raiz.attributes("-alpha", 0.92)
            except Exception:
                pass
            raiz.configure(bg="#1f6f5c")
            tk.Label(raiz, text=f"●  {self.quem} está vendo esta tela (Casa Conectada)", fg="white", bg="#1f6f5c",
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=(12, 8), pady=6)
            tk.Button(raiz, text="Encerrar", command=lambda: (self.ao_encerrar(), self.fim.set()), relief="flat",
                      bg="#c0392b", fg="white", activebackground="#e74c3c", font=("Segoe UI", 9, "bold"),
                      padx=10).pack(side="left", padx=(0, 8), pady=4)
            raiz.update_idletasks()
            larg = raiz.winfo_reqwidth()
            raiz.geometry(f"+{(raiz.winfo_screenwidth() - larg) // 2}+0")

            def olhar():
                if self.fim.is_set():
                    raiz.destroy()
                else:
                    raiz.after(300, olhar)
            raiz.after(300, olhar)
            raiz.mainloop()
        except Exception:
            pass

    def fechar(self):
        self.fim.set()


PC_FRACO = (os.cpu_count() or 1) <= 2 or bool(os.environ.get("CASA_PC_FRACO"))
_aliviando = set()


def aliviar_windows(sessao, ligar):
    """Durante o acesso: relógio do Windows mais fino (imagem no ritmo certo) e, no Windows 7, o vidro do Aero desligado,
    que faz ler a tela ficar várias vezes mais lento. Volta tudo quando o último acesso termina (ou se o programa fechar)."""
    if sys.platform != "win32":
        return
    antes = bool(_aliviando)
    (_aliviando.add if ligar else _aliviando.discard)(id(sessao))
    if antes == bool(_aliviando):
        return
    import ctypes
    try:
        winmm = ctypes.WinDLL("winmm")
        (winmm.timeBeginPeriod if ligar else winmm.timeEndPeriod)(1)
        if sys.getwindowsversion()[:2] < (6, 2):
            ctypes.WinDLL("dwmapi").DwmEnableComposition(0 if ligar else 1)
    except (OSError, AttributeError):
        pass


class SessaoTela:
    def __init__(self, conexao, pedido):
        self.conexao = conexao
        self.sid = str(pedido.get("sessao", ""))
        self.sid_bytes = bytes.fromhex(self.sid)[:8].ljust(8, b"\0")
        self.quem = str(pedido.get("quem", "Alguém"))[:40]
        self.maximo = max(320, min(3840, int(pedido.get("tamanho", 1280))))
        self.taxa = max(300_000, min(20_000_000, int(pedido.get("taxa", 4_000_000))))
        self.fps = max(5, min(60, int(pedido.get("fps", 30))))
        self.monitor = int(pedido.get("monitor", 0))
        self.parar = threading.Event()
        self.pedir_chave = threading.Event()
        self.entrada = None
        self.tela = None
        self.erro = ""
        self.aviso = None

    def iniciar(self):
        threading.Thread(target=self._rodar, daemon=True).start()

    def _mandar(self, pacote):
        self.conexao.ws.enviar_bin(bytes([CANAL_VIDEO]) + self.sid_bytes + pacote)

    def _rodar(self):
        try:
            try:
                import av
            except ImportError:  # o Python do pacote do Windows 7 vem sem ele: o servidor baixa
                preparar = self.conexao.config.get("preparar_video")
                if not preparar:
                    raise RuntimeError("Falta o componente de vídeo neste computador (pip install av).")
                preparar()
                import av
            if PC_FRACO:  # melhor uma imagem menor e solta do que grande e travando
                self.maximo, self.fps, self.taxa = min(self.maximo, 1024), min(self.fps, 20), min(self.taxa, 2_000_000)
            aliviar_windows(self, True)
            self.tela = (TelaTeste if modo_teste() or TelaReal is None else TelaReal)(self.monitor)
            self.entrada = (EntradaTeste if modo_teste() or EntradaReal is None else EntradaReal)(self.tela)
            ow, oh = tamanho_saida(self.tela.w, self.tela.h, self.maximo)
            cod = Codificador(ow, oh, self.fps, self.taxa)
            self.conexao.ws.enviar_json({"t": "sessao_info", "sessao": self.sid, "codificador": cod.nome,
                                         "tela": [self.tela.w, self.tela.h], "video": [ow, oh]})
            self._mandar(b"\x80\x00\x00\x00" + struct.pack(">II", ow, oh))
            self.aviso = Aviso(self.quem, self.encerrar_pelo_dono)
            inicio, intervalo, primeiro = time.time(), 1.0 / self.fps, True
            antes, iguais, mandou = None, 0, 0.0
            while not self.parar.is_set():
                t = time.time()
                bruto = self.tela.capturar()
                iguais = iguais + 1 if bruto == antes else 0
                if iguais > 6 and t - mandou < 1 and not self.pedir_chave.is_set():  # tela parada: não gasta nada
                    self.parar.wait(min(0.05, intervalo))
                    continue
                antes, mandou = bruto, t
                quadro = quadro_de_bgra(av, bruto, self.tela.w, self.tela.h, ow, oh, rapido=PC_FRACO)
                chave = primeiro or self.pedir_chave.is_set()
                self.pedir_chave.clear()
                primeiro = False
                pts = int((t - inicio) * 1_000_000)
                for dados, eh_chave in cod.codificar(quadro, chave):
                    marca = (1 << 61) if eh_chave else 0
                    self._mandar(struct.pack(">QI", marca | pts, len(dados)) + dados)
                espera = intervalo - (time.time() - t)
                if espera > 0:
                    self.parar.wait(espera)
        except (OSError, ConnectionError) as e:
            self.erro = str(e)
        except Exception as e:  # nunca derruba o programa
            self.erro = f"{type(e).__name__}: {e}"
        finally:
            aliviar_windows(self, False)
            if self.entrada:
                try:
                    self.entrada.soltar_tudo()
                except Exception:
                    pass
            if self.tela:
                self.tela.fechar()
            if self.aviso:
                self.aviso.fechar()
            if not self.parar.is_set():
                try:
                    self.conexao.ws.enviar_json({"t": "fim", "sessao": self.sid, "motivo": self.erro or "acabou"})
                except (OSError, ConnectionError):
                    pass

    def encerrar_pelo_dono(self):
        self.parar.set()
        try:
            self.conexao.ws.enviar_json({"t": "fim", "sessao": self.sid, "motivo": "O dono do computador encerrou."})
        except (OSError, ConnectionError):
            pass

    def eventos(self, lista):
        e = self.entrada
        if e is None:
            return
        for ev in lista[:80]:
            try:
                t = ev.get("t")
                if t in ("down", "move", "up"):  # dedo (celular) = botão esquerdo
                    e.mouse(t, 0, float(ev["x"]), float(ev["y"]), float(ev["w"]), float(ev["h"]))
                elif t == "mouse":
                    e.mouse(ev.get("a", "move"), int(ev.get("b", 0)), float(ev["x"]), float(ev["y"]),
                            float(ev["w"]), float(ev["h"]))
                elif t == "roda":
                    e.roda(float(ev.get("dy", 0)), float(ev.get("dx", 0)))
                elif t == "pctecla":
                    e.tecla(str(ev.get("code", ""))[:30], str(ev.get("key", ""))[:8], bool(ev.get("down")))
                elif t == "texto":
                    e.texto(str(ev.get("v", ""))[:500])
                elif t == "atalho":
                    e.atalho(str(ev.get("nome", ""))[:30])
                elif t == "tecla":  # botões da janela pensados pra TV
                    mapa = {"BACK": "esc", "HOME": "win_d", "APP_SWITCH": "alt_tab", "ENTER": None}
                    nome = mapa.get(str(ev.get("k")))
                    if nome:
                        e.atalho(nome)
                elif t == "keycode" and int(ev.get("k", 0)) == 67:
                    e.tecla("Backspace", "", True)
                    e.tecla("Backspace", "", False)
                elif t == "keycode" and int(ev.get("k", 0)) == 66:
                    e.tecla("Enter", "", True)
                    e.tecla("Enter", "", False)
            except (KeyError, ValueError, TypeError):
                continue


# --------------------------------------------------------------- a conexão com o servidor ----------
def pasta_downloads():
    p = os.path.join(os.path.expanduser("~"), "Downloads", "Casa Conectada")
    os.makedirs(p, exist_ok=True)
    return p


def nome_seguro(nome):
    nome = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(nome))[:120].strip(" .") or "arquivo"
    return nome


class ConexaoAgente:
    """Uma conexão com um servidor da casa. Reconecta sozinha."""

    def __init__(self, url, credencial, info, config):
        self.url = url
        self.credencial = credencial  # {"tipo": "casa", "prova": fn(nonce)} ou {"tipo": "token"/"codigo", ...}
        self.info = info
        self.config = config  # {"sem_pedir": fn(), "salvar_token": fn(token, id), "ao_config": fn(dict)}
        self.ws = None
        self.sessao = None
        self.arquivos = {}
        self.estado = "desligado"
        self.parar = threading.Event()

    def rodar_para_sempre(self):
        espera = 3
        while not self.parar.is_set():
            try:
                self._uma_vez()
                espera = 3
            except Exception as e:
                self.estado = f"sem conexão: {e}"[:200]
            finally:
                self._encerrar_sessao()
                if self.ws:
                    self.ws.fechar()
                    self.ws = None
            self.parar.wait(espera)
            espera = min(60, espera * 2)

    def _uma_vez(self):
        self.ws = ws = conectar_ws(self.url)
        ws.sock.settimeout(30)
        op, dados = ws.receber()
        desafio = json.loads(dados)
        ola = {"t": "ola", "versao": VERSAO, **self.info}
        if self.credencial["tipo"] == "casa":
            ola["casa"] = self.credencial["prova"](desafio.get("nonce", ""))
        elif self.credencial.get("token"):
            ola["token"], ola["id"] = self.credencial["token"], self.credencial.get("id", "")
        else:
            ola["codigo"] = self.credencial.get("codigo", "")
        ws.enviar_json(ola)
        op, dados = ws.receber()
        resposta = json.loads(dados)
        if resposta.get("t") != "bem_vindo":
            erro = resposta.get("erro", "o servidor recusou")
            if resposta.get("esquecer"):
                self.credencial.pop("token", None)
            self.parar.wait(30 if "código" in erro else 5)
            raise ConnectionError(erro)
        if resposta.get("token"):
            self.credencial.update(token=resposta["token"], id=resposta.get("id", ""))
            self.credencial.pop("codigo", None)
            self.config.get("salvar_token", lambda *a: None)(resposta["token"], resposta.get("id", ""))
        self.estado = "conectado"
        ws.sock.settimeout(75)
        vivo = threading.Event()

        def pingar():
            while not vivo.wait(20):
                try:
                    ws.ping()
                except (OSError, ConnectionError):
                    break
        threading.Thread(target=pingar, daemon=True).start()
        try:
            while True:
                op, dados = ws.receber()
                if op == 2:
                    self._binario(dados)
                    continue
                try:
                    msg = json.loads(dados)
                except ValueError:
                    continue
                self._mensagem(msg)
        finally:
            vivo.set()

    def _mensagem(self, msg):
        t = msg.get("t")
        if t == "iniciar":
            threading.Thread(target=self._pedido_de_sessao, args=(msg,), daemon=True).start()
        elif t == "parar":
            if self.sessao and self.sessao.sid == msg.get("sessao"):
                self._encerrar_sessao()
        elif t == "eventos":
            if self.sessao and self.sessao.sid == msg.get("sessao"):
                self.sessao.eventos(msg.get("eventos") or [])
        elif t == "idr":
            if self.sessao:
                self.sessao.pedir_chave.set()
        elif t == "copiar":
            self.ws.enviar_json({"t": "area", "pedido": msg.get("pedido"), "texto": ler_area()[:100000]})
        elif t == "colar":
            ok = escrever_area(str(msg.get("texto", ""))[:100000])
            if ok and msg.get("e_colar") and self.sessao and self.sessao.entrada:
                self.sessao.entrada.atalho("ctrl_v")
            self.ws.enviar_json({"t": "colado", "pedido": msg.get("pedido"), "ok": ok})
        elif t == "arquivo":
            fid = str(msg.get("id", ""))[:16]
            caminho = os.path.join(pasta_downloads(), nome_seguro(msg.get("nome", "arquivo")))
            base, ext = os.path.splitext(caminho)
            n = 1
            while os.path.exists(caminho):
                caminho = f"{base} ({n}){ext}"
                n += 1
            self.arquivos[fid] = (open(caminho, "wb"), caminho)
        elif t == "arquivo_fim":
            fid = str(msg.get("id", ""))[:16]
            f, caminho = self.arquivos.pop(fid, (None, ""))
            if f:
                f.close()
            self.ws.enviar_json({"t": "arquivo_ok", "pedido": msg.get("pedido"), "id": fid, "caminho": caminho,
                                 "ok": bool(f)})
        elif t == "config":
            self.config.get("ao_config", lambda d: None)(msg)
        elif t == "monitores":
            self.ws.enviar_json({"t": "monitores", "pedido": msg.get("pedido"), "lista": listar_monitores()})

    def _binario(self, dados):
        if dados[:1] == bytes([CANAL_ARQUIVO]):
            fid = dados[1:9].hex()
            f, _c = self.arquivos.get(fid, (None, ""))
            if f:
                f.write(dados[9:])

    def _pedido_de_sessao(self, msg):
        quem = str(msg.get("quem", "Alguém"))[:40]
        sem_pedir = bool(self.config.get("sem_pedir", lambda: False)())
        if not sem_pedir and not perguntar_permissao(quem):
            self.ws.enviar_json({"t": "recusado", "sessao": msg.get("sessao"), "motivo": "Não aceitaram no computador."})
            return
        self._encerrar_sessao()
        self.sessao = SessaoTela(self, msg)
        self.ws.enviar_json({"t": "aceito", "sessao": self.sessao.sid, "sem_pedir": sem_pedir})
        self.sessao.iniciar()

    def _encerrar_sessao(self):
        s, self.sessao = self.sessao, None
        if s:
            s.parar.set()


def info_deste_computador():
    host = socket.gethostname()
    return {"so": "windows" if sys.platform == "win32" else sys.platform, "versao_so": platform.platform()[:60],
            "host": host, "modelo": platform.node()[:40], "monitores": listar_monitores(),
            "recursos": ["tela", "mouse", "teclado", "area", "arquivos", "atalhos", "monitores"]}


# --------------------------------------------------------------- rodando sozinho (outros PCs) ----------
def principal():
    import argparse
    p = argparse.ArgumentParser(description="Acesso remoto da Casa Conectada")
    p.add_argument("--servidor", help="endereço do servidor da casa, ex: 192.168.0.4:5000")
    p.add_argument("--codigo", help="código de 6 números que aparece no site (Acesso remoto > Adicionar)")
    p.add_argument("--sem-pedir", action="store_true", help="não perguntar antes de cada acesso (só no SEU computador)")
    a = p.parse_args()
    arq = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agente.json")
    cfg = {}
    if os.path.exists(arq):
        try:
            with open(arq, encoding="utf-8") as f:
                cfg = json.load(f)
        except ValueError:
            cfg = {}
    if a.servidor:
        cfg["servidor"] = a.servidor
    if a.sem_pedir:
        cfg["sem_pedir"] = True
    if not cfg.get("servidor"):
        cfg["servidor"] = input("Endereço do servidor da casa (ex: 192.168.0.4:5000): ").strip()
    if not cfg.get("token") and not a.codigo:
        a.codigo = input("Código que aparece no site (Acesso remoto > Adicionar aparelho): ").strip()

    def salvar():
        with open(arq, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
    salvar()
    cred = {"tipo": "token", "token": cfg.get("token"), "id": cfg.get("id", "")} if cfg.get("token") \
        else {"tipo": "codigo", "codigo": a.codigo}

    def salvar_token(token, id_):
        cfg.update(token=token, id=id_)
        salvar()
        print("Pronto! Este computador já aparece no site, em Acesso remoto.")
    c = ConexaoAgente(cfg["servidor"], cred, info_deste_computador(),
                      {"sem_pedir": lambda: bool(cfg.get("sem_pedir")), "salvar_token": salvar_token})
    print(f"Casa Conectada - acesso remoto {VERSAO}. Deixe esta janela aberta.")
    threading.Thread(target=c.rodar_para_sempre, daemon=True).start()
    ultimo = ""
    try:
        while True:
            time.sleep(2)
            if c.estado != ultimo:
                ultimo = c.estado
                print(time.strftime("%H:%M"), c.estado)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    principal()
