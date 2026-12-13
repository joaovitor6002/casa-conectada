"""Casa Conectada Acesso: o nosso AnyDesk (lado do computador que vai ser acessado).

- O computador ganha um ID de 9 números e fica esperando no "ponto de encontro" (servidor PeerJS gratuito).
- Quem quer acessar abre o app (https://joaovitor6002.github.io/casa-conectada/acesso/), digita o ID e,
  se souber, a senha. O vídeo e os comandos vão DIRETO entre os dois aparelhos (WebRTC, criptografado).
- Sem senha (ou senha errada), o computador pergunta na tela se pode. Com alguém acessando, aparece uma
  barra no topo com o botão Encerrar.

Precisa: pip install aiortc   (traz o PyAV junto)
"""
import asyncio
import concurrent.futures
import fractions
import hashlib
import hmac
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AQUI = os.path.dirname(os.path.abspath(__file__))
for _p in (AQUI, os.path.join(AQUI, "..", "servidor")):
    if os.path.isfile(os.path.join(_p, "agente.py")) and _p not in sys.path:
        sys.path.insert(0, _p)
import agente as ag  # noqa: E402  (tela, mouse, teclado, área de transferência, WebSocket)

import av  # noqa: E402
from aiortc import (RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCRtpSender,  # noqa: E402
                    RTCSessionDescription, VideoStreamTrack)
from aiortc.codecs import h264 as _h264  # noqa: E402

VERSAO = "2.0"
NOME_APP = "Casa Conectada Acesso"
SINAL_PADRAO = os.environ.get("CASA_SINAL", "https://0.peerjs.com")
APP_CONTROLAR = "https://joaovitor6002.github.io/casa-conectada/acesso/"
PREFIXO = "cc-"
ICE = [RTCIceServer(urls=["stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478"])]
QUALIDADES = {"fluida": 960, "rapida": 1280, "normal": 1600, "alta": 2560}
PERMISSOES_PADRAO = {"controle": True, "area": True, "arquivos": True, "bloquear": False}
PORTA_UI = int(os.environ.get("CASA_ACESSO_PORTA_UI", "47821"))
BASE_UI = os.path.join(getattr(sys, "_MEIPASS", AQUI), "ui")


# ---------------------------------------------------------------- vídeo: x264 rápido e com mais qualidade ----------
_h264.MAX_BITRATE = 12_000_000
_h264.DEFAULT_BITRATE = 3_000_000


def _codificar_rapido(self, frame, force_keyframe):
    """Igual ao do aiortc, mas com o x264 no modo mais rápido (pra tela não atrasar) e sem limite de 720p."""
    if self.codec and (frame.width != self.codec.width or frame.height != self.codec.height
                       or abs(self.target_bitrate - self.codec.bit_rate) / self.codec.bit_rate > 0.1):
        self.reset()
    frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
    if self.codec is None:
        self.codec = av.CodecContext.create("libx264", "w")
        self.codec.width, self.codec.height = frame.width, frame.height
        self.codec.bit_rate = self.target_bitrate
        self.codec.pix_fmt = "yuv420p"
        self.codec.framerate = fractions.Fraction(_h264.MAX_FRAME_RATE, 1)
        self.codec.time_base = fractions.Fraction(1, _h264.MAX_FRAME_RATE)
        self.codec.options = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline"}
    dados = b"".join(bytes(p) for p in self.codec.encode(frame))
    if dados:
        yield from self._split_bitstream(dados)


_h264.H264Encoder._encode_frame = _codificar_rapido


# ---------------------------------------------------------------- configuração ----------
def pasta_config():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    p = os.path.join(base, "CasaConectadaAcesso")
    os.makedirs(p, exist_ok=True)
    return p


def ler_config():
    arq = os.path.join(pasta_config(), "config.json")
    try:
        with open(arq, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not str(cfg.get("id", "")).isdigit() or len(str(cfg.get("id"))) != 9:
        cfg["id"] = str(100_000_000 + secrets.randbelow(900_000_000))
    cfg.setdefault("nome", socket.gethostname())
    cfg.setdefault("chave", "")  # derivada da senha (a senha mesmo não fica salva)
    cfg.setdefault("iniciar_windows", False)
    cfg.setdefault("ao_fechar", "bandeja")
    cfg.setdefault("qualidade", "normal")
    cfg.setdefault("qps", 30)
    cfg.setdefault("espera", 30)
    perms = cfg.get("permissoes") if isinstance(cfg.get("permissoes"), dict) else {}
    cfg["permissoes"] = {k: bool(perms.get(k, padrao)) for k, padrao in PERMISSOES_PADRAO.items()}
    if not isinstance(cfg.get("catalogo"), list):
        cfg["catalogo"] = []
    salvar_config(cfg)
    return cfg


def salvar_config(cfg):
    arq = os.path.join(pasta_config(), "config.json")
    with open(arq + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(arq + ".tmp", arq)


def derivar_chave(senha, id_):
    """A mesma conta é feita no app de controlar: a senha nunca passa pela internet."""
    return hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), ("casaconectada:" + id_).encode(), 100_000).hex()


def id_bonito(id_):
    return f"{id_[:3]} {id_[3:6]} {id_[6:]}"


