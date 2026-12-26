"""Abre o site de verdade em cada navegador (Chrome, Firefox e Safari/WebKit; computador, iPhone, Android e tablet),
passa por todas as telas e reclama de erro de JavaScript, tela que vaza pro lado ou função que não responde.
Uso: teste-site.py PYTHON_DO_SERVIDOR navegador[,navegador] [--tela]   (--tela: também vê a tela deste computador pelo site)"""
import json, os, subprocess, sys, tempfile, time
import urllib.request as u
from pathlib import Path
from playwright.sync_api import sync_playwright
from werkzeug.security import generate_password_hash

raiz = Path(__file__).resolve().parent.parent
python, navegadores, com_tela = sys.argv[1], sys.argv[2].split(","), "--tela" in sys.argv
porta = 5000 if com_tela else 5088
dados = Path(tempfile.mkdtemp())
hash_ = generate_password_hash("abc12345", method="pbkdf2:sha256:1000")
(dados / "usuarios.json").write_text(json.dumps({"teste": {"hash": hash_, "papel": "admin"}, **{"codigo-" + n: {"hash": hash_, "papel": "usuario"} for n in navegadores}}))
(dados / "dispositivos.json").write_text(json.dumps([
    {"id": "a1", "nome": "TV do quarto", "ip": "192.0.2.8", "tipo": "tv"}, {"id": "a2", "nome": "TV da sala com nome comprido", "ip": "192.0.2.9", "tipo": "tv"},
    {"id": "a3", "nome": "Notebook", "ip": "192.0.2.5", "tipo": "notebook", "agente": "casa", "so": "windows"}, {"id": "a4", "nome": "Celular", "ip": "192.0.2.3", "tipo": "celular"}]))
(dados / "acesso_remoto.json").write_text('{"sem_pedir": true}')
pasta = Path(os.environ.get("CASA_PASTA_SERVIDOR", raiz / "servidor"))
if com_tela:
    comando = [python, "-X", "utf8", "servidor.py"]
else:
    comando = [python, "-X", "utf8", "-c", f"import sys;sys.path.insert(0,{str(pasta)!r});import servidor as S;S.app.run(port={porta},threaded=True)"]
