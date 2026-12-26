"""Janela própria do Casa Conectada Acesso (sem o Edge): uma janela normal do Windows, com o nosso ícone, e a página
desenhada dentro dela pelo WebView2, o componente da Microsoft pra isso. Funciona igual no Windows 7, 8, 10 e 11.

É feito direto na API do Windows (ctypes) pra não precisar do .NET, que falta em muito Windows 7."""
import ctypes
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as W

APP_ID = "CasaConectada.Acesso"
MOTOR_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # instalador oficial do WebView2 (no Windows 7 ele põe a versão 109)
_abertas = {}  # nome -> hwnd
_trava = threading.Lock()
registrar = print

if sys.platform == "win32":
    user32, kernel32, ole32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class WNDCLASSEX(ctypes.Structure):
        _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE),
                    ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR), ("hIconSm", W.HICON)]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", W.UINT), ("flags", W.UINT), ("showCmd", W.UINT), ("ptMin", W.POINT), ("ptMax", W.POINT), ("rc", W.RECT)]

    user32.DefWindowProcW.restype = LRESULT
    user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    user32.CreateWindowExW.restype = W.HWND
    user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
    user32.LoadImageW.restype = W.HANDLE
    user32.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
    user32.LoadCursorW.restype = W.HANDLE
    user32.LoadCursorW.argtypes = [W.HINSTANCE, W.LPVOID]
    user32.SendMessageW.restype = LRESULT
    user32.SendMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    user32.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT]
    user32.GetClientRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
    user32.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
    user32.GetWindowPlacement.argtypes = user32.SetWindowPlacement.argtypes = [W.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
    user32.GetWindowLongW.argtypes = [W.HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [W.HWND, ctypes.c_int, W.LONG]
    user32.SetWindowTextW.argtypes = [W.HWND, W.LPCWSTR]
    for _f in ("ShowWindow",):
        getattr(user32, _f).argtypes = [W.HWND, ctypes.c_int]
    for _f in ("DestroyWindow", "IsWindow", "IsIconic", "SetForegroundWindow", "UpdateWindow", "SetFocus"):
        getattr(user32, _f).argtypes = [W.HWND]
    user32.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
    user32.SystemParametersInfoW.argtypes = [W.UINT, W.UINT, W.LPVOID, W.UINT]
    kernel32.GetModuleHandleW.restype = W.HMODULE
    kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]
    ole32.CoTaskMemFree.argtypes = [W.LPVOID]
    ole32.CoInitializeEx.argtypes = [W.LPVOID, W.DWORD]
    ole32.CLSIDFromString.argtypes = [W.LPCWSTR, W.LPVOID]


# ---------------------------------------------------------------- COM na unha ----------
def _guid(texto):
    b = (ctypes.c_byte * 16)()
    ole32.CLSIDFromString("{" + texto + "}", b)
    return bytes(b)


def _chamar(obj, indice, *args, tipos=()):
    """Chama a função número `indice` de um objeto COM."""
    tabela = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *tipos)(tabela[indice])(obj, *args)


class _Avisado:
    """Objeto COM com uma função só (Invoke): é assim que o WebView2 avisa que algo aconteceu."""
    QI = AR = INV = None

    def __init__(self, iid, funcao):
        cls = _Avisado
        if cls.QI is None:
            cls.QI = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
            cls.AR = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
            cls.INV = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        aceitos = (_guid(iid), _guid("00000000-0000-0000-C000-000000000046"))

        def qi(eu, riid, saida):
            if ctypes.string_at(riid, 16) in aceitos:
                saida[0] = eu
                return 0
            saida[0] = None
            return -2147467262  # E_NOINTERFACE

        def inv(_eu, a, b):
            try:
                funcao(a, b)
            except Exception as e:  # um erro nosso nunca pode atravessar pro lado do Windows
                registrar(f"Janela: {e!r}")
            return 0
        # a contagem de referências não importa: o Python segura o objeto enquanto a janela existir
        self.partes = (cls.QI(qi), cls.AR(lambda _e: 2), cls.AR(lambda _e: 1), cls.INV(inv))
        self.tabela = (ctypes.c_void_p * 4)(*[ctypes.cast(p, ctypes.c_void_p).value for p in self.partes])
        self.obj = (ctypes.c_void_p * 1)(ctypes.addressof(self.tabela))
        self.ptr = ctypes.c_void_p(ctypes.addressof(self.obj))


def _texto_com(obj, indice):
    p = ctypes.c_void_p()
    if _chamar(obj, indice, ctypes.byref(p), tipos=(ctypes.c_void_p,)) != 0 or not p.value:
        return ""
    texto = ctypes.wstring_at(p.value)
    ole32.CoTaskMemFree(p)
    return texto


# ---------------------------------------------------------------- o motor (WebView2) ----------
_loader = None


