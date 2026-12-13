"""Conecta no programa em modo serviço (como sistema) pelo app de acessar, bloqueia o Windows e confere que a imagem
continua chegando (tela de bloqueio). Tira fotos pra conferir. Uso: python teste-servico-conexao.py <id> <senha> <pasta>"""
import json
import os
import subprocess
import sys
import time
from playwright.sync_api import sync_playwright

ID, SENHA, PASTA = sys.argv[1], sys.argv[2], sys.argv[3]
srv = subprocess.Popen([sys.executable, "-m", "http.server", "8099", "--bind", "127.0.0.1"], cwd=os.path.join("docs", "acesso"))
time.sleep(2)
resultado = {}
try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 800})
        erros = []
        pg.on("pageerror", lambda e: erros.append(str(e)[:200]))
        pg.goto("http://127.0.0.1:8099/")
        time.sleep(3)
        pg.fill("#campoId", ID)
        pg.click("#mostrarSenha")
        pg.fill("#campoSenha", SENHA)
        pg.click("#btnConectar")
        for i in range(40):
            time.sleep(1)
            if pg.evaluate("S.liberado && document.getElementById('video').videoWidth > 320"):
                break
        resultado["conectou"] = pg.evaluate("S.liberado")
        resultado["tamanho"] = pg.evaluate("document.getElementById('video').videoWidth + 'x' + document.getElementById('video').videoHeight")
        resultado["recursos"] = pg.evaluate("S.recursos")
        time.sleep(3)
        pg.screenshot(path=os.path.join(PASTA, "teste-servico-1-normal.png"))
        quadros = lambda: pg.evaluate("""(async () => { let n = 0; (await S.pc.getStats()).forEach(s => { if (s.type === 'inbound-rtp' && s.kind === 'video') n = s.framesDecoded; }); return n; })()""")
        antes = quadros()
        subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"])
        time.sleep(8)
        pg.screenshot(path=os.path.join(PASTA, "teste-servico-2-bloqueado.png"))
        depois = quadros()
        resultado["quadros_com_bloqueio"] = depois - antes
        pg.mouse.click(640, 400)
        time.sleep(3)
        pg.evaluate("eventos([{t: 'atalho', nome: 'ctrl_alt_del'}])")
        time.sleep(5)
        pg.screenshot(path=os.path.join(PASTA, "teste-servico-3-ctrl-alt-del.png"))
        resultado["erros"] = erros
        b.close()
finally:
    srv.terminate()
print(json.dumps(resultado, ensure_ascii=False))
