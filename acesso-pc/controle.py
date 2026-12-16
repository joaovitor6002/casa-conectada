"""Controle de videogame virtual (Xbox 360) no Windows, pelo driver ViGEmBus.

Quem acessa liga o controle no celular/iPhone/PC dele e os botões chegam aqui como se o controle
estivesse plugado neste computador. Precisa do driver ViGEmBus instalado (o DS4Windows já instala ele).
"""
import ctypes
import os
import sys
import threading

ERRO_NENHUM = 0x20000000
ERRO_SEM_DRIVER = 0xE0000001

# bits do XUSB_REPORT.wButtons
BOTOES = {"cima": 0x0001, "baixo": 0x0002, "esquerda": 0x0004, "direita": 0x0008, "start": 0x0010, "back": 0x0020,
          "ls": 0x0040, "rs": 0x0080, "lb": 0x0100, "rb": 0x0200, "guia": 0x0400,
          "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000}
TODOS_OS_BOTOES = 0xF7FF


class RelatorioXusb(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short),
                ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


_dll = None
_cliente = None
_trava = threading.Lock()


def _achar_dll():
    pastas = [getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(__file__))]
    for p in pastas:
        caminho = os.path.join(p, "vigem", "ViGEmClient.dll")
        if p and os.path.exists(caminho):
            return caminho
    return ""


def _carregar():
    global _dll
    if _dll is not None:
        return _dll
    if sys.platform != "win32":
        raise OSError("O controle virtual só funciona no Windows.")
    caminho = _achar_dll()
    if not caminho:
        raise OSError("Faltou o arquivo do controle virtual neste programa.")
    d = ctypes.CDLL(caminho)
    p = ctypes.c_void_p
    for nome, args, ret in (("vigem_alloc", (), p), ("vigem_free", (p,), None), ("vigem_connect", (p,), ctypes.c_uint),
                            ("vigem_disconnect", (p,), None), ("vigem_target_x360_alloc", (), p),
                            ("vigem_target_free", (p,), None), ("vigem_target_add", (p, p), ctypes.c_uint),
                            ("vigem_target_remove", (p, p), ctypes.c_uint),
                            ("vigem_target_x360_update", (p, p, RelatorioXusb), ctypes.c_uint)):
        f = getattr(d, nome)
        f.argtypes, f.restype = args, ret
    _dll = d
    return d


def _conectar():
    """Um cliente só pro programa todo (o driver aceita vários controles no mesmo cliente)."""
    global _cliente
    with _trava:
        if _cliente:
            return _cliente
        d = _carregar()
        c = d.vigem_alloc()
        if not c:
            raise OSError("Sem memória pro controle virtual.")
        erro = d.vigem_connect(c)
        if erro != ERRO_NENHUM:
            d.vigem_free(c)
            if erro == ERRO_SEM_DRIVER:
                raise OSError("Falta o driver ViGEmBus neste computador (o DS4Windows instala ele, ou baixe em "
                              "github.com/nefarius/ViGEmBus/releases).")
            raise OSError(f"O driver do controle virtual recusou (0x{erro:08X}).")
        _cliente = c
        return c


def disponivel():
    """(True, "") se dá pra criar controle; senão (False, motivo)."""
    try:
        _conectar()
        return True, ""
    except OSError as e:
        return False, str(e)


def _eixo(v):
    try:
        v = max(-1.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0
    return int(v * 32767)


def _gatilho(v):
    try:
        return int(max(0.0, min(1.0, float(v))) * 255)
    except (TypeError, ValueError):
        return 0


class ControleVirtual:
    def __init__(self):
        self.cliente = _conectar()
        self.alvo = _dll.vigem_target_x360_alloc()
        erro = _dll.vigem_target_add(self.cliente, self.alvo)
        if erro != ERRO_NENHUM:
            _dll.vigem_target_free(self.alvo)
            self.alvo = None
            if erro in (0xE0000007, 0xE0000009):
                raise OSError("O driver do controle virtual está instalado, mas não respondeu: reinicie o computador "
                              "(depois de instalar o ViGEmBus o Windows precisa reiniciar uma vez).")
            raise OSError(f"Não consegui plugar o controle virtual (0x{erro:08X}).")

    def atualizar(self, m):
        """m: {"b": bits dos botões, "lt", "rt": 0..1, "lx", "ly", "rx", "ry": -1..1 (y pra cima = positivo)}."""
        if not self.alvo:
            return
        r = RelatorioXusb()
        try:
            r.wButtons = int(m.get("b", 0)) & TODOS_OS_BOTOES
        except (TypeError, ValueError):
            r.wButtons = 0
        r.bLeftTrigger, r.bRightTrigger = _gatilho(m.get("lt")), _gatilho(m.get("rt"))
        r.sThumbLX, r.sThumbLY = _eixo(m.get("lx")), _eixo(m.get("ly"))
        r.sThumbRX, r.sThumbRY = _eixo(m.get("rx")), _eixo(m.get("ry"))
        _dll.vigem_target_x360_update(self.cliente, self.alvo, r)

    def fechar(self):
        if self.alvo:
            try:
                self.atualizar({})  # solta tudo antes de desplugar
                _dll.vigem_target_remove(self.cliente, self.alvo)
                _dll.vigem_target_free(self.alvo)
            except OSError:
                pass
            self.alvo = None