def _carregar_loader():
    global _loader
    if _loader is None:
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        _loader = ctypes.WinDLL(os.path.join(base, "webview2", "WebView2Loader.dll"))
        _loader.GetAvailableCoreWebView2BrowserVersionString.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        _loader.CreateCoreWebView2EnvironmentWithOptions.argtypes = [W.LPCWSTR, W.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
        for f in (_loader.GetAvailableCoreWebView2BrowserVersionString, _loader.CreateCoreWebView2EnvironmentWithOptions):
            f.restype = ctypes.c_long
    return _loader


def versao_do_motor():
    """Versão do WebView2 instalada, ou "" se não tem."""
    if sys.platform != "win32":
        return ""
    try:
        p = ctypes.c_void_p()
        if _carregar_loader().GetAvailableCoreWebView2BrowserVersionString(None, ctypes.byref(p)) != 0 or not p.value:
            return ""
        v = ctypes.wstring_at(p.value)
        ole32.CoTaskMemFree(p)
        return v
    except OSError:
        return ""


def instalar_motor(pasta):
    """Baixa o instalador da Microsoft, confere a assinatura dele e instala em silêncio, só pra este usuário. Demora uns minutos."""
    import urllib.request
    arq = os.path.join(pasta, "instalar-webview2.exe")
    sem_janela = 0x08000000
    try:
        with urllib.request.urlopen(MOTOR_URL, timeout=60) as r, open(arq, "wb") as f:
            f.write(r.read(20_000_000))
        ps = "$s=Get-AuthenticodeSignature $env:CC_ARQ; if($s.Status -eq 'Valid'){$s.SignerCertificate.Subject}"
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=90, creationflags=sem_janela,
                           env=dict(os.environ, CC_ARQ=arq))
        if b"O=Microsoft Corporation" not in r.stdout:
            registrar("Janela própria: a assinatura do componente da Microsoft não confere, não instalei.")
            return False
        subprocess.run([arq, "/silent", "/install"], timeout=1200, creationflags=sem_janela)
        return bool(versao_do_motor())
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        registrar(f"Janela própria: não deu pra instalar o componente da Microsoft ({e})")
        return False
    finally:
        try:
            os.remove(arq)
        except OSError:
            pass


# ---------------------------------------------------------------- a janela ----------
def _icone(tamanho):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for pasta in (os.path.join(base, "ui"), base):
        arq = os.path.join(pasta, "icone.ico")
        if os.path.exists(arq):
            return user32.LoadImageW(None, arq, 1, tamanho, tamanho, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
    return None


def identificar_programa():
    """A barra de tarefas trata o programa como ele mesmo (e não como "um navegador" ou "Python")."""
    if sys.platform == "win32":
        try:
            shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(APP_ID))
        except (OSError, AttributeError):
            pass


