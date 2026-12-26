"""Num Windows de verdade: a janela própria abre, desenha a página, troca o título, fica em tela cheia e fecha;
e a mensagem na tela aparece. Tira fotos pra gente olhar."""
import ctypes, http.server, os, sys, tempfile, threading, time
sys.path[:0] = ["acesso-pc", "servidor"]
import av  # noqa: E402,F401
import agente as ag  # noqa: E402
import avisotela  # noqa: E402
import janela  # noqa: E402
ag.acertar_dpi()


def foto(nome):
    from PIL import ImageGrab
    ImageGrab.grab().save(nome)


print("motor antes:", repr(janela.versao_do_motor()))
if not janela.versao_do_motor() or "--instalar" in sys.argv:
    print("instalou:", janela.instalar_motor(tempfile.gettempdir()), janela.versao_do_motor())
pedidos = []


class T(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        pedidos.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("""<title>Título da página ção</title><body style="background:#142250;color:#fff;font:40px Segoe UI">
<h1>Janela própria</h1><p id=t></p><script>t.textContent=navigator.userAgent;fetch('/viva');
if(!localStorage.a)localStorage.a=1;fetch('/guardou'+localStorage.a)</script>""".encode())

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), T)
threading.Thread(target=srv.serve_forever, daemon=True).start()
falhas = []
janela.registrar = lambda t: (print("registro:", t), falhas.append(t))
janela.identificar_programa()
pasta = os.path.join(tempfile.mkdtemp(), "janela")
url = f"http://127.0.0.1:{srv.server_port}/"
assert janela.abrir("principal", url, "Casa", 1000, 640, pasta, lambda: falhas.append("falhou"))
fim = time.time() + 40
u = ctypes.windll.user32
titulo = ctypes.create_unicode_buffer(200)
while time.time() < fim and not falhas:
    h = janela._abertas.get("principal")
    if h:
        u.GetWindowTextW(ctypes.c_void_p(h), titulo, 200)
    if "/viva" in pedidos and "Título" in titulo.value:
        break
    time.sleep(0.3)
time.sleep(2)
foto("foto-janela.png")
print("pedidos:", pedidos, "titulo:", titulo.value, "icone:", bool(u.SendMessageW(ctypes.c_void_p(h), 0x7F, 1, 0) or janela._icone(48)))
assert "/viva" in pedidos and "Título da página ção" == titulo.value and not falhas, falhas
janela.abrir("principal", url, "Casa", 1000, 640, pasta, lambda: None)
janela.abrir("outra", url, "Outra", 700, 500, pasta, lambda: falhas.append("falhou 2"))
time.sleep(6)
assert len(janela._abertas) == 2 and not falhas, (janela._abertas, falhas)
print("mensagem:", avisotela.mostrar("O jantar está pronto! Desce que a pizza chegou 🍕", "jotav", 4))
time.sleep(1.2)
foto("foto-mensagem.png")
ok, motivo = avisotela.mostrar("Segunda mensagem, bem mais comprida, pra ver se quebra a linha direito sem cortar nenhuma palavra no meio do caminho.", "", 3)
print("segunda:", ok, motivo)
assert ok
time.sleep(1)
foto("foto-mensagem2.png")
janela.fechar_todas(8)
time.sleep(1)
assert not janela._abertas and not falhas, (janela._abertas, falhas)
print("JANELA OK")