# ---------------------------------------------------------------- ponto de encontro (PeerJS) ----------
class PontoDeEncontro:
    """Fica ligado no servidor PeerJS com o ID deste computador e entrega as mensagens."""

    def __init__(self, id_peer, ao_receber, ao_estado):
        self.id = id_peer
        self.ao_receber, self.ao_estado = ao_receber, ao_estado
        self.ws = None
        self.parar = threading.Event()

    def rodar(self):
        espera = 2
        while not self.parar.is_set():
            try:
                self._uma_vez()
                espera = 2
            except Exception as e:
                self.ao_estado("sem_internet", str(e)[:120])
            self.ws = None
            self.parar.wait(espera)
            espera = min(30, espera * 2)

    def _uma_vez(self):
        caminho = f"/peerjs?key=peerjs&id={self.id}&token={secrets.token_hex(6)}&version=1.5.4"
        url = SINAL_PADRAO.replace("wss://", "https://").replace("ws://", "http://")
        self.ws = ws = ag.conectar_ws(url, caminho)
        ws.sock.settimeout(None)  # o PeerJS fica calado quando não tem pedido: silêncio não é queda
        vivo = threading.Event()

        def batimento():
            while not vivo.wait(5):
                try:
                    ws.enviar_json({"type": "HEARTBEAT"})
                except (OSError, ConnectionError):
                    ws.fechar()  # caiu de verdade: solta a leitura pra reconectar
                    break
        threading.Thread(target=batimento, daemon=True).start()
        try:
            while True:
                _op, dados = ws.receber()
                try:
                    msg = json.loads(dados)
                except ValueError:
                    continue
                t = msg.get("type")
                if t == "OPEN":
                    self.ao_estado("pronto", "")
                elif t == "ID-TAKEN":
                    self.ao_estado("id_ocupado", "")
                    raise ConnectionError("ID ocupado")
                elif t == "ERROR":
                    raise ConnectionError(str(msg.get("payload", {}).get("msg", "erro no ponto de encontro")))
                elif t in ("OFFER", "ANSWER", "CANDIDATE", "LEAVE", "EXPIRE"):
                    self.ao_receber(msg)
        finally:
            vivo.set()
            ws.fechar()

    def enviar(self, tipo, destino, payload):
        ws = self.ws
        if ws is None:
            return False
        try:
            ws.enviar_json({"type": tipo, "payload": payload, "dst": destino})
            return True
        except (OSError, ConnectionError):
            return False


# ---------------------------------------------------------------- o vídeo da tela ----------
class TelaTrack(VideoStreamTrack):
    """Antes de liberar o acesso, manda só uma imagem preta pequena; depois, a tela de verdade."""

    def __init__(self, sessao):
        super().__init__()
        self.s = sessao
        self.inicio = None
        self.ultimo = 0.0
        self.preto = None

    async def recv(self):
        s = self.s
        espera = 1.0 / max(5, s.qps) if s.liberado else 0.5
        agora = time.monotonic()
        if self.inicio is None:
            self.inicio = agora
        falta = self.ultimo + espera - agora
        if falta > 0:
            await asyncio.sleep(falta)
        self.ultimo = time.monotonic()
        pts = int((self.ultimo - self.inicio) * 90000)
        quadro = None
        if s.liberado:
            try:
                quadro = await asyncio.get_running_loop().run_in_executor(s.captura, s.capturar)
            except Exception as e:  # tela de bloqueio, etc.: manda preto e avisa uma vez
                s.avisar_erro(str(e))
        if quadro is None:
            if self.preto is None:
                self.preto = av.VideoFrame(320, 180, "yuv420p")
                for p in self.preto.planes:
                    p.update(bytes([0 if p is self.preto.planes[0] else 128]) * p.buffer_size)
            quadro = self.preto
        quadro.pts = pts
        quadro.time_base = fractions.Fraction(1, 90000)
        return quadro