log = open("servidor.log", "w", encoding="utf-8")
srv = subprocess.Popen(comando, cwd=pasta, env=dict(os.environ, CASA_DADOS=str(dados), PYTHONUNBUFFERED="1"), stdout=log, stderr=subprocess.STDOUT)
base, erros = f"http://127.0.0.1:{porta}", []
try:
    for _ in range(90):
        try:
            u.urlopen(base + "/status", timeout=2).read()
            break
        except OSError:
            time.sleep(0.5)
    r = u.urlopen(u.Request(base + "/api/login", json.dumps({"usuario": "teste", "senha": "abc12345"}).encode(), {"Content-Type": "application/json"}))
    token = json.loads(r.read())["token"]
    with sync_playwright() as p:
        for nav in navegadores:
            motor, canal = (p.chromium, nav) if nav in ("chrome", "msedge") else (getattr(p, nav), None)
            b = motor.launch(channel=canal) if canal else motor.launch()
            perfis = [("pc", dict(viewport={"width": 1366, "height": 768})), ("tablet", dict(viewport={"width": 820, "height": 1180}, has_touch=True))]
            if nav == "webkit":
                perfis += [("iphone", p.devices["iPhone 13"]), ("iphone-se", p.devices["iPhone SE"])]
            elif nav != "firefox":
                perfis += [("android", p.devices["Pixel 7"]), ("android-pequeno", dict(p.devices["Pixel 5"], viewport={"width": 360, "height": 640}))]
            for nome, perfil in perfis:
                quem = f"{nav}/{nome}"
                g = b.new_context(**perfil).new_page()
                g.on("pageerror", lambda e, q=quem: erros.append(f"{q}: {e}"))
                g.add_init_script("sessionStorage.setItem('token',%s)" % json.dumps(token))
                g.goto(base)
                g.wait_for_function("typeof mostrarAba==='function' && !document.getElementById('telaApp').classList.contains('escondido')", timeout=20000)
                g.wait_for_timeout(1200)
                g.evaluate("(()=>{const t=document.getElementById('tour');if(t)t.remove()})()")
                for aba in g.evaluate("Object.keys(SECOES)"):
                    g.evaluate("a=>mostrarAba(a)", aba)
                    g.wait_for_timeout(250)
                    sobra = g.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
                    if sobra > 1:
                        erros.append(f"{quem}: {aba} vaza {sobra}px pro lado")
                g.evaluate("mostrarAba('compras')")
                g.fill("#campoCompra", "leite, pão")
                g.press("#campoCompra", "Enter")
                g.wait_for_selector(".compra", timeout=8000)
                g.click(".compra >> nth=0")
                g.wait_for_selector(".compra.feito", timeout=8000)
                g.click("#btnLimparCompras")
                g.wait_for_timeout(400)
                g.evaluate("mostrarAba('assistente')")
                g.fill("#lemTexto", "Prova de cálculo")
                g.click("#lemAtalhos button >> nth=2")
                g.select_option("#lemTodos", "1")
                g.click("#formLembrete button[type=submit]")
                g.wait_for_selector(".lembrete", timeout=8000)
                g.evaluate("mostrarAba('visitas')")
                g.wait_for_timeout(300)
                g.fill("#visNome", "Pedro")
                g.check("#visTvs input >> nth=0")
                g.click("#formVisita button[type=submit]")
                g.wait_for_selector("#listaVisitas .qr svg", timeout=8000)
                g.screenshot(path=f"foto-site-{nav}-{nome}-visitas.png", full_page=True)
                caminho = g.evaluate("api('/api/visitas').then(d=>d.itens[0].caminho)")
                v = g.context.new_page()
                v.on("pageerror", lambda e, q=quem: erros.append(f"{q}: visita: {e}"))
                v.goto(base + caminho)
                v.wait_for_selector("#tvs button", timeout=8000)
                if v.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") > 1:
                    erros.append(f"{quem}: a tela da visita vaza pro lado")
                v.screenshot(path=f"foto-site-{nav}-{nome}-visita.png")
                v.close()
                g.evaluate("api('/api/visitas').then(d=>Promise.all(d.itens.map(i=>api('/api/visitas/'+i.id,{method:'DELETE'}))))")
                g.evaluate("mostrarAba('dispositivos')")
                g.wait_for_timeout(500)
                if g.locator("#casaDesenho .jan").count() < 4:
                    erros.append(f"{quem}: a casa não desenhou as janelas")
                g.click("#btnBusca")
                g.fill("#campoPaleta", "compras")
                g.wait_for_timeout(200)
                if "Lista de compras" not in g.inner_text("#paleta"):
                    erros.append(f"{quem}: a busca não achou a lista de compras")
                g.keyboard.press("Escape")
                g.screenshot(path=f"foto-site-{nav}-{nome}.png")
                g.evaluate("abrirPainel()")
                g.wait_for_timeout(700)
                g.screenshot(path=f"foto-site-{nav}-{nome}-painel.png")
                g.evaluate("fecharPainel()")
                g.context.close()
                print(quem, "ok" if not any(e.startswith(quem) for e in erros) else "COM ERRO", flush=True)
            # código de 6 dígitos: liga pela tela, sai e entra de novo com ele
            import base64, hashlib, hmac, struct
            def codigo(chave, mais=0):
                h = hmac.new(base64.b32decode(chave.replace(" ", "")), struct.pack(">Q", int(time.time() // 30) + mais), hashlib.sha1).digest()
                return "%06d" % ((struct.unpack(">I", h[h[-1] & 15:(h[-1] & 15) + 4])[0] & 0x7FFFFFFF) % 10**6)
            g = b.new_page(viewport={"width": 390, "height": 844})
            g.on("pageerror", lambda e: erros.append(f"{nav}: código: {e}"))
            g.goto(base)
            g.fill("#campoUsuario", "codigo-" + nav)
            g.fill("#campoSenha", "abc12345")
            g.click("#btnEntrar")
            g.wait_for_selector("#telaApp:not(.escondido)", timeout=10000)
            g.wait_for_timeout(800)
            g.evaluate("fecharTour()")
            g.evaluate("mostrarAba('conta')")
            g.wait_for_timeout(500)
            g.fill("#codigoCampoSenha", "abc12345")
            g.click("#btnCodigoLigar")
            g.wait_for_selector("#codigoQr svg", timeout=8000)
            chave = g.inner_text("#codigoChave")
            g.locator("#codigoQr").screenshot(path=f"foto-site-{nav}-qr.png")
            g.fill("#codigoTeste", codigo(chave, -1))
            g.click("#btnCodigoConfirmar")
            g.wait_for_selector("#codigoReservas:not(.escondido)", timeout=8000)
            g.evaluate("sair()")
            g.fill("#campoUsuario", "codigo-" + nav)
            g.fill("#campoSenha", "abc12345")
            g.click("#btnEntrar")
            g.wait_for_selector("#passoCodigo:not(.escondido)", timeout=8000)
            g.screenshot(path=f"foto-site-{nav}-login-codigo.png")
            g.fill("#campoCodigo", codigo(chave, 1))
            g.wait_for_selector("#telaApp:not(.escondido)", timeout=8000)
            g.evaluate("postar('/api/eu/codigo',{acao:'desligar',senha:'abc12345'})")
            g.wait_for_timeout(500)
            g.close()
            print(nav, "código no login ok", flush=True)
            if com_tela:
                g = b.new_page(viewport={"width": 1366, "height": 768})
                g.add_init_script("sessionStorage.setItem('token',%s)" % json.dumps(token))
                g.goto(base)
                g.wait_for_timeout(2500)
                g.evaluate("(()=>{const t=document.getElementById('tour');if(t)t.remove()})()")
                alvo = None
                for _ in range(60):
                    lista = json.loads(u.urlopen(u.Request(base + "/api/remoto/aparelhos", headers={"Authorization": "Bearer " + token})).read())["aparelhos"]
                    alvo = next((a for a in lista if a["via"] == "agente" and a["online"]), None)
                    if alvo:
                        break
                    time.sleep(1)
                assert alvo, f"este computador não apareceu no Acesso remoto: {lista}"
                g.evaluate("a=>abrirAcessoRemoto(a)", alvo)
                largura = 0
                for _ in range(90):
                    largura = g.evaluate("Math.max(0,...[...document.querySelectorAll('#janelaTV video')].map(v=>v.videoWidth),...[...document.querySelectorAll('#janelaTV canvas')].filter(c=>c.offsetWidth).map(c=>c.width))")
                    if largura > 300:
                        break
                    time.sleep(1)
                g.wait_for_timeout(1500)
                g.screenshot(path=f"foto-site-{nav}-tela.png")
                print("ver a tela pelo site:", largura, g.evaluate("document.getElementById('janelaTV').innerText.slice(-200)"), flush=True)
                if largura <= 300:
                    erros.append(f"{nav}: a imagem da tela não chegou")
            b.close()
finally:
    srv.kill()
    log.close()
    print("".join(open("servidor.log", encoding="utf-8", errors="replace").readlines()[-25:]))
print("\n".join(erros) or "SITE OK")
sys.exit(1 if erros else 0)
