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
import sys
import threading
import time
import webbrowser

AQUI = os.path.dirname(os.path.abspath(__file__))
for _p in (AQUI, os.path.join(AQUI, "..", "servidor")):
    if os.path.isfile(os.path.join(_p, "agente.py")) and _p not in sys.path:
        sys.path.insert(0, _p)
import agente as ag  # noqa: E402  (tela, mouse, teclado, área de transferência, WebSocket)

import av  # noqa: E402
from aiortc import (RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCRtpSender,  # noqa: E402
                    RTCSessionDescription, VideoStreamTrack)
from aiortc.codecs import h264 as _h264  # noqa: E402

VERSAO = "1.0"
NOME_APP = "Casa Conectada Acesso"
SINAL_PADRAO = os.environ.get("CASA_SINAL", "https://0.peerjs.com")
APP_CONTROLAR = "https://joaovitor6002.github.io/casa-conectada/acesso/"
PREFIXO = "cc-"
ICE = [RTCIceServer(urls=["stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478"])]
QUALIDADES = {"fluida": 960, "rapida": 1280, "normal": 1600, "alta": 2560}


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
        self.nonce = secrets.token_hex(16)
        self.erros_senha = 0
        self.qps = 30
        self.maximo = QUALIDADES["normal"]
        self.monitor = 0
        self.tela = None
        self.entrada = None
        self.trava_tela = threading.Lock()
        self.captura = concurrent.futures.ThreadPoolExecutor(max_workers=1)  # a tela do Windows sempre lida pela mesma thread
        self.arquivos = {}
        self.encerrada = False
        self.aviso_erro = ""
        self.inicio = time.time()

    # --- captura (roda numa thread do executor)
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
            self.mandar({"t": "oi", "nonce": self.nonce, "nome": self.app.cfg["nome"], "so": "windows" if sys.platform == "win32" else sys.platform,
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

    async def mensagem(self, msg):
        if isinstance(msg, (bytes, bytearray)):
            if self.liberado and len(msg) > 8:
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
            if self.entrada is not None:
                sessao_fake = ag.SessaoTela.__new__(ag.SessaoTela)
                sessao_fake.entrada = self.entrada
                ag.SessaoTela.eventos(sessao_fake, m.get("eventos") or [])
        elif t == "monitor":
            self.trocar_monitor(m.get("n", 0))
        elif t == "qualidade":
            self.maximo = QUALIDADES.get(m.get("q"), self.maximo)
            self.qps = max(5, min(60, int(m.get("qps", self.qps))))
        elif t == "copiar":
            self.mandar({"t": "area", "texto": ag.ler_area()[:100000]})
        elif t == "colar":
            ok = ag.escrever_area(str(m.get("texto", ""))[:100000])
            if ok and m.get("e_colar") and self.entrada is not None:
                self.entrada.atalho("ctrl_v")
            self.mandar({"t": "colado", "ok": ok, "e_colar": bool(m.get("e_colar"))})
        elif t == "arquivo":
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
            self.mandar({"t": "arquivo_ok", "id": fid, "ok": bool(f), "caminho": f[1] if f else ""})
        elif t == "sair":
            await self.encerrar("quem acessava saiu")

    async def entrar(self, m):
        if self.liberado:
            self.mandar({"t": "liberado"})
            return
        chave = self.app.cfg.get("chave", "")
        prova = str(m.get("prova", ""))
        if chave and prova:
            certa = hmac.new(bytes.fromhex(chave), self.nonce.encode(), hashlib.sha256).hexdigest()
            if hmac.compare_digest(certa, prova):
                self.liberar("senha")
                return
            self.erros_senha += 1
            self.app.registrar(f"Senha errada de {self.quem}")
            if self.erros_senha >= 3:
                self.mandar({"t": "recusado", "motivo": "Senha errada 3 vezes."})
                await self.encerrar("senha errada")
                return
            await asyncio.sleep(1.5 * self.erros_senha)  # devagar pra ninguém ficar chutando
            self.nonce = secrets.token_hex(16)
            self.mandar({"t": "senha_errada", "nonce": self.nonce})
            return
        self.mandar({"t": "esperando", "texto": "Esperando aceitarem no computador..."})
        aceitou = await asyncio.get_running_loop().run_in_executor(None, self.app.perguntar, self.quem)
        if self.encerrada:
            return
        if aceitou:
            self.liberar("aceito na tela")
        else:
            self.mandar({"t": "recusado", "motivo": "Não aceitaram no computador."})
            await asyncio.sleep(0.5)
            await self.encerrar("recusado")

    def liberar(self, como):
        self.liberado = True
        self.mandar({"t": "liberado", "monitores": ag.listar_monitores()})
        self.app.registrar(f"{self.quem} entrou ({como})")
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
            self.app.registrar(f"{self.quem} saiu ({motivo})")
        self.app.sessoes.pop(self.origem, None)
        self.app.sessao_mudou()


# ---------------------------------------------------------------- o programa ----------
class Programa:
    def __init__(self, janela=True):
        self.cfg = ler_config()
        self.estado = "conectando"
        self.detalhe = ""
        self.sessoes = {}
        self.log = []
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.ui = None
        self.janela = janela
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
        if so_arquivo:
            return
        self.log.append(time.strftime("%H:%M ") + texto)
        self.log = self.log[-30:]
        if self.ui:
            self.ui.agendar(self.ui.atualizar)

    def mudou_estado(self, estado, detalhe):
        if estado == "id_ocupado" and not self.sessoes:
            self.registrar("O ID estava ocupado, tentando de novo...")
        if estado != self.estado and estado == "pronto":
            self.registrar("Pronto no ponto de encontro: já dá pra acessar pelo ID.")
        self.estado, self.detalhe = estado, detalhe
        if self.ui:
            self.ui.agendar(self.ui.atualizar)

    def receber(self, msg):
        """O PeerJS só repassa mensagens no formato da biblioteca dele (senão derruba quem mandou):
        nossos dados vão no 'metadata' e a sessão no 'connectionId'."""
        t, origem, p = msg.get("type"), msg.get("src", ""), msg.get("payload") or {}
        meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
        sdp = p.get("sdp") if isinstance(p.get("sdp"), dict) else {}
        if t == "OFFER" and meta.get("t") == "oferta" and sdp.get("sdp"):
            if len(self.sessoes) >= 3:
                self.registrar("Pedido recusado: já tem 3 acessos abertos.")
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
                    self.registrar(f"Erro ao responder {s.quem}: {erro!r}")
                    self.registrar("".join(traceback.format_exception(type(erro), erro, erro.__traceback__))[-1500:], so_arquivo=True)
                    self.sessoes.pop(origem, None)
            tarefa.add_done_callback(deu)
        elif t in ("LEAVE", "EXPIRE") and origem in self.sessoes:
            s = self.sessoes[origem]
            if not s.liberado:
                asyncio.run_coroutine_threadsafe(s.encerrar("saiu"), self.loop)

    def perguntar(self, quem):
        if os.environ.get("CASA_ACESSO_AUTO"):
            return os.environ["CASA_ACESSO_AUTO"] == "sim"
        if self.ui:
            return self.ui.perguntar(quem)
        return ag.perguntar_permissao(quem)

    def sessao_mudou(self):
        if self.ui:
            self.ui.agendar(self.ui.atualizar)

    def encerrar_todas(self):
        for s in list(self.sessoes.values()):
            asyncio.run_coroutine_threadsafe(s.encerrar("o dono encerrou"), self.loop)

    def definir_senha(self, senha):
        self.cfg["chave"] = derivar_chave(senha, self.cfg["id"]) if senha else ""
        salvar_config(self.cfg)
        self.registrar("Senha salva." if senha else "Senha apagada: agora sempre pergunta.")


# ---------------------------------------------------------------- janela (Windows) ----------
class Janela:
    VERDE, ESCURO, CLARO = "#1f6f5c", "#14213D", "#E9EEF8"

    def __init__(self, prog):
        import tkinter as tk
        self.tk = tk
        self.prog = prog
        prog.ui = self
        self.fila = []
        self.trava = threading.Lock()
        r = self.raiz = tk.Tk()
        r.title(NOME_APP)
        r.configure(bg=self.ESCURO)
        r.geometry("430x560")
        r.minsize(380, 520)
        fonte = ("Segoe UI", 10)
        tk.Label(r, text="Casa Conectada Acesso", fg="white", bg=self.ESCURO, font=("Segoe UI", 16, "bold")).pack(pady=(18, 2))
        tk.Label(r, text="O seu AnyDesk", fg="#AEB9D6", bg=self.ESCURO, font=fonte).pack()
        caixa = tk.Frame(r, bg="#1D2D50", padx=16, pady=12)
        caixa.pack(fill="x", padx=18, pady=(16, 8))
        tk.Label(caixa, text="ID deste computador", fg="#AEB9D6", bg="#1D2D50", font=fonte).pack(anchor="w")
        linha = tk.Frame(caixa, bg="#1D2D50")
        linha.pack(fill="x")
        tk.Label(linha, text=id_bonito(prog.cfg["id"]), fg="white", bg="#1D2D50", font=("Consolas", 24, "bold")).pack(side="left")
        tk.Button(linha, text="Copiar", command=self.copiar_id, relief="flat", bg="#2A3658", fg="white", padx=10).pack(side="right")
        self.status = tk.Label(caixa, text="", fg="#B9F3D6", bg="#1D2D50", font=fonte, anchor="w", justify="left", wraplength=360)
        self.status.pack(fill="x", pady=(6, 0))
        s2 = tk.Frame(r, bg="#1D2D50", padx=16, pady=12)
        s2.pack(fill="x", padx=18, pady=8)
        tk.Label(s2, text="Senha pra entrar sem precisar aceitar aqui", fg="#AEB9D6", bg="#1D2D50", font=fonte).pack(anchor="w")
        l2 = tk.Frame(s2, bg="#1D2D50")
        l2.pack(fill="x", pady=(4, 0))
        self.senha = tk.Entry(l2, show="•", font=("Segoe UI", 11), relief="flat")
        self.senha.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Button(l2, text="Salvar", command=self.salvar_senha, relief="flat", bg=self.VERDE, fg="white", padx=10).pack(side="left", padx=(6, 0))
        self.info_senha = tk.Label(s2, text="", fg="#AEB9D6", bg="#1D2D50", font=("Segoe UI", 9), anchor="w")
        self.info_senha.pack(fill="x")
        s3 = tk.Frame(r, bg="#1D2D50", padx=16, pady=12)
        s3.pack(fill="x", padx=18, pady=8)
        tk.Label(s3, text="Acessar outro aparelho (digite o ID dele)", fg="#AEB9D6", bg="#1D2D50", font=fonte).pack(anchor="w")
        l3 = tk.Frame(s3, bg="#1D2D50")
        l3.pack(fill="x", pady=(4, 0))
        self.outro = tk.Entry(l3, font=("Consolas", 13), relief="flat")
        self.outro.pack(side="left", fill="x", expand=True, ipady=4)
        self.outro.bind("<Return>", lambda e: self.conectar())
        tk.Button(l3, text="Conectar", command=self.conectar, relief="flat", bg=self.VERDE, fg="white", padx=10).pack(side="left", padx=(6, 0))
        self.sessoes = tk.Label(r, text="", fg="white", bg=self.ESCURO, font=fonte, justify="left", anchor="w", wraplength=390)
        self.sessoes.pack(fill="x", padx=20, pady=(8, 0))
        self.botao_encerrar = tk.Button(r, text="Encerrar acessos", command=prog.encerrar_todas, relief="flat", bg="#c0392b", fg="white", padx=10)
        self.barra = None
        self.atualizar()
        r.after(150, self._processar)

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

    def copiar_id(self):
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(self.prog.cfg["id"])

    def salvar_senha(self):
        s = self.senha.get()
        if s and len(s) < 6:
            self.info_senha.config(text="Use pelo menos 6 letras ou números.")
            return
        self.prog.definir_senha(s)
        self.senha.delete(0, "end")
        self.atualizar()

    def conectar(self):
        id_ = "".join(c for c in self.outro.get() if c.isdigit())
        if len(id_) != 9:
            return
        webbrowser.open(APP_CONTROLAR + "#id=" + id_)

    def atualizar(self):
        p = self.prog
        textos = {"pronto": "● Pronto: quem tiver o ID pode pedir acesso.", "conectando": "Conectando ao ponto de encontro...",
                  "sem_internet": "Sem conexão com o ponto de encontro (tentando de novo). " + p.detalhe,
                  "id_ocupado": "O ID ainda está preso da última vez; tentando de novo..."}
        self.status.config(text=textos.get(p.estado, p.estado), fg="#B9F3D6" if p.estado == "pronto" else "#F5C26B")
        self.info_senha.config(text="Senha definida: com ela, entra direto." if p.cfg.get("chave") else "Sem senha: sempre pergunta aqui antes de deixar entrar.")
        ativos = [s for s in p.sessoes.values() if s.liberado]
        if ativos:
            self.sessoes.config(text="Acessando agora: " + ", ".join(s.quem for s in ativos))
            self.botao_encerrar.pack(pady=6)
        else:
            self.sessoes.config(text="\n".join(p.log[-4:]))
            self.botao_encerrar.pack_forget()
        self._barra(ativos)

    def _barra(self, ativos):
        tk = self.tk
        if ativos and self.barra is None:
            b = self.barra = tk.Toplevel(self.raiz)
            b.overrideredirect(True)
            b.attributes("-topmost", True)
            b.configure(bg=self.VERDE)
            self.texto_barra = tk.Label(b, text="", fg="white", bg=self.VERDE, font=("Segoe UI", 10, "bold"))
            self.texto_barra.pack(side="left", padx=(12, 8), pady=6)
            tk.Button(b, text="Encerrar", command=self.prog.encerrar_todas, relief="flat", bg="#c0392b", fg="white",
                      font=("Segoe UI", 9, "bold"), padx=10).pack(side="left", padx=(0, 8), pady=4)
        if ativos:
            self.texto_barra.config(text="●  " + ", ".join(s.quem for s in ativos) + " está acessando este computador")
            self.barra.update_idletasks()
            self.barra.geometry(f"+{(self.barra.winfo_screenwidth() - self.barra.winfo_reqwidth()) // 2}+0")
        elif self.barra is not None:
            self.barra.destroy()
            self.barra = None

    def perguntar(self, quem):
        """Chamado de outra thread: mostra a pergunta e espera até 30 s."""
        resposta = {"ok": False}
        pronto = threading.Event()

        def mostrar():
            tk = self.tk
            d = tk.Toplevel(self.raiz)
            d.title("Pedido de acesso")
            d.attributes("-topmost", True)
            d.configure(bg=self.ESCURO, padx=20, pady=16)
            d.resizable(False, False)
            tk.Label(d, text=f"{quem} quer ver e controlar\neste computador.", fg="white", bg=self.ESCURO,
                     font=("Segoe UI", 13, "bold"), justify="left").pack(anchor="w")
            cont = tk.Label(d, text="", fg="#AEB9D6", bg=self.ESCURO, font=("Segoe UI", 10))
            cont.pack(anchor="w", pady=(6, 12))
            linha = tk.Frame(d, bg=self.ESCURO)
            linha.pack(fill="x")

            def fim(ok):
                resposta["ok"] = ok
                pronto.set()
                d.destroy()
            tk.Button(linha, text="Recusar", command=lambda: fim(False), relief="flat", bg="#2A3658", fg="white", padx=14, pady=4).pack(side="right")
            tk.Button(linha, text="Aceitar", command=lambda: fim(True), relief="flat", bg=self.VERDE, fg="white", padx=14, pady=4).pack(side="right", padx=8)
            d.protocol("WM_DELETE_WINDOW", lambda: fim(False))
            restante = [30]

            def tique():
                if pronto.is_set():
                    return
                restante[0] -= 1
                if restante[0] <= 0:
                    fim(False)
                    return
                cont.config(text=f"Se ninguém responder em {restante[0]} s, não entra.")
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
        pronto.wait(35)
        return resposta["ok"]

    def rodar(self):
        self.raiz.mainloop()


def principal():
    sem_janela = "--sem-janela" in sys.argv or "--teste" in sys.argv or os.environ.get("CASA_ACESSO_SEM_JANELA")
    prog = Programa(janela=not sem_janela)
    print(f"{NOME_APP} {VERSAO} - ID deste computador: {id_bonito(prog.cfg['id'])}", flush=True)
    prog.iniciar()
    if "--teste" in sys.argv:  # pro GitHub conferir que liga no ponto de encontro de verdade
        fim = time.time() + 40
        while time.time() < fim and prog.estado != "pronto":
            time.sleep(0.5)
        print("RESULTADO:", prog.estado, prog.detalhe, flush=True)
        sys.exit(0 if prog.estado == "pronto" else 1)
    if sem_janela:
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return
    else:
        ag.acertar_dpi() if hasattr(ag, "acertar_dpi") else None
        Janela(prog).rodar()


if __name__ == "__main__":
    principal()
