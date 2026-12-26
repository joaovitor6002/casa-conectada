"""Descanso de tela da casa (Windows 7 ao 11): relógio, tempo, lembretes e a casinha com as janelas acesas.
Aparece quando o computador fica parado e some no primeiro toque. Só usa a API do Windows (ctypes): o Python portátil
do Windows 7 não tem tkinter, e assim não gasta um navegador inteiro num computador fraco."""
import ctypes
import math
import random
import threading
import time
from datetime import datetime

DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
CEUS = {  # céu de cima, céu de baixo, chão, parede, telha, astro
    "noite": ("0B1236", "2A3C7D", "0C1530", "33498C", "55509A", "F4EFD8"),
    "amanhecer": ("3B3F8F", "F2A27C", "2C2E5E", "4A4E93", "33366E", "FFE3A1"),
    "dia": ("1F63C4", "7DB9F0", "1E5B52", "F0E6D2", "B4533C", "FFE07A"),
    "entardecer": ("2B2A6B", "E4735C", "1E1B45", "4B4689", "2F2A60", "FFD08A"),
}
_pedido = threading.Event()
_apareceu = threading.Event()
_estado = {"rodando": False, "erro": ""}


def _cor(hexa):
    return int(hexa[4:6] + hexa[2:4] + hexa[0:2], 16)


def hora_do_ceu(d):
    h = d.hour + d.minute / 60
    return "noite" if h < 5 or h >= 18.5 else ("amanhecer" if h < 7 else ("dia" if h < 16.75 else "entardecer"))


class _Entrada(ctypes.Structure):
    _fields_ = [("tam", ctypes.c_uint), ("quando", ctypes.c_uint)]


def _ultimo_toque():
    e = _Entrada(ctypes.sizeof(_Entrada), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(e))
    return e.quando


def _parado_ha():
    return ((ctypes.windll.kernel32.GetTickCount() - _ultimo_toque()) & 0xFFFFFFFF) / 1000


def _ocupado():
    """Jogo ou vídeo em tela cheia, tela bloqueada, ou um programa pedindo pra tela ficar acesa (vídeo tocando)."""
    estado = ctypes.c_int(5)
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(estado)) == 0 and estado.value in (1, 2, 3, 4):
        return True
    pedidos = ctypes.c_ulong(0)
    if ctypes.WinDLL("powrprof").CallNtPowerInformation(16, None, 0, ctypes.byref(pedidos), 4) == 0:
        return bool(pedidos.value & 2)
    return False


def mostrar_agora():
    """O "Ver agora" do site. Só devolve True depois que apareceu."""
    if not _estado["rodando"]:
        return False, "O descanso de tela não está rodando nesse computador."
    _apareceu.clear()
    _estado["erro"] = ""
    _pedido.set()
    if _apareceu.wait(12):
        return True, "ok"
    return False, _estado["erro"] or "Não apareceu (a tela está bloqueada?)."


def vigiar(minutos, dados):
    _estado["rodando"] = True
    try:
        while True:
            pediu = _pedido.wait(5)
            _pedido.clear()
            try:
                m = minutos()
                if pediu or (m and _parado_ha() >= m * 60 and not _ocupado()):
                    _mostrar(dados)
            except Exception as erro:  # noqa: BLE001 - tenta de novo depois, sem encher o log
                _estado["erro"] = str(erro)[:150] or "erro"
                print("Descanso de tela:", erro)
                time.sleep(300)
    finally:
        _estado["rodando"] = False