class SessaoRemota:
    def __init__(self, app, origem, oferta):
        self.app, self.origem, self.oferta = app, origem, oferta
        self.sid = str(oferta.get("sessao", ""))[:32]
        self.quem = str(oferta.get("nome", "Alguém"))[:40] or "Alguém"
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=ICE))
        self.canal = None
        self.liberado = False
        self.como = ""
        self.nonce = secrets.token_hex(16)
        self.erros_senha = 0
        self.qps = int(app.cfg.get("qps", 30))
        self.maximo = QUALIDADES.get(app.cfg.get("qualidade"), QUALIDADES["normal"])
        self.perm = dict(app.cfg["permissoes"])
        self.monitor = 0
        self.tela = None
        self.entrada = None
        self.trava_tela = threading.Lock()
        self.captura = concurrent.futures.ThreadPoolExecutor(max_workers=1)  # a tela do Windows sempre lida pela mesma thread
        self.arquivos = {}
        self.encerrada = False
        self.aviso_erro = ""
        self.inicio = time.time()
        self.chat = []
        self.chat_novas = 0
        self.cancelar_pergunta = threading.Event()
        self.perguntando = False  # entrou com a senha enquanto a pergunta estava na tela

    # --- captura (roda sempre na mesma thread)
    def capturar(self):
        with self.trava_tela:
            if self.tela is None:
                classe = ag.TelaTeste if ag.modo_teste() or ag.TelaReal is None else ag.TelaReal
                self.tela = classe(self.monitor)
                self.entrada = (ag.EntradaTeste if ag.modo_teste() or ag.EntradaReal is None else ag.EntradaReal)(self.tela)
            tela = self.tela
            bruto = tela.capturar()
            ow, oh = ag.tamanho_saida(tela.w, tela.h, self.maximo)
            return ag.quadro_de_bgra(av, bruto, tela.w, tela.h, ow, oh)

    def trocar_monitor(self, n):
        with self.trava_tela:
            if self.tela:
                self.tela.fechar()
            self.tela, self.monitor = None, int(n)

    def avisar_erro(self, texto):
        if texto != self.aviso_erro:
            self.aviso_erro = texto
            self.mandar({"t": "aviso", "texto": "O computador não deixou ler a tela: " + texto})

    # --- WebRTC
    async def comecar(self):
        pc = self.pc

        @pc.on("datachannel")
        def ao_canal(canal):
            self.canal = canal

            @canal.on("message")
            def ao_msg(msg):
                asyncio.ensure_future(self.mensagem(msg))
            self.mandar({"t": "oi", "nonce": self.nonce, "nome": self.app.cfg["nome"],
                         "so": "windows" if sys.platform == "win32" else sys.platform,
                         "pede_senha": bool(self.app.cfg.get("chave")), "monitores": ag.listar_monitores(), "versao": VERSAO})

        @pc.on("connectionstatechange")
        async def ao_estado():
            if pc.connectionState in ("failed", "closed"):
                await self.encerrar("a conexão caiu")

        await pc.setRemoteDescription(RTCSessionDescription(sdp=self.oferta["sdp"], type="offer"))
        h264 = [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/H264"]
        for t in pc.getTransceivers():
            if t.kind == "video":
                t.sender.replaceTrack(TelaTrack(self))
                t.direction = "sendonly"
                if h264:
                    try:
                        t.setCodecPreferences(h264 + [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/rtx"])
                    except Exception:
                        pass
        t0 = time.time()
        resposta = await pc.createAnswer()
        await pc.setLocalDescription(resposta)
        ok = self.app.sinal.enviar("ANSWER", self.origem, {"sdp": {"type": "answer", "sdp": pc.localDescription.sdp},
                                                           "type": "media", "connectionId": self.oferta.get("conexao") or ("mc_" + self.sid),
                                                           "browser": "casaconectada"})
        self.app.registrar(f"Resposta pra {self.quem} {'enviada' if ok else 'NÃO enviada'} ({time.time() - t0:.1f} s)", so_arquivo=True)
        asyncio.get_running_loop().call_later(60, lambda: asyncio.ensure_future(self._sem_resposta()))

    async def _sem_resposta(self):
        if not self.liberado and not self.encerrada and self.canal is None:
            await self.encerrar("não conectou")

    def mandar(self, obj):
        c = self.canal
        if c is not None and c.readyState == "open":
            try:
                c.send(json.dumps(obj, ensure_ascii=False))
            except Exception:
                pass

    def permitir(self, chave, valor):
        if chave in PERMISSOES_PADRAO:
            self.perm[chave] = bool(valor)
            self.mandar({"t": "permissoes", "p": self.perm})

    def eventos_permitidos(self, lista):
        saida = []
        for e in lista[:80]:
            if not isinstance(e, dict):
                continue
            if e.get("t") == "atalho" and e.get("nome") == "bloquear":
                if self.perm.get("bloquear"):
                    saida.append(e)
            elif self.perm.get("controle"):
                saida.append(e)
        return saida

    async def mensagem(self, msg):
        if isinstance(msg, (bytes, bytearray)):
            if self.liberado and self.perm.get("arquivos") and len(msg) > 8:
                f = self.arquivos.get(bytes(msg[:8]).hex())
                if f:
                    f[0].write(msg[8:])
            return
        try:
            m = json.loads(msg)
        except ValueError:
            return
        t = m.get("t")
        if t == "entrar":
            await self.entrar(m)
            return
        if not self.liberado:
            return
        if t == "eventos":
            lista = self.eventos_permitidos(m.get("eventos") or [])
            if lista and self.entrada is not None:
                sessao_fake = ag.SessaoTela.__new__(ag.SessaoTela)
                sessao_fake.entrada = self.entrada
                ag.SessaoTela.eventos(sessao_fake, lista)
        elif t == "monitor":
            self.trocar_monitor(m.get("n", 0))
        elif t == "qualidade":
            self.maximo = QUALIDADES.get(m.get("q"), self.maximo)
            self.qps = max(5, min(60, int(m.get("qps", self.qps))))
        elif t == "copiar":
            if self.perm.get("area"):
                self.mandar({"t": "area", "texto": ag.ler_area()[:100000]})
            else:
                self.mandar({"t": "negado", "texto": "O dono do computador não liberou copiar e colar."})
        elif t == "colar":
            ok = bool(self.perm.get("area")) and ag.escrever_area(str(m.get("texto", ""))[:100000])
            if ok and m.get("e_colar") and self.entrada is not None and self.perm.get("controle"):
                self.entrada.atalho("ctrl_v")
            self.mandar({"t": "colado", "ok": ok, "e_colar": bool(m.get("e_colar"))})
        elif t == "arquivo":
            if not self.perm.get("arquivos"):
                self.mandar({"t": "arquivo_ok", "id": m.get("id"), "ok": False, "caminho": "", "motivo": "não liberado"})
                return
            fid = str(m.get("id", ""))[:16]
            caminho = os.path.join(ag.pasta_downloads(), ag.nome_seguro(m.get("nome", "arquivo")))
            base, ext = os.path.splitext(caminho)
            n = 1
            while os.path.exists(caminho):
                caminho = f"{base} ({n}){ext}"
                n += 1
            self.arquivos[fid] = (open(caminho, "wb"), caminho)
        elif t == "arquivo_fim":
            fid = str(m.get("id", ""))[:16]
            f = self.arquivos.pop(fid, None)
            if f:
                f[0].close()
                self.app.historia(f"{self.quem} mandou o arquivo {os.path.basename(f[1])}")
            self.mandar({"t": "arquivo_ok", "id": fid, "ok": bool(f), "caminho": f[1] if f else ""})
        elif t == "chat":
            texto = str(m.get("texto", "")).strip()[:2000]
            if texto:
                self.chat.append({"eu": False, "texto": texto, "quando": time.strftime("%H:%M")})
                self.chat_novas += 1
                self.app.chegou_chat(self, texto)
        elif t == "sair":
            await self.encerrar("quem acessava saiu")

    def enviar_chat(self, texto):
        texto = str(texto).strip()[:2000]
        if texto:
            self.chat.append({"eu": True, "texto": texto, "quando": time.strftime("%H:%M")})
            self.mandar({"t": "chat", "texto": texto, "nome": self.app.cfg["nome"]})

    async def entrar(self, m):
        if self.liberado:
            self.mandar({"t": "liberado", "permissoes": self.perm})
            return
        chave = self.app.cfg.get("chave", "")
        prova = str(m.get("prova", ""))
        if chave and prova:
            certa = hmac.new(bytes.fromhex(chave), self.nonce.encode(), hashlib.sha256).hexdigest()
            if hmac.compare_digest(certa, prova):
                self.cancelar_pergunta.set()
                self.liberar("com a senha")
                return
            self.erros_senha += 1
            self.app.historia(f"Senha errada de {self.quem}")
            if self.erros_senha >= 3:
                self.mandar({"t": "recusado", "motivo": "Senha errada 3 vezes."})
                await self.encerrar("senha errada")
                return
            await asyncio.sleep(1.5 * self.erros_senha)  # devagar pra ninguém ficar chutando
            self.nonce = secrets.token_hex(16)
            self.mandar({"t": "senha_errada", "nonce": self.nonce})
            return
        self.mandar({"t": "esperando", "texto": "Esperando aceitarem no computador..."})
        if self.perguntando:
            return
        self.perguntando = True
        aceitou, perms = await asyncio.get_running_loop().run_in_executor(None, self.app.perguntar, self.quem, self.cancelar_pergunta)
        self.perguntando = False
        if self.encerrada or self.liberado:  # (se já entrou com a senha, a pergunta só some)
            return
        if aceitou:
            if isinstance(perms, dict):
                self.perm.update({k: bool(v) for k, v in perms.items() if k in PERMISSOES_PADRAO})
            self.liberar("aceito na tela")
        else:
            self.app.historia(f"Recusou o pedido de {self.quem}")
            self.mandar({"t": "recusado", "motivo": "Não aceitaram no computador."})
            await asyncio.sleep(0.5)
            await self.encerrar("recusado")

    def liberar(self, como):
        self.liberado = True
        self.como = como
        self.inicio = time.time()
        self.mandar({"t": "liberado", "monitores": ag.listar_monitores(), "permissoes": self.perm,
                     "qualidade": self.app.cfg.get("qualidade")})
        self.app.historia(f"{self.quem} entrou ({como})")
        self.app.sessao_mudou()

    async def encerrar(self, motivo):
        if self.encerrada:
            return
        self.encerrada = True
        self.mandar({"t": "fim", "motivo": motivo})
        try:
            if self.entrada is not None:
                self.entrada.soltar_tudo()
        except Exception:
            pass
        with self.trava_tela:
            if self.tela:
                self.tela.fechar()
                self.tela = None
        self.captura.shutdown(wait=False)
        for f, _c in self.arquivos.values():
            try:
                f.close()
            except OSError:
                pass
        try:
            await self.pc.close()
        except Exception:
            pass
        if self.liberado:
            minutos = int((time.time() - self.inicio) // 60)
            self.app.historia(f"{self.quem} saiu depois de {minutos} min ({motivo})")
        self.app.sessoes.pop(self.origem, None)
        self.app.sessao_mudou()


# ---------------------------------------------------------------- o programa ----------
def caminho_ui(nome):
    return os.path.join(BASE_UI, nome)


def achar_edge():
    for var, resto in (("ProgramFiles(x86)", r"Microsoft\Edge\Application\msedge.exe"),
                       ("ProgramFiles", r"Microsoft\Edge\Application\msedge.exe"),
                       ("LocalAppData", r"Microsoft\Edge\Application\msedge.exe")):
        base = os.environ.get(var)
        if base and os.path.isfile(os.path.join(base, resto)):
            return os.path.join(base, resto)
    return ""


def abrir_janela_app(url, largura=1120, altura=740):
    """Abre a página como um aplicativo (janela do Edge sem barra de endereço). Sem Edge, no navegador padrão."""
    edge = achar_edge() if sys.platform == "win32" else ""
    if edge:
        try:
            subprocess.Popen([edge, f"--app={url}", f"--window-size={largura},{altura}",
                              "--user-data-dir=" + os.path.join(pasta_config(), "janela"),
                              "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                             creationflags=0x08000000)
            return
        except OSError:
            pass
    webbrowser.open(url)


def definir_iniciar_windows(ligar):
    if sys.platform != "win32":
        return
    import winreg
    chave = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
    try:
        if ligar:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --segundo-plano'
            else:
                cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}" --segundo-plano'
            winreg.SetValueEx(chave, "CasaConectadaAcesso", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(chave, "CasaConectadaAcesso")
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(chave)


class Programa:
    def __init__(self):
        self.cfg = ler_config()
        self.estado = "conectando"
        self.detalhe = ""
        self.sessoes = {}
        self.token_ui = secrets.token_urlsafe(24)
        self.ultima_visita_ui = 0.0
        self.nativo = None
        self.arq_hist = os.path.join(pasta_config(), "historico.json")
        try:
            with open(self.arq_hist, encoding="utf-8") as f:
                self.hist = json.load(f)
        except (OSError, ValueError):
            self.hist = []
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.sinal = PontoDeEncontro(PREFIXO + self.cfg["id"], self.receber, self.mudou_estado)

    def iniciar(self):
        threading.Thread(target=self.sinal.rodar, daemon=True).start()

    def registrar(self, texto, so_arquivo=False):
        linha = time.strftime("%d/%m %H:%M:%S ") + texto
        try:
            with open(os.path.join(pasta_config(), "acesso.log"), "a", encoding="utf-8") as f:
                f.write(linha + "\n")
        except OSError:
            pass
        print(linha, flush=True)

    def historia(self, texto):
        """Fica no Histórico da janela (e no registro)."""
        self.registrar(texto)
        self.hist.append({"quando": time.strftime("%d/%m %H:%M"), "texto": texto})
        self.hist = self.hist[-200:]
        try:
            with open(self.arq_hist, "w", encoding="utf-8") as f:
                json.dump(self.hist, f, ensure_ascii=False)
        except OSError:
            pass

    def mudou_estado(self, estado, detalhe):
        if estado != self.estado and estado == "pronto":
            self.registrar("Pronto no ponto de encontro: já dá pra acessar pelo ID.")
        self.estado, self.detalhe = estado, detalhe

    def receber(self, msg):
        """O PeerJS só repassa mensagens no formato da biblioteca dele (senão derruba quem mandou):
        nossos dados vão no 'metadata' e a sessão no 'connectionId'."""
        t, origem, p = msg.get("type"), msg.get("src", ""), msg.get("payload") or {}
        meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        sdp = p.get("sdp") if isinstance(p.get("sdp"), dict) else {}
        if t == "OFFER" and meta.get("t") == "oferta" and sdp.get("sdp"):
            if len(self.sessoes) >= 3:
                self.historia("Pedido recusado: já tem 3 acessos abertos.")
                return
            p = {"sdp": sdp["sdp"], "sessao": meta.get("sessao", ""), "nome": meta.get("nome", ""),
                 "conexao": str(p.get("connectionId", ""))[:64]}
            antiga = self.sessoes.get(origem)
            if antiga:
                asyncio.run_coroutine_threadsafe(antiga.encerrar("reconectou"), self.loop)
            s = SessaoRemota(self, origem, p)
            self.sessoes[origem] = s
            self.registrar(f"Pedido de conexão de {s.quem}", so_arquivo=True)
            tarefa = asyncio.run_coroutine_threadsafe(s.comecar(), self.loop)

            def deu(f):
                erro = f.exception()
                if erro:
                    import traceback
                    self.historia(f"Erro ao responder {s.quem}: {erro!r}")
                    self.registrar("".join(traceback.format_exception(type(erro), erro, erro.__traceback__))[-1500:], so_arquivo=True)
                    self.sessoes.pop(origem, None)
            tarefa.add_done_callback(deu)
        elif t in ("LEAVE", "EXPIRE") and origem in self.sessoes:
            s = self.sessoes[origem]
            if not s.liberado:
                asyncio.run_coroutine_threadsafe(s.encerrar("saiu"), self.loop)

    def perguntar(self, quem, cancelar=None):
        """Devolve (aceitou, permissões)."""
        if os.environ.get("CASA_ACESSO_AUTO"):
            if os.environ["CASA_ACESSO_AUTO"] == "esperar":  # (testes: fica esperando até entrar com a senha)
                (cancelar or threading.Event()).wait(30)
                return False, {}
            return os.environ["CASA_ACESSO_AUTO"] == "sim", dict(self.cfg["permissoes"])
        if self.nativo:
            return self.nativo.perguntar(quem, int(self.cfg.get("espera", 30)), dict(self.cfg["permissoes"]), cancelar)
        return ag.perguntar_permissao(quem), dict(self.cfg["permissoes"])

    def sessao_mudou(self):
        if self.nativo:
            self.nativo.agendar(self.nativo.barra)

    def chegou_chat(self, sessao, texto):
        self.registrar(f"Mensagem de {sessao.quem}: {texto[:80]}", so_arquivo=True)
        if self.nativo:
            self.nativo.agendar(self.nativo.barra)
        if time.time() - self.ultima_visita_ui > 70:  # janela fechada faz tempo: abre pra pessoa ver a mensagem
            self.abrir_janela()

    def encerrar_todas(self):
        for s in list(self.sessoes.values()):
            asyncio.run_coroutine_threadsafe(s.encerrar("o dono encerrou"), self.loop)

    def definir_senha(self, senha):
        self.cfg["chave"] = derivar_chave(senha, self.cfg["id"]) if senha else ""
        salvar_config(self.cfg)
        self.historia("Senha de acesso definida." if senha else "Senha apagada: agora sempre pergunta.")

    def abrir_janela(self):
        abrir_janela_app(f"http://127.0.0.1:{PORTA_UI}/?t={self.token_ui}")

    def conectar_em(self, id_):
        """A tela do outro aparelho abre no app de controlar (o mesmo do celular), já com o ID."""
        nome = urllib.parse.quote(self.cfg["nome"])
        abrir_janela_app(f"{APP_CONTROLAR}?nome={nome}&auto=1#id={id_}", 1280, 800)

    def estado_ui(self):
        self.ultima_visita_ui = time.time()
        sessoes = []
        for origem, s in list(self.sessoes.items()):
            sessoes.append({"origem": origem, "quem": s.quem, "liberado": s.liberado, "como": s.como,
                            "minutos": int((time.time() - s.inicio) // 60), "permissoes": s.perm, "chat": s.chat[-100:]})
        c = self.cfg
        return {"id": c["id"], "nome": c["nome"], "versao": VERSAO, "sinal": self.estado, "sinal_detalhe": self.detalhe,
                "sinal_url": SINAL_PADRAO, "tem_senha": bool(c.get("chave")), "pasta": ag.pasta_downloads(),
                "cfg": {k: c[k] for k in ("iniciar_windows", "ao_fechar", "qualidade", "qps", "espera", "permissoes")},
                "catalogo": c["catalogo"], "historico": self.hist[-100:], "sessoes": sessoes,
                "chat_novas": sum(s.chat_novas for s in self.sessoes.values())}

    def mudar_config(self, d):
        c = self.cfg
        if "nome" in d and str(d["nome"]).strip():
            c["nome"] = str(d["nome"]).strip()[:40]
        if "iniciar_windows" in d:
            definir_iniciar_windows(bool(d["iniciar_windows"]))
            c["iniciar_windows"] = bool(d["iniciar_windows"])
        if d.get("ao_fechar") in ("bandeja", "sair"):
            c["ao_fechar"] = d["ao_fechar"]
        if d.get("qualidade") in QUALIDADES:
            c["qualidade"] = d["qualidade"]
        if d.get("qps") in (15, 30, 60):
            c["qps"] = d["qps"]
        if d.get("espera") in (20, 30, 60):
            c["espera"] = d["espera"]
        if isinstance(d.get("permissoes"), dict):
            c["permissoes"] = {k: bool(d["permissoes"].get(k, c["permissoes"][k])) for k in PERMISSOES_PADRAO}
        salvar_config(c)


# ---------------------------------------------------------------- a janela (página no próprio computador) ----------
class TratadorUI(BaseHTTPRequestHandler):
    prog = None

    def log_message(self, *a):
        pass

    def _resposta(self, codigo, corpo, tipo="application/json; charset=utf-8"):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _host_ok(self):  # contra "DNS rebinding": só aceita quem chamou pelo 127.0.0.1
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORTA_UI}", f"localhost:{PORTA_UI}")

    def _arquivo(self, nome, tipo):
        try:
            with open(caminho_ui(nome), "rb") as f:
                self._resposta(200, f.read(), tipo)
        except OSError:
            self._resposta(404, {"erro": "não achei"})

    def do_GET(self):
        if not self._host_ok():
            return self._resposta(403, {"erro": "proibido"})
        rota = self.path.split("?", 1)[0]
        if rota in ("/", "/app"):
            return self._arquivo("app.html", "text/html; charset=utf-8")
        if rota == "/icone.png":
            return self._arquivo("icone.png", "image/png")
        if rota == "/abrir":  # outra cópia do programa pediu pra mostrar a janela
            if time.time() - getattr(self.prog, "ultimo_abrir", 0) > 3:  # uma vez a cada 3 s, no máximo
                self.prog.ultimo_abrir = time.time()
                self.prog.abrir_janela()
            return self._resposta(200, {"ok": True})
        if rota == "/api/estado":
            if self.headers.get("X-Token") != self.prog.token_ui:
                return self._resposta(403, {"erro": "proibido"})
            return self._resposta(200, self.prog.estado_ui())
        self._resposta(404, {"erro": "não achei"})

    def do_POST(self):
        if not self._host_ok() or self.headers.get("X-Token") != self.prog.token_ui:
            return self._resposta(403, {"erro": "proibido"})
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 65536)
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._resposta(400, {"erro": "pedido estranho"})
        p = self.prog
        rota = self.path.split("?", 1)[0]
        try:
            if rota == "/api/config":
                p.mudar_config(d)
            elif rota == "/api/senha":
                senha = str(d.get("senha", ""))
                if senha and len(senha) < 6:
                    return self._resposta(400, {"erro": "Use pelo menos 6 letras ou números."})
                p.definir_senha(senha)
            elif rota == "/api/conectar":
                id_ = "".join(ch for ch in str(d.get("id", "")) if ch.isdigit())
                if len(id_) != 9:
                    return self._resposta(400, {"erro": "O ID tem 9 números."})
                if id_ == p.cfg["id"]:
                    return self._resposta(400, {"erro": "Esse é o ID deste computador."})
                p.conectar_em(id_)
            elif rota == "/api/catalogo":
                id_ = "".join(ch for ch in str(d.get("id", "")) if ch.isdigit())
                cat = [c for c in p.cfg["catalogo"] if c.get("id") != id_]
                if d.get("acao") == "por" and len(id_) == 9:
                    cat.insert(0, {"id": id_, "nome": str(d.get("nome", ""))[:40] or id_bonito(id_)})
                p.cfg["catalogo"] = cat[:100]
                salvar_config(p.cfg)
            elif rota in ("/api/encerrar", "/api/permissao", "/api/chat", "/api/chat-lido"):
                s = p.sessoes.get(str(d.get("sessao", "")))
                if s is None:
                    return self._resposta(404, {"erro": "Esse acesso já acabou."})
                if rota == "/api/encerrar":
                    asyncio.run_coroutine_threadsafe(s.encerrar("o dono encerrou"), p.loop)
                elif rota == "/api/permissao":
                    p.loop.call_soon_threadsafe(s.permitir, str(d.get("chave")), bool(d.get("valor")))
                elif rota == "/api/chat":
                    p.loop.call_soon_threadsafe(s.enviar_chat, str(d.get("texto", "")))
                else:
                    s.chat_novas = 0
            elif rota == "/api/abrir-pasta":
                if sys.platform == "win32":
                    os.startfile(ag.pasta_downloads())
            else:
                return self._resposta(404, {"erro": "não achei"})
        except Exception as e:
            return self._resposta(500, {"erro": str(e)[:200]})
        self._resposta(200, {"ok": True})


def ligar_servidor_ui(prog):
    """Devolve o servidor, ou None se já tem outra cópia do programa aberta (a porta está ocupada)."""
    TratadorUI.prog = prog
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORTA_UI), TratadorUI)
    except OSError:
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------- janelinhas do Windows (pergunta e barra) ----------
class Nativo:
    """A pergunta de acesso e a barra de aviso ficam em janelinhas próprias, sempre por cima de tudo."""
    VERDE, ESCURO, CARTAO = "#23B27A", "#0F1830", "#17244A"

    def __init__(self, prog):
        import tkinter as tk
        self.tk, self.prog = tk, prog
        prog.nativo = self
        self.fila, self.trava = [], threading.Lock()
        self.raiz = tk.Tk()
        self.raiz.withdraw()
        try:
            self.raiz.iconphoto(True, tk.PhotoImage(file=caminho_ui("icone.png")))
        except Exception:
            pass
        self.janela_barra = None
        self.raiz.after(150, self._processar)

    def agendar(self, fn, *args):
        with self.trava:
            self.fila.append((fn, args))

    def _processar(self):
        with self.trava:
            fila, self.fila = self.fila, []
        for fn, args in fila:
            try:
                fn(*args)
            except Exception as e:
                print("janela:", e)
        self.raiz.after(150, self._processar)

    def barra(self):
        tk = self.tk
        ativos = [s for s in self.prog.sessoes.values() if s.liberado]
        if not ativos:
            if self.janela_barra is not None:
                self.janela_barra.destroy()
                self.janela_barra = None
            return
        if self.janela_barra is None:
            b = self.janela_barra = tk.Toplevel(self.raiz)
            b.overrideredirect(True)
            b.attributes("-topmost", True)
            b.configure(bg=self.ESCURO, highlightthickness=1, highlightbackground="#26386A")
            self.texto_barra = tk.Label(b, fg="white", bg=self.ESCURO, font=("Segoe UI", 10, "bold"))
            self.texto_barra.pack(side="left", padx=(14, 10), pady=7)
            tk.Button(b, text="Abrir", command=self.prog.abrir_janela, relief="flat", bg="#1C2C57", fg="white",
                      activebackground="#26386A", activeforeground="white", font=("Segoe UI", 9), padx=10, bd=0, highlightthickness=0).pack(side="left", padx=(0, 6))
            tk.Button(b, text="Encerrar", command=self.prog.encerrar_todas, relief="flat", bg="#E5534B", fg="white",
                      activebackground="#ff6b62", activeforeground="white", font=("Segoe UI", 9, "bold"), padx=12, bd=0, highlightthickness=0).pack(side="left", padx=(0, 8), pady=5)
        novas = sum(s.chat_novas for s in ativos)
        texto = "●  " + ", ".join(s.quem for s in ativos) + " está acessando este computador"
        if novas:
            texto += f"   ·   {novas} mensagem(ns) nova(s)"
        self.texto_barra.config(text=texto)
        self.janela_barra.update_idletasks()
        w = self.janela_barra.winfo_reqwidth()
        self.janela_barra.geometry(f"+{(self.janela_barra.winfo_screenwidth() - w) // 2}+0")

    def perguntar(self, quem, segundos, perms, cancelar=None):
        """Chamado de outra thread: mostra a pergunta (com o que a pessoa pode fazer) e espera."""
        resposta = {"ok": False, "perms": dict(perms)}
        pronto = threading.Event()
        nomes = {"controle": "Controlar o mouse e o teclado", "area": "Copiar e colar entre os dois",
                 "arquivos": "Mandar arquivos pra este computador", "bloquear": "Bloquear o computador"}

        def mostrar():
            tk = self.tk
            d = tk.Toplevel(self.raiz)
            d.title("Casa Conectada Acesso: pedido de acesso")
            d.attributes("-topmost", True)
            d.configure(bg=self.ESCURO, padx=24, pady=20)
            d.resizable(False, False)
            tk.Label(d, text=quem, fg="white", bg=self.ESCURO, font=("Segoe UI", 16, "bold")).pack(anchor="w")
            tk.Label(d, text="quer ver a tela deste computador.", fg="#9FB0D6", bg=self.ESCURO, font=("Segoe UI", 11)).pack(anchor="w")
            caixa = tk.Frame(d, bg=self.CARTAO, padx=14, pady=10)
            caixa.pack(fill="x", pady=(14, 10))
            tk.Label(caixa, text="Deixar a pessoa:", fg="#9FB0D6", bg=self.CARTAO, font=("Segoe UI", 9)).pack(anchor="w")
            vars_ = {}
            for k, nome in nomes.items():
                v = tk.BooleanVar(value=bool(perms.get(k)))
                vars_[k] = v
                tk.Checkbutton(caixa, text=nome, variable=v, fg="white", bg=self.CARTAO, selectcolor="#0D1730",
                               activebackground=self.CARTAO, activeforeground="white", font=("Segoe UI", 10),
                               anchor="w", highlightthickness=0, bd=0).pack(fill="x", pady=1)
            cont = tk.Label(d, text="", fg="#9FB0D6", bg=self.ESCURO, font=("Segoe UI", 9))
            cont.pack(anchor="w", pady=(0, 12))
            linha = tk.Frame(d, bg=self.ESCURO)
            linha.pack(fill="x")

            def fim(ok):
                if pronto.is_set():
                    return
                resposta["ok"] = ok
                resposta["perms"] = {k: v.get() for k, v in vars_.items()}
                pronto.set()
                d.destroy()
            tk.Button(linha, text="Recusar", command=lambda: fim(False), relief="flat", bg="#1C2C57", fg="white",
                      font=("Segoe UI", 10), padx=18, pady=6, bd=0, highlightthickness=0).pack(side="right")
            tk.Button(linha, text="Aceitar", command=lambda: fim(True), relief="flat", bg=self.VERDE, fg="white",
                      font=("Segoe UI", 10, "bold"), padx=18, pady=6, bd=0, highlightthickness=0).pack(side="right", padx=8)
            d.protocol("WM_DELETE_WINDOW", lambda: fim(False))
            restante = [segundos]

            def tique():
                if pronto.is_set():
                    return
                if cancelar is not None and cancelar.is_set():  # entrou com a senha: a pergunta não precisa mais
                    pronto.set()
                    d.destroy()
                    return
                if restante[0] <= 0:
                    fim(False)
                    return
                cont.config(text=f"Se ninguém responder em {restante[0]} s, a pessoa não entra.")
                restante[0] -= 1
                d.after(1000, tique)
            tique()
            d.update_idletasks()
            d.geometry(f"+{(d.winfo_screenwidth() - d.winfo_reqwidth()) // 2}+{(d.winfo_screenheight() - d.winfo_reqheight()) // 3}")
            d.lift()
            d.focus_force()
            try:
                self.raiz.bell()
            except Exception:
                pass
        self.agendar(mostrar)
        pronto.wait(segundos + 5)
        return resposta["ok"], resposta["perms"]

    def rodar(self):
        self.raiz.mainloop()


def ligar_bandeja(prog):
    """Ícone perto do relógio do Windows (como o AnyDesk): abrir, encerrar acessos, sair."""
    try:
        import pystray
        from PIL import Image
    except Exception:
        return None

    def sair(icone, _item=None):
        prog.encerrar_todas()
        time.sleep(0.8)
        icone.stop()
        os._exit(0)
    menu = pystray.Menu(pystray.MenuItem("Abrir Casa Conectada Acesso", lambda i, _: prog.abrir_janela(), default=True),
                        pystray.MenuItem(lambda _: f"ID: {id_bonito(prog.cfg['id'])}", None, enabled=False),
                        pystray.MenuItem("Encerrar acessos", lambda i, _: prog.encerrar_todas()),
                        pystray.MenuItem("Sair", sair))
    icone = pystray.Icon("CasaConectadaAcesso", Image.open(caminho_ui("icone.png")), NOME_APP, menu)
    threading.Thread(target=icone.run, daemon=True).start()
    return icone


def vigiar_fechar(prog):
    """Se a pessoa escolheu 'fechar de vez', o programa sai quando a janela fecha (e ninguém está acessando)."""
    while True:
        time.sleep(3)
        if (prog.cfg.get("ao_fechar") == "sair" and prog.ultima_visita_ui and time.time() - prog.ultima_visita_ui > 75
                and not prog.sessoes):
            os._exit(0)


def principal():
    teste = "--teste" in sys.argv
    sem_janela = "--sem-janela" in sys.argv or teste or os.environ.get("CASA_ACESSO_SEM_JANELA")
    if not sem_janela:
        try:  # já está aberto? só mostra a janela da cópia que está rodando
            urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/abrir", timeout=2).read()
            return
        except Exception:
            pass
    prog = Programa()
    print(f"{NOME_APP} {VERSAO} - ID deste computador: {id_bonito(prog.cfg['id'])}", flush=True)
    prog.iniciar()
    if teste:  # pro GitHub conferir que liga no ponto de encontro de verdade
        fim = time.time() + 40
        while time.time() < fim and prog.estado != "pronto":
            time.sleep(0.5)
        print("RESULTADO:", prog.estado, prog.detalhe, flush=True)
        sys.exit(0 if prog.estado == "pronto" else 1)
    srv = ligar_servidor_ui(prog)
    if sem_janela:
        print(f"Janela: http://127.0.0.1:{PORTA_UI}/?t={prog.token_ui}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return
    if srv is None:
        return
    if hasattr(ag, "acertar_dpi"):
        ag.acertar_dpi()
    ligar_bandeja(prog)
    threading.Thread(target=vigiar_fechar, args=(prog,), daemon=True).start()
    nativo = Nativo(prog)
    if "--segundo-plano" not in sys.argv:
        prog.abrir_janela()
    nativo.rodar()


if __name__ == "__main__":
    principal()