class Janela:
    def __init__(self, nome, url, titulo, largura, altura, pasta, ao_falhar):
        self.nome, self.url, self.titulo, self.pasta, self.ao_falhar = nome, url, titulo, pasta, ao_falhar
        self.largura, self.altura = largura, altura
        self.hwnd = self.controle = self.web = None
        self.guardar = []  # objetos que o WebView2 usa: não podem ser recolhidos
        self.antes_cheia = None
        self.motivo = ""

    def rodar(self):
        ole32.CoInitializeEx(None, 2)  # STA: o WebView2 exige
        try:
            self._criar()
            if self.hwnd:
                msg = W.MSG()
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self.motivo = repr(e)
        finally:
            with _trava:
                _abertas.pop(self.nome, None)
            if self.motivo:
                registrar("Janela própria: " + self.motivo)
                self.ao_falhar()
            self.guardar.clear()

    def _criar(self):
        inst = kernel32.GetModuleHandleW(None)
        self.proc = WNDPROC(self._mensagem)
        classe = f"CasaConectadaAcesso{threading.get_ident()}"
        wc = WNDCLASSEX(cbSize=ctypes.sizeof(WNDCLASSEX), lpfnWndProc=self.proc, hInstance=inst, lpszClassName=classe,
                        hIcon=_icone(48), hIconSm=_icone(16), hCursor=user32.LoadCursorW(None, 32512))
        wc.hbrBackground = ctypes.WinDLL("gdi32").CreateSolidBrush(0x30170E)  # o azul do app: sem clarão branco ao abrir
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError()
        area = W.RECT()
        user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # área livre da tela
        dc = user32.GetDC(None)
        escala = ctypes.WinDLL("gdi32").GetDeviceCaps(W.HDC(dc), 88) / 96
        user32.ReleaseDC(None, W.HDC(dc))
        tw, th = area.right - area.left, area.bottom - area.top
        w, h = min(int(self.largura * escala), tw), min(int(self.altura * escala), th)
        x, y = area.left + (tw - w) // 2, area.top + (th - h) // 2
        self.hwnd = user32.CreateWindowExW(0, classe, self.titulo, 0x00CF0000, x, y, w, h, None, None, inst, None)
        if not self.hwnd:
            raise ctypes.WinError()
        with _trava:
            _abertas[self.nome] = self.hwnd
        try:  # barra de título escura (Windows 10/11)
            ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(W.HWND(self.hwnd), 20, ctypes.byref(ctypes.c_int(1)), 4)
        except (OSError, AttributeError):
            pass
        user32.ShowWindow(self.hwnd, 1)
        user32.UpdateWindow(self.hwnd)
        user32.SetForegroundWindow(self.hwnd)
        os.makedirs(self.pasta, exist_ok=True)
        pronto = self._avisado("4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d", self._ambiente_pronto)
        hr = _carregar_loader().CreateCoreWebView2EnvironmentWithOptions(None, self.pasta, None, pronto.ptr)
        if hr != 0:
            self._desistir(f"o componente não abriu (0x{hr & 0xFFFFFFFF:08X})")

    def _avisado(self, iid, funcao):
        a = _Avisado(iid, funcao)
        self.guardar.append(a)
        return a

    def _desistir(self, motivo):
        self.motivo = motivo
        user32.DestroyWindow(self.hwnd)

    def _ambiente_pronto(self, hr, amb):
        if not amb:
            return self._desistir(f"o componente não ligou (0x{(hr or 0) & 0xFFFFFFFF:08X})")
        if not user32.IsWindow(self.hwnd):
            return
        pronto = self._avisado("6c4819f3-c9b7-4260-8127-c9f5bde7f68c", self._controle_pronto)
        hr = _chamar(amb, 3, self.hwnd, pronto.ptr, tipos=(W.HWND, ctypes.c_void_p))
        if hr != 0:
            self._desistir(f"o desenho da página não abriu (0x{hr & 0xFFFFFFFF:08X})")

    def _controle_pronto(self, hr, controle):
        if not controle:
            return self._desistir(f"o desenho da página não ligou (0x{(hr or 0) & 0xFFFFFFFF:08X})")
        _chamar(controle, 1)  # AddRef: fica com a gente
        if not user32.IsWindow(self.hwnd):
            _chamar(controle, 24)
            return
        self.controle = controle
        web = ctypes.c_void_p()
        _chamar(controle, 25, ctypes.byref(web), tipos=(ctypes.c_void_p,))
        self.web = web.value
        conf = ctypes.c_void_p()
        if _chamar(self.web, 3, ctypes.byref(conf), tipos=(ctypes.c_void_p,)) == 0 and conf.value:
            _chamar(conf, 10, 0, tipos=(W.BOOL,))  # sem a barrinha de endereço embaixo
            _chamar(conf, 12, 0, tipos=(W.BOOL,))  # sem ferramentas de programador
            _chamar(conf, 18, 0, tipos=(W.BOOL,))  # Ctrl+roda não muda o tamanho das letras do programa
            _chamar(conf, 2)
        for indice, iid, funcao in ((46, "f5f2b923-953e-4042-9f95-f3a118e1afd4", self._mudou_titulo),
                                    (44, "d4c185fe-c81c-4989-97af-2d3fa7ab5651", self._abrir_fora),
                                    (52, "e45d98b1-afef-45be-8baf-6c7728867f73", self._tela_cheia),
                                    (59, "5c19e9e0-092f-486b-affa-ca8231913039",
                                     lambda _a, _b: user32.PostMessageW(self.hwnd, 0x10, 0, 0))):
            ficha = ctypes.c_int64()
            _chamar(self.web, indice, self._avisado(iid, funcao).ptr, ctypes.byref(ficha), tipos=(ctypes.c_void_p, ctypes.c_void_p))
        self._encaixar()
        _chamar(self.web, 5, self.url, tipos=(W.LPCWSTR,))
        self._focar()

    # --- o que a página pede
    def _mudou_titulo(self, _de, _args):
        t = _texto_com(self.web, 48)
        if t and not t.startswith("http"):
            user32.SetWindowTextW(self.hwnd, t[:120])

    def _abrir_fora(self, _de, args):
        """Links que abririam outra janela vão pro navegador da pessoa."""
        _chamar(args, 6, 1, tipos=(W.BOOL,))
        url = _texto_com(args, 3)
        if url.startswith(("https://", "http://")):
            import webbrowser
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    def _tela_cheia(self, _de, _args):
        cheia = W.BOOL()
        _chamar(self.web, 54, ctypes.byref(cheia), tipos=(ctypes.c_void_p,))
        estilo = user32.GetWindowLongW(self.hwnd, -16)
        if cheia.value and self.antes_cheia is None:
            lugar = WINDOWPLACEMENT(length=ctypes.sizeof(WINDOWPLACEMENT))
            user32.GetWindowPlacement(self.hwnd, ctypes.byref(lugar))
            self.antes_cheia = lugar

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cb", W.DWORD), ("tela", W.RECT), ("livre", W.RECT), ("flags", W.DWORD)]
            mi = MONITORINFO(cb=ctypes.sizeof(MONITORINFO))
            user32.MonitorFromWindow.restype = W.HANDLE
            user32.GetMonitorInfoW(W.HANDLE(user32.MonitorFromWindow(W.HWND(self.hwnd), 2)), ctypes.byref(mi))
            user32.SetWindowLongW(self.hwnd, -16, estilo & ~0x00CF0000)
            t = mi.tela
            user32.SetWindowPos(self.hwnd, None, t.left, t.top, t.right - t.left, t.bottom - t.top, 0x220)
        elif not cheia.value and self.antes_cheia is not None:
            user32.SetWindowLongW(self.hwnd, -16, estilo | 0x00CF0000)
            user32.SetWindowPlacement(self.hwnd, ctypes.byref(self.antes_cheia))
            user32.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x227)
            self.antes_cheia = None

    # --- o Windows
    def _encaixar(self):
        if self.controle:
            r = W.RECT()
            user32.GetClientRect(self.hwnd, ctypes.byref(r))
            if r.right and r.bottom:
                _chamar(self.controle, 6, r, tipos=(W.RECT,))

    def _focar(self):
        if self.controle:
            _chamar(self.controle, 12, 0, tipos=(ctypes.c_int,))

    def _mensagem(self, hwnd, msg, wp, lp):
        try:
            if msg == 0x0005:  # tamanho
                self._encaixar()
                if self.controle:
                    _chamar(self.controle, 4, 0 if wp == 1 else 1, tipos=(W.BOOL,))  # minimizada: a página descansa
                return 0
            if msg == 0x0003 and self.controle:  # mudou de lugar
                _chamar(self.controle, 23)
            elif msg == 0x0007:  # ganhou o foco
                self._focar()
                return 0
            elif msg == 0x02E0:  # foi pra um monitor com outra escala
                r = ctypes.cast(lp, ctypes.POINTER(W.RECT))[0]
                user32.SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x14)
                return 0
            elif msg == 0x0010:  # fechar
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == 0x0002:  # acabou
                if self.controle:
                    controle, self.controle = self.controle, None
                    _chamar(controle, 24)
                    _chamar(self.web, 2)
                    _chamar(controle, 2)
                user32.PostQuitMessage(0)
                return 0
        except Exception as e:
            registrar(f"Janela: {e!r}")
        return user32.DefWindowProcW(hwnd, msg, wp, lp)