def _mostrar(buscar):
    from ctypes import wintypes as W
    u, g, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32"), ctypes.WinDLL("kernel32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class CLASSE(ctypes.Structure):
        _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("inst", W.HINSTANCE),
                    ("icone", W.HICON), ("seta", W.HANDLE), ("fundo", W.HBRUSH), ("menu", W.LPCWSTR), ("nome", W.LPCWSTR)]

    class PINTURA(ctypes.Structure):
        _fields_ = [("hdc", W.HDC), ("apagar", W.BOOL), ("rc", W.RECT), ("r", W.BOOL), ("i", W.BOOL), ("res", ctypes.c_byte * 32)]
    I, H, B = ctypes.c_int, W.HANDLE, W.BOOL
    for dll, nome, volta, args in (
            (u, "DefWindowProcW", LRESULT, [H, W.UINT, W.WPARAM, W.LPARAM]), (u, "BeginPaint", H, [H, ctypes.POINTER(PINTURA)]),
            (u, "CreateWindowExW", H, [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, I, I, I, I, H, H, H, W.LPVOID]),
            (u, "EndPaint", B, [H, ctypes.POINTER(PINTURA)]), (u, "DrawTextW", I, [H, W.LPCWSTR, I, ctypes.POINTER(W.RECT), W.UINT]),
            (u, "FillRect", I, [H, ctypes.POINTER(W.RECT), H]), (u, "GetDC", H, [H]), (u, "ReleaseDC", I, [H, H]),
            (u, "InvalidateRect", B, [H, W.LPVOID, B]), (u, "DestroyWindow", B, [H]), (u, "UpdateWindow", B, [H]),
            (u, "ShowWindow", B, [H, I]), (u, "IsWindowVisible", B, [H]), (u, "SetCursor", H, [H]), (u, "SetWindowPos", B, [H, H, I, I, I, I, W.UINT]),
            (u, "PeekMessageW", B, [ctypes.POINTER(W.MSG), H, W.UINT, W.UINT, W.UINT]), (k, "GetModuleHandleW", H, [W.LPCWSTR]),
            (u, "UnregisterClassW", B, [W.LPCWSTR, H]),
            (g, "CreateFontW", H, [I] * 5 + [W.DWORD] * 8 + [W.LPCWSTR]), (g, "CreateSolidBrush", H, [W.DWORD]), (g, "CreatePen", H, [I, I, W.DWORD]),
            (g, "SelectObject", H, [H, H]), (g, "DeleteObject", B, [H]), (g, "DeleteDC", B, [H]), (g, "CreateCompatibleDC", H, [H]),
            (g, "CreateCompatibleBitmap", H, [H, I, I]), (g, "BitBlt", B, [H, I, I, I, I, H, I, I, W.DWORD]), (g, "SetTextColor", W.DWORD, [H, W.DWORD]),
            (g, "SetBkMode", I, [H, I]), (g, "Ellipse", B, [H, I, I, I, I]), (g, "RoundRect", B, [H, I, I, I, I, I, I]),
            (g, "Polygon", B, [H, ctypes.POINTER(W.POINT), I]), (g, "GetStockObject", H, [I])):
        f = getattr(dll, nome)
        f.restype, f.argtypes = volta, args

    x0, y0, tw, th = u.GetSystemMetrics(76), u.GetSystemMetrics(77), u.GetSystemMetrics(78), u.GetSystemMetrics(79)
    pw, ph = u.GetSystemMetrics(0), u.GetSystemMetrics(1)  # a tela principal: é nela que fica o desenho
    un = min(ph / 768, pw / 1200)
    dc_tela = u.GetDC(None)
    mem, foto = g.CreateCompatibleDC(dc_tela), g.CreateCompatibleBitmap(dc_tela, pw, ph)
    u.ReleaseDC(None, dc_tela)
    antiga = g.SelectObject(mem, foto)
    fontes = {n: g.CreateFontW(-int(t * un), 0, 0, 0, peso, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
              for n, t, peso in (("hora", 170, 600), ("data", 28, 400), ("tempo", 30, 600), ("texto", 22, 400), ("forte", 30, 700))}
    dados = {"janelas": [], "clima": "", "lembretes": []}
    acabou = threading.Event()

    def atualizar():
        while True:
            try:
                dados.update(buscar())
            except Exception as erro:  # noqa: BLE001 - fica com o que já tinha
                print("Descanso de tela (dados):", erro)
            if acabou.wait(60):
                return
    threading.Thread(target=atualizar, daemon=True).start()

    def desenhar():
        agora = datetime.now()
        alto, baixo, chao, parede, telha, astro = (_cor(c) for c in CEUS[hora_do_ceu(agora)])
        desvio = int(((agora.minute % 9) - 4) * 3 * un)  # anda um tiquinho todo minuto, pra não marcar a tela

        def forma(funcao, cor, *pos):
            pincel = g.CreateSolidBrush(cor)
            velho, pena = g.SelectObject(mem, pincel), g.SelectObject(mem, g.GetStockObject(8))
            funcao(mem, *pos)
            g.SelectObject(mem, velho)
            g.SelectObject(mem, pena)
            g.DeleteObject(pincel)

        def caixa(cor, e, t, d, b):
            pincel = g.CreateSolidBrush(cor)
            u.FillRect(mem, ctypes.byref(W.RECT(int(e), int(t), int(d), int(b))), pincel)
            g.DeleteObject(pincel)

        def mistura(a, b, f):
            return sum(int(((a >> s) & 255) * (1 - f) + ((b >> s) & 255) * f) << s for s in (0, 8, 16))

        def poligono(cor, pontos):
            forma(g.Polygon, cor, (W.POINT * len(pontos))(*[W.POINT(int(x), int(y)) for x, y in pontos]), len(pontos))

        def escrever(texto, fonte, x, y, cor=0xFFFFFF, larg=None):
            velha = g.SelectObject(mem, fontes[fonte])
            g.SetBkMode(mem, 1)
            r = W.RECT(int(x), int(y), int(x + (larg or pw * 0.6)), ph)
            for dx, tinta in ((max(1, int(2 * un)), mistura(alto, 0, 0.5)), (0, cor)):  # sombra leve pra ler em qualquer céu
                g.SetTextColor(mem, tinta)
                u.DrawTextW(mem, texto, -1, ctypes.byref(W.RECT(r.left + dx, r.top + dx, r.right, r.bottom)), 0x8820)
            g.SelectObject(mem, velha)

        faixas = 96
        for n in range(faixas):
            caixa(mistura(alto, baixo, n / faixas), 0, ph * n / faixas, pw, ph * (n + 1) / faixas + 1)
        if hora_do_ceu(agora) == "noite":
            sorteio = random.Random(7)  # sempre as mesmas estrelas
            for n in range(70):
                x, y, t = sorteio.randrange(pw), sorteio.randrange(int(ph * 0.6)), 1 + n % 3
                caixa(mistura(baixo, 0xFFFFFF, 0.35 + 0.2 * (n % 3)), x, y, x + t, y + t)
        raio = int(34 * un)
        ax, ay = int(pw * 0.6), int(ph * 0.12)
        forma(g.Ellipse, astro, ax - raio, ay - raio, ax + raio, ay + raio)
        poligono(chao, [(0, ph)] + [(pw * n / 60, ph * (0.86 - 0.025 * math.sin(n / 60 * 6))) for n in range(61)] + [(pw, ph)])

        lista = dados["janelas"]
        n = max(1, len(lista))
        cols = 2 if n <= 2 else (3 if n <= 6 else 4)
        linhas = -(-n // cols)
        lado = int(min(76 * un, pw * 0.4 / (cols * 1.32 + 0.32)))
        vao = int(lado * 0.32)
        larg, corpo, teto = cols * lado + (cols + 1) * vao, linhas * (lado + vao) + vao + int(lado * 0.8), int(lado * 1.25)
        cx, base = int(pw * 0.94 - larg + desvio), int(ph * 0.9)
        topo = base - corpo
        caixa(telha, cx + larg * 0.78, topo - teto * 0.85, cx + larg * 0.78 + lado * 0.36, topo)
        caixa(parede, cx, topo, cx + larg, base)
        poligono(telha, [(cx - vao, topo + 4), (cx + larg / 2, topo - teto), (cx + larg + vao, topo + 4)])
        px = cx + larg / 2
        caixa(telha, px - lado * 0.25, base - lado * 0.72, px + lado * 0.25, base)
        for i, (_nome, ligado) in enumerate(lista):
            x, y = cx + vao + (i % cols) * (lado + vao), topo + vao + (i // cols) * (lado + vao)
            if ligado:
                h = int(vao * 0.4)
                forma(g.RoundRect, mistura(parede, _cor("FFD23F"), 0.3), x - h, y - h, x + lado + h, y + lado + h, h * 4, h * 4)
            forma(g.RoundRect, _cor("FFD23F") if ligado else _cor("0F1A38"), x, y, x + lado, y + lado, vao, vao)
            grade = parede if ligado else _cor("26345F")
            caixa(grade, x + lado / 2 - 2 * un, y, x + lado / 2 + 2 * un, y + lado)
            caixa(grade, x, y + lado / 2 - 2 * un, x + lado, y + lado / 2 + 2 * un)

        x = int(pw * 0.055) + desvio
        escrever(agora.strftime("%H:%M"), "hora", x - 6 * un, ph * 0.05)
        data = f"{DIAS[agora.weekday()]}, {agora.day} de {MESES[agora.month - 1]}"
        escrever(data[0].upper() + data[1:], "data", x, ph * 0.05 + 215 * un)
        if dados["clima"]:
            escrever(dados["clima"], "tempo", x, ph * 0.05 + 262 * un)
        y = ph * 0.05 + 330 * un
        for item in dados["lembretes"]:
            escrever(item, "texto", x, y, larg=pw * 0.45)
            y += 34 * un
        if lista:
            ligados = sum(1 for _n, v in lista if v)
            escrever(f"{ligados} {'ligado' if ligados == 1 else 'ligados'}" if ligados else "Tudo desligado", "forte", x, ph * 0.9 - 64 * un)
            escrever(f"de {len(lista)} {'aparelho' if len(lista) == 1 else 'aparelhos'}", "texto", x, ph * 0.9 - 24 * un)

    def proc(h, m, wp, lp):
        if m == 0x000F:
            ps = PINTURA()
            d = u.BeginPaint(h, ctypes.byref(ps))
            if tw > pw or th > ph:  # outros monitores ficam escuros
                u.FillRect(d, ctypes.byref(W.RECT(0, 0, tw, th)), g.GetStockObject(4))
            g.BitBlt(d, -x0, -y0, pw, ph, mem, 0, 0, 0x00CC0020)
            u.EndPaint(h, ctypes.byref(ps))
            return 0
        if m == 0x0014:
            return 1
        if m == 0x0020:  # esconde o mouse
            u.SetCursor(None)
            return 1
        return u.DefWindowProcW(h, m, wp, lp)
    guarda = WNDPROC(proc)
    inst = k.GetModuleHandleW(None)
    nome = f"CasaDescanso{time.time_ns()}"
    u.RegisterClassW(ctypes.byref(CLASSE(proc=guarda, inst=inst, nome=nome)))
    janela = None
    try:
        time.sleep(0.8)  # dá tempo de saber quais janelas acender
        desenhar()
        janela = u.CreateWindowExW(0x08000088, nome, "Casa Conectada", 0x80000000, x0, y0, tw, th, None, None, inst, None)
        if not janela:
            raise ctypes.WinError(ctypes.get_last_error())
        toque, inicio = _ultimo_toque(), time.monotonic()
        u.ShowWindow(janela, 4)
        u.SetWindowPos(janela, -1, 0, 0, 0, 0, 0x13)
        u.UpdateWindow(janela)
        if not u.IsWindowVisible(janela):
            raise OSError("o Windows não deixou mostrar")
        _apareceu.set()
        msg, minuto, visto = W.MSG(), None, None
        while True:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            if _ultimo_toque() != toque:
                if time.monotonic() - inicio > 1.5:
                    break
                toque = _ultimo_toque()  # o clique que abriu o "Ver agora" ainda está chegando
            agora = datetime.now()
            novo = (agora.minute, repr(dados))
            if novo != visto:
                if agora.minute != minuto:  # de dia a tela fica acesa; de madrugada o Windows pode apagar
                    minuto = agora.minute
                    k.SetThreadExecutionState(0x80000003 if 6 <= agora.hour < 23 else 0x80000000)
                visto = novo
                desenhar()
                u.InvalidateRect(janela, None, False)
            time.sleep(0.12)
    finally:
        acabou.set()
        k.SetThreadExecutionState(0x80000000)
        if janela:
            u.DestroyWindow(janela)
        u.UnregisterClassW(nome, inst)
        g.SelectObject(mem, antiga)
        for o in [foto] + list(fontes.values()):
            g.DeleteObject(o)
        g.DeleteDC(mem)
