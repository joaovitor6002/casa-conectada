"""Mostra o descanso de tela neste Windows, tira uma foto e confere se ele some no primeiro toque. (Roda também no Python 3.8 portátil.)"""
import ctypes, os, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "servidor"))
import descanso as D
tempo = [0]
buscar = lambda: {"janelas": [("TV do quarto", True), ("TV da sala", False), ("Notebook", True), ("Servidor", True), ("Celular", False)],
                  "clima": "27°  Céu limpo", "lembretes": ["07:00  Prova de cálculo", "18:30  Pagar a internet"]}
threading.Thread(target=D.vigiar, args=(lambda: tempo[0], buscar), daemon=True).start()
time.sleep(0.5)
print("parado há", round(D._parado_ha(), 1), "s; ocupado:", D._ocupado())
u = ctypes.windll.user32
achar = lambda: next((True for t in [u.FindWindowW(None, "Casa Conectada")] if t), False)
ok, msg = D.mostrar_agora()
assert ok, msg
time.sleep(2)
assert achar(), "a janela sumiu sozinha"
try:
    from PIL import ImageGrab
    im = ImageGrab.grab()
    im.save("foto-site-descanso.png")
    assert len(im.convert("RGB").resize((200, 120)).getcolors(24000)) > 60, "a tela não foi desenhada"
except ImportError:
    pass
u.mouse_event(1, 5, 5, 0, 0)
time.sleep(1.5)
assert not achar(), "não sumiu com o toque"
D._parado_ha, D._ocupado = (lambda: 999), (lambda: False)
tempo[0] = 5
time.sleep(8)
assert achar(), "não apareceu sozinho com o computador parado"
u.mouse_event(1, 5, 5, 0, 0)
time.sleep(1)
print("DESCANSO OK", sys.version.split()[0], sys.getwindowsversion()[:3])