def abrir(nome, url, titulo, largura, altura, pasta, ao_falhar):
    """Abre a janela num fio só dela. Se já tem uma com esse nome, traz pra frente. False = não tem o motor (use outro jeito)."""
    if not versao_do_motor():
        return False
    with _trava:
        h = _abertas.get(nome)
    if h and user32.IsWindow(h):
        if user32.IsIconic(h):
            user32.ShowWindow(h, 9)
        user32.SetForegroundWindow(h)
        return True
    threading.Thread(target=Janela(nome, url, titulo, largura, altura, pasta, ao_falhar).rodar, daemon=True).start()
    return True


def fechar_todas(espera=2.0):
    """Antes de o programa sair: fecha direito, pra não ficar processo do motor sobrando."""
    with _trava:
        lista = list(_abertas.values())
    for h in lista:
        user32.PostMessageW(h, 0x10, 0, 0)
    fim = time.time() + espera
    while _abertas and time.time() < fim:
        time.sleep(0.05)


def abrir_e_esperar(url, titulo, largura, altura, pasta):
    """Modo "--janela" (o programa principal roda como sistema e a janela tem que ser da pessoa). Devolve False se não deu."""
    if not versao_do_motor():
        return False
    identificar_programa()
    j = Janela("unica", url, titulo, largura, altura, pasta, lambda: None)
    j.rodar()
    return not j.motivo


def vestir_janela_do_edge(titulo, tentativas=20):
    """Enquanto o motor não está instalado, a janela ainda é do Edge: pelo menos põe a nossa casinha nela."""
    if sys.platform != "win32":
        return
    PROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
    grande, pequeno = _icone(48), _icone(16)

    def cada(h, _l):
        t, c = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(60)
        user32.GetWindowTextW(h, t, 200)
        user32.GetClassNameW(h, c, 60)
        if c.value.startswith("Chrome_WidgetWin") and t.value.startswith(titulo):
            user32.SendMessageW(h, 0x80, 1, grande or 0)
            user32.SendMessageW(h, 0x80, 0, pequeno or 0)
        return True
    for _ in range(tentativas):
        user32.EnumWindows(PROC(cada), 0)
        time.sleep(1.5)
