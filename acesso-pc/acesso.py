"""Casa Conectada Acesso: o nosso AnyDesk (lado do computador que vai ser acessado).

- O computador ganha um ID de 9 números e fica esperando no "ponto de encontro" (servidor PeerJS gratuito).
- Quem quer acessar abre o app (https://joaovitor6002.github.io/casa-conectada/acesso/), digita o ID e,
  se souber, a senha. O vídeo e os comandos vão DIRETO entre os dois aparelhos (WebRTC, criptografado).
- Sem senha (ou senha errada), o computador pergunta na tela se pode. Com alguém acessando, aparece uma
  barra no topo com o botão Encerrar.

Precisa: pip install aiortc pystray pillow   (+ PyAudioWPatch no Windows, pro som)
"""
import array
import asyncio
import base64
import collections
import concurrent.futures
import fractions
import hashlib
import hmac
import json
import math
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AQUI = os.path.dirname(os.path.abspath(__file__))
for _p in (AQUI, os.path.join(AQUI, "..", "servidor")):
    if os.path.isfile(os.path.join(_p, "agente.py")) and _p not in sys.path:
        sys.path.insert(0, _p)
import agente as ag  # noqa: E402  (tela, mouse, teclado, área de transferência, WebSocket)
try:
    import controle as controle_virtual  # noqa: E402  (controle de videogame virtual, Windows)
except Exception:
    controle_virtual = None
try:
    import janela  # noqa: E402  (a janela própria do programa, Windows)
except ImportError:
    janela = None
import rede  # noqa: E402  (ligar pela rede, endereços das placas)

import av  # noqa: E402
from aiortc import (MediaStreamTrack, RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCRtpSender,  # noqa: E402
                    RTCSessionDescription, VideoStreamTrack)
from aiortc.codecs import h264 as _h264  # noqa: E402
from aiortc.codecs import vpx as _vpx  # noqa: E402

BASE_UI = os.path.join(getattr(sys, "_MEIPASS", AQUI), "ui")
try:  # o GitHub escreve a versão certinha na hora de montar o .exe
    with open(os.path.join(BASE_UI, "versao.txt"), encoding="utf-8") as _f:
        VERSAO = _f.read().strip() or "2.2"
except OSError:
    VERSAO = "2.2"
NOME_APP = "Casa Conectada Acesso"
REPO_API = "https://api.github.com/repos/joaovitor6002/casa-conectada/releases?per_page=30"
NOME_EXE = "CasaConectadaAcesso.exe"
# No Windows 7 o programa é montado à parte (Python 3.8, o último que roda nele): atualiza pelo arquivo dele.
ARQUIVO_ATUALIZACAO = (("CasaConectadaAcesso-Win7.exe" if sys.maxsize > 2 ** 32 else "CasaConectadaAcesso-Win7-32bits.exe")
                       if sys.version_info < (3, 9) else NOME_EXE)
SINAL_PADRAO = os.environ.get("CASA_SINAL", "https://0.peerjs.com")
APP_CONTROLAR = "https://joaovitor6002.github.io/casa-conectada/acesso/"
PREFIXO = "cc-"
ICE = [RTCIceServer(urls=["stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478"])]
QUALIDADES = {"fluida": 960, "rapida": 1280, "normal": 1600, "alta": 2560}
PERMISSOES_PADRAO = {"controle": True, "area": True, "arquivos": True, "som": True, "bloquear": False}
PORTA_UI = int(os.environ.get("CASA_ACESSO_PORTA_UI", "47821"))
CONGELADO = getattr(sys, "frozen", False)  # rodando como .exe
MODO_SERVICO = "--servico" in sys.argv  # o serviço do Windows (só vigia e abre o programa como sistema)
MODO_SISTEMA = "--sistema" in sys.argv  # o programa aberto pelo serviço: vê a tela de bloqueio e o UAC
servico = None
if sys.platform == "win32":
    try:
        import servico  # noqa: E402
    except Exception:
        servico = None
DETACHED = 0x00000008 | 0x00000200  # processo solto (o novo continua quando este fecha)


def ambiente_novo():
    """Ambiente pra abrir outro .exe nosso: sem isto o novo pensa que é "filho" deste e usa a pasta
    temporária deste (que some quando este fecha) - era por isso que a versão nova não abria depois de atualizar."""
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for chave in list(env):
        if chave.startswith("_PYI_") or chave == "_MEIPASS2":
            env.pop(chave, None)
    return env


# ---------------------------------------------------------------- vídeo: x264 rápido e com mais qualidade ----------
_h264.MAX_BITRATE = 12_000_000
_h264.DEFAULT_BITRATE = 3_000_000
_vpx.MAX_BITRATE = 6_000_000  # VP8: só pra quem não aceita H.264
_vpx.DEFAULT_BITRATE = 2_500_000
PC_FRACO = (os.cpu_count() or 1) <= 2 or bool(os.environ.get("CASA_PC_FRACO"))  # notebook antigo: menos dados e imagem um pouco menor, pra responder rápido
if PC_FRACO:
    _h264.MAX_BITRATE, _h264.DEFAULT_BITRATE = 2_500_000, 1_500_000
    _vpx.MAX_BITRATE, _vpx.DEFAULT_BITRATE = 2_000_000, 1_200_000


# Placa de vídeo primeiro (NVIDIA, Intel, AMD): comprime a tela sem pesar no processador e com menos atraso.
# Se a placa não tiver ou der erro, cai no x264 (processador), que funciona em qualquer computador.
# No Windows 7 os drivers de vídeo antigos podem travar o codificador da placa (a imagem parava no primeiro quadro):
# lá fica só o processador.
_ACELERADORES = (["h264_nvenc", "h264_qsv", "h264_amf"]
                 if sys.platform == "win32" and sys.getwindowsversion()[:2] >= (6, 2) else [])
_NOME_CODIFICADOR = {"h264_nvenc": "placa de vídeo NVIDIA", "h264_qsv": "placa de vídeo Intel",
                     "h264_amf": "placa de vídeo AMD", "libx264": "processador"}
CODIFICADOR = {"usar_placa": True, "escolhido": None, "ruins": set(), "aviso": None}


# ---------------------------------------------------------------- código de 6 dígitos (app autenticador) ----------
def totp_codigo(segredo, contador):
    k = base64.b32decode(segredo + "=" * (-len(segredo) % 8))
    h = hmac.new(k, struct.pack(">Q", contador), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


def totp_confere(segredo, codigo, ultimo=0):
    """Devolve o contador usado (pra não aceitar o mesmo código duas vezes) ou None."""
    codigo = "".join(ch for ch in str(codigo) if ch.isdigit())
    if len(codigo) != 6 or not segredo:
        return None
    agora = int(time.time() // 30)
    for c in (agora - 1, agora, agora + 1):  # aceita 30 s de diferença no relógio
        if c > ultimo and hmac.compare_digest(totp_codigo(segredo, c), codigo):
            return c
    return None


def _criar_codificador(nome, frame, bitrate):
    c = av.CodecContext.create(nome, "w")
    c.width, c.height = frame.width, frame.height
    c.bit_rate = bitrate
    c.framerate = fractions.Fraction(_h264.MAX_FRAME_RATE, 1)
    c.time_base = fractions.Fraction(1, _h264.MAX_FRAME_RATE)
    c.gop_size = _h264.MAX_FRAME_RATE * 10  # quadro completo só quando o outro lado pede
    c.max_b_frames = 0
    if nome == "h264_nvenc":
        c.pix_fmt = "yuv420p"
        c.options = {"preset": "p1", "tune": "ull", "zerolatency": "1", "rc": "cbr", "delay": "0",
                     "forced-idr": "1", "profile": "baseline"}
    elif nome == "h264_qsv":
        c.pix_fmt = "nv12"
        c.options = {"preset": "veryfast", "async_depth": "1", "look_ahead": "0", "profile": "baseline",
                     "forced_idr": "1"}
    elif nome == "h264_amf":
        c.pix_fmt = "nv12"
        c.options = {"usage": "ultralowlatency", "quality": "speed", "rc": "cbr",
                     "profile": "constrained_baseline"}
    else:
        c.pix_fmt = "yuv420p"
        c.options = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline"}
    c.open()
    return c


def _abrir_codificador(frame, bitrate):
    """Tenta a placa de vídeo e fica com o primeiro que abrir; lembra os que falharam pra não tentar de novo."""
    if CODIFICADOR["escolhido"] and CODIFICADOR["escolhido"] not in CODIFICADOR["ruins"]:
        opcoes = [CODIFICADOR["escolhido"]]
    else:
        opcoes = [n for n in _ACELERADORES if n not in CODIFICADOR["ruins"]] if CODIFICADOR["usar_placa"] else []
    for nome in opcoes + ["libx264"]:
        try:
            c = _criar_codificador(nome, frame, bitrate)
        except Exception as e:
            CODIFICADOR["ruins"].add(nome)
            if nome != "libx264":
                continue
            raise
        if CODIFICADOR["escolhido"] != nome:
            CODIFICADOR["escolhido"] = nome
            CODIFICADOR["aviso"] and CODIFICADOR["aviso"](f"Imagem comprimida pelo(a) {_NOME_CODIFICADOR.get(nome, nome)}.")
        return c


def _zerar(enc):
    """Esquece o codificador atual (o aiortc novo tem reset(); o 1.9, usado no Windows 7, não tem)."""
    if hasattr(enc, "reset"):
        enc.reset()
    else:
        enc.codec = None
        if hasattr(enc, "codec_buffering"):
            enc.codec_buffering = False


def _codificar_rapido(self, frame, force_keyframe=False, target_bitrate=None):
    """Igual ao do aiortc, mas usando a placa de vídeo quando dá, no modo mais rápido e sem limite de 720p.
    Até o aiortc 1.17 a taxa fica em self.target_bitrate; do 1.18 em diante ela vem como argumento."""
    taxa = target_bitrate or self.target_bitrate
    if self.codec and (frame.width != self.codec.width or frame.height != self.codec.height
                       or abs(taxa - self.codec.bit_rate) / self.codec.bit_rate > 0.2):
        _zerar(self)
    if self.codec is None:
        self.codec = _abrir_codificador(frame, taxa)
    if frame.format.name != self.codec.pix_fmt:
        frame = frame.reformat(format=self.codec.pix_fmt)
    frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
    try:
        pacotes = self.codec.encode(frame)
    except Exception:
        if self.codec.name == "libx264":
            raise
        CODIFICADOR["ruins"].add(self.codec.name)  # a placa falhou no meio: volta pro processador
        CODIFICADOR["escolhido"] = None
        _zerar(self)
        self.codec = _abrir_codificador(frame, taxa)
        frame.pict_type = av.video.frame.PictureType.I
        pacotes = self.codec.encode(frame.reformat(format=self.codec.pix_fmt))
    dados = b"".join(bytes(p) for p in pacotes)
    if dados:
        yield from self._split_bitstream(dados)


_h264.H264Encoder._encode_frame = _codificar_rapido


# ---------------------------------------------------------------- configuração ----------
def pasta_config():
    if (MODO_SISTEMA or MODO_SERVICO) and servico:  # protegida: só sistema e administradores
        return servico.pasta_dados()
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
    if not isinstance(cfg.get("recentes"), list):
        cfg["recentes"] = []  # os aparelhos que este computador acessou por último
    cfg.setdefault("atualizar_sozinho", True)
    cfg.setdefault("placa_video", True)
    cfg.setdefault("avisar_telegram", True)  # se o site Casa Conectada roda neste PC, ele avisa no Telegram quem entrou  # comprimir a imagem pela placa de vídeo quando tiver
    cfg.setdefault("ponte", "")  # servidor TURN (opcional), pra redes que bloqueiam conexão direta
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


class TelaTrack(VideoStreamTrack):
    """Antes de liberar o acesso, manda só uma imagem preta pequena; depois, a tela de verdade."""

    def __init__(self, sessao):
        super().__init__()
        self.s = sessao
        self.inicio = None
        self.ultimo = 0.0
        self.preto = None
        self.saiu = self.dormiu = 0.0

    async def recv(self):
        s = self.s
        espera = 1.0 / max(5, s.qps) if s.liberado else 0.5
        agora = time.monotonic()
        if self.inicio is None:
            self.inicio = agora
        falta = self.ultimo + espera - agora
        self.dormiu = max(0.0, falta)
        if falta > 0:
            await asyncio.sleep(falta)
        self.ultimo = time.monotonic()
        quadro = None
        if s.liberado and not MODO_SISTEMA and time.monotonic() - s.conferiu_bloqueio > 2:
            s.conferiu_bloqueio = time.monotonic()
            bloq = await asyncio.get_running_loop().run_in_executor(s.captura, tela_bloqueada)
            if bloq != s.bloqueada:
                s.bloqueada = bloq
                s.mandar({"t": "bloqueada", "sim": bloq})
        if s.liberado:
            try:
                quadro = await self.proximo_quadro(espera)
            except Exception as e:  # tela de bloqueio, etc.: manda preto e avisa uma vez
                s.avisar_erro(str(e))
        if quadro is None:
            if self.preto is None:
                self.preto = av.VideoFrame(320, 180, "yuv420p")
                for p in self.preto.planes:
                    p.update(bytes([0 if p is self.preto.planes[0] else 128]) * p.buffer_size)
            quadro = self.preto
        pts = int((time.monotonic() - self.inicio) * 90000)
        quadro.pts = pts
        quadro.time_base = fractions.Fraction(1, 90000)
        return quadro


    async def proximo_quadro(self, espera):
        """Tela parada não gasta processador: só manda quando algo mudou (ou a cada meio segundo, pra quem acabou de chegar)."""
        s, laco, inicio = self.s, asyncio.get_running_loop(), time.monotonic()
        if self.saiu:  # quanto levou do quadro anterior até agora: captura + compressão + envio
            s.medir(inicio - self.saiu - max(0.0, self.dormiu))
        while True:
            t = time.monotonic()
            quadro = await laco.run_in_executor(s.captura, s.capturar)
            if s.iguais <= 6 or time.monotonic() - inicio > 0.5 or not s.liberado:
                self.saiu = t
                return quadro
            await asyncio.sleep(max(0.005, min(espera, 0.05) - (time.monotonic() - t)))


# ---------------------------------------------------------------- o som do computador ----------
class CapturaSom:
    """Pega o que está tocando no computador (WASAPI "loopback", pelo PyAudioWPatch). Sem ele: silêncio.
    No modo de teste, gera um apito baixinho pra conferir que o som chega do outro lado."""

    def __init__(self):
        self.taxa, self.canais = 48000, 2
        self.buffer = collections.deque()
        self.tamanho = 0
        self.trava = threading.Lock()
        self.parar = threading.Event()
        self.erro = ""
        self.pa = self.stream = None
        threading.Thread(target=self._rodar, daemon=True).start()

    def _guardar(self, dados):
        with self.trava:
            self.buffer.append(dados)
            self.tamanho += len(dados)
            while self.tamanho > self.taxa * 4 // 2:  # no máximo meio segundo guardado (senão o som atrasa)
                self.tamanho -= len(self.buffer.popleft())

    def _rodar(self):
        if ag.modo_teste():
            n, fase = 960, 0.0
            while not self.parar.wait(0.02):
                amostras = array.array("h")
                for _ in range(n):
                    v = int(3000 * math.sin(fase))
                    amostras.extend((v, v))
                    fase += 2 * math.pi * 440 / 48000
                self._guardar(amostras.tobytes())
            return
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            self.erro = "sem o PyAudioWPatch"
            return
        try:
            self.pa = pa = pyaudio.PyAudio()
            wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            saida = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if not saida.get("isLoopbackDevice"):
                for d in pa.get_loopback_device_info_generator():
                    if saida["name"] in d["name"]:
                        saida = d
                        break
            canais = max(1, int(saida["maxInputChannels"]))
            self.taxa = int(saida["defaultSampleRate"])

            def chegou(dados, _n, _info, _status):
                if canais > 2:  # 5.1/7.1: fica com a frente esquerda e direita
                    a = array.array("h", dados)
                    b = array.array("h", bytes(len(a) // canais * 4))
                    b[0::2], b[1::2] = a[0::canais], a[1::canais]
                    dados = b.tobytes()
                elif canais == 1:
                    a = array.array("h", dados)
                    b = array.array("h", bytes(len(a) * 4))
                    b[0::2], b[1::2] = a, a
                    dados = b.tobytes()
                self._guardar(dados)
                return (None, pyaudio.paContinue)
            self.stream = pa.open(format=pyaudio.paInt16, channels=canais, rate=self.taxa, input=True,
                                  input_device_index=saida["index"], frames_per_buffer=self.taxa // 50, stream_callback=chegou)
            self.stream.start_stream()
        except Exception as e:
            self.erro = str(e)[:120]

    def pegar(self, n_bytes):
        with self.trava:
            if self.tamanho < n_bytes:
                return None
            partes, falta = [], n_bytes
            while falta:
                p = self.buffer.popleft()
                if len(p) > falta:
                    self.buffer.appendleft(p[falta:])
                    p = p[:falta]
                partes.append(p)
                falta -= len(p)
            self.tamanho -= n_bytes
            return b"".join(partes)

    def fechar(self):
        self.parar.set()
        try:
            if self.stream:
                self.stream.stop_stream()
                self.stream.close()
            if self.pa:
                self.pa.terminate()
        except Exception:
            pass


class SomTrack(MediaStreamTrack):
    """Manda o som em pedaços de 20 ms; sem som (ou sem permissão), manda silêncio."""
    kind = "audio"

    def __init__(self, sessao):
        super().__init__()
        self.s = sessao
        self.inicio = None
        self.amostras = 0
        self.mudo = 0
        self.captura = None

    async def recv(self):
        s = self.s
        quer = s.liberado and s.perm.get("som") and not s.encerrada
        if quer and self.captura is None:
            self.captura = CapturaSom()
        elif not quer and self.captura is not None:
            self.captura.fechar()
            self.captura = None
        taxa = self.captura.taxa if self.captura else 48000
        n = taxa // 50
        if self.inicio is None:
            self.inicio = time.monotonic()
        falta = self.inicio + self.amostras / taxa - time.monotonic()
        if falta > 0:
            await asyncio.sleep(falta)
        elif falta < -0.5:  # ficou muito pra trás (computador ocupado): recomeça a contagem
            self.inicio, self.amostras = time.monotonic(), 0
        dados = self.captura.pegar(n * 4) if self.captura else None
        self.mudo = 0 if dados else self.mudo + 1
        while self.mudo > 100 and not dados and not s.encerrada:  # 2 s de silêncio: para de mandar até ter som de novo
            await asyncio.sleep(0.05)
            quer = s.liberado and s.perm.get("som")
            if (self.captura is None) == bool(quer):
                break  # ligou ou desligou o som: o próximo pedido resolve
            dados = self.captura.pegar(n * 4) if self.captura else None
            self.amostras = max(self.amostras, int((time.monotonic() - self.inicio) * taxa) // n * n)
        if dados:
            self.mudo = 0
        quadro = av.AudioFrame(format="s16", layout="stereo", samples=n)
        quadro.planes[0].update(dados or bytes(n * 4))
        quadro.sample_rate = taxa
        quadro.pts = self.amostras
        quadro.time_base = fractions.Fraction(1, taxa)
        self.amostras += n
        return quadro

    def stop(self):
        if self.captura is not None:
            self.captura.fechar()
            self.captura = None
        super().stop()


def tela_bloqueada():
    """True quando o Windows está na tela de bloqueio, no Ctrl+Alt+Del ou numa janela de administrador
    (a "área de trabalho segura", que um programa comum não consegue ver)."""
    if sys.platform != "win32":
        return False
    import ctypes
    u = ctypes.windll.user32
    h = u.OpenInputDesktop(0, False, 0x0001)
    if not h:
        return True
    try:
        buf = ctypes.create_unicode_buffer(64)
        u.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), None)
        return buf.value.lower() != "default"
    finally:
        u.CloseDesktop(h)


class SessaoRemota:
    def __init__(self, app, origem, oferta):
        self.app, self.origem, self.oferta = app, origem, oferta
        self.sid = str(oferta.get("sessao", ""))[:32]
        self.quem = str(oferta.get("nome", "Alguém"))[:40] or "Alguém"
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=app.servidores_ice()))
        self.canal = None
        self.liberado = False
        self.como = ""
        self.nonce = secrets.token_hex(16)
        self.erros_senha = 0
        self.qps = int(app.cfg.get("qps", 30))
        self.teto = QUALIDADES["rapida"] if PC_FRACO else max(QUALIDADES.values())
        self.maximo = min(QUALIDADES.get(app.cfg.get("qualidade"), QUALIDADES["normal"]), self.teto)
        self.bruto_antes, self.iguais, self.gasto = None, 0, collections.deque(maxlen=20)
        self.fila_eventos, self.entregando = [], False
        self.mouse = concurrent.futures.ThreadPoolExecutor(max_workers=1)  # o mouse não espera a foto da tela terminar
        self.perm = dict(app.cfg["permissoes"])
        self.monitor = 0
        self.controles = {}  # número do controle -> ControleVirtual
        self.aviso_controle = False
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
        self.cancelar_pergunta = threading.Event()  # entrou com a senha enquanto a pergunta estava na tela
        self.perguntando = False
        self.ficha = ""  # deixa voltar sozinho se a conexão cair
        self.bloqueada = False
        self.conferiu_bloqueio = 0.0
        self.baixando = set()

    # --- captura (roda sempre na mesma thread)
    def seguir_area_de_trabalho(self):
        """Como sistema: o fio da captura vai pra área de trabalho que está na tela (normal, bloqueio, UAC)."""
        if not MODO_SISTEMA:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.OpenInputDesktop.restype = wintypes.HANDLE
        u.SetThreadDesktop.argtypes = [wintypes.HANDLE]
        u.CloseDesktop.argtypes = [wintypes.HANDLE]
        u.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID]
        h = u.OpenInputDesktop(0, False, 0x10000000)  # GENERIC_ALL
        if not h:
            return
        buf = ctypes.create_unicode_buffer(64)
        u.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), None)
        if buf.value == getattr(self, "area_atual", None):
            u.CloseDesktop(h)
            return
        with self.trava_tela:
            if self.tela:
                self.tela.fechar()  # os "DCs" da tela são da área de trabalho antiga
                self.tela = None
        if u.SetThreadDesktop(h):
            antiga = getattr(self, "alca_area", None)
            self.area_atual, self.alca_area = buf.value, h
            if antiga:
                u.CloseDesktop(antiga)
            self.app.registrar(f"Área de trabalho na tela: {buf.value}", so_arquivo=True)
            self.mandar({"t": "area_trabalho", "nome": buf.value})
        else:
            u.CloseDesktop(h)

    def preparar_tela(self):
        """Abre a tela e o mouse/teclado (sempre no fio da captura)."""
        self.seguir_area_de_trabalho()
        with self.trava_tela:
            if self.tela is None:
                classe = ag.TelaTeste if ag.modo_teste() or ag.TelaReal is None else ag.TelaReal
                self.tela = classe(self.monitor)
                self.entrada = (ag.EntradaTeste if ag.modo_teste() or ag.EntradaReal is None else ag.EntradaReal)(self.tela)

    def capturar(self):
        self.preparar_tela()
        with self.trava_tela:
            tela = self.tela
            bruto = tela.capturar()
            ow, oh = ag.tamanho_saida(tela.w, tela.h, self.maximo)
            chave = (ow, oh, self.monitor)
            if self.bruto_antes is not None and self.bruto_antes[0] == chave and self.bruto_antes[1] == bruto:
                self.iguais += 1
            else:
                self.iguais = 0
            if self.iguais > 1 and self.bruto_antes[2] is not None:  # igualzinha: nem converte de novo
                return self.bruto_antes[2]
            quadro = ag.quadro_de_bgra(av, bruto, tela.w, tela.h, ow, oh, rapido=PC_FRACO)
            self.bruto_antes = (chave, bruto, quadro)
            return quadro

    def medir(self, segundos):
        """Se este computador não está dando conta, diminui a imagem: melhor menor do que travando."""
        if self.iguais or segundos <= 0:
            return
        self.gasto.append(segundos)
        if len(self.gasto) == self.gasto.maxlen and sorted(self.gasto)[10] > 0.075:
            menor = [q for q in sorted(QUALIDADES.values()) if q < self.maximo]
            if menor:
                self.teto = self.maximo = menor[-1]
                self.app.registrar(f"Imagem diminuída pra {self.maximo} pra não travar.", so_arquivo=True)
            self.gasto.clear()

    async def entregar_eventos(self, lista):
        """Junta os movimentos do mouse que chegaram enquanto o anterior era feito: vai direto pro lugar mais novo."""
        self.fila_eventos.extend(lista)
        if self.entregando:
            return
        self.entregando = True
        try:
            while self.fila_eventos:
                lote, self.fila_eventos = self.fila_eventos, []
                limpo = []
                for e in lote:
                    if limpo and e.get("t") == "mouse" and e.get("a") == "move" and limpo[-1].get("t") == "mouse" and limpo[-1].get("a") == "move":
                        limpo[-1] = e
                    else:
                        limpo.append(e)
                fio = self.captura if MODO_SISTEMA or self.entrada is None else self.mouse
                for i in range(0, len(limpo), 80):
                    await asyncio.get_running_loop().run_in_executor(fio, self.executar_eventos, limpo[i:i + 80])
        except RuntimeError:
            pass  # a sessão acabou no meio
        finally:
            self.entregando = False

    def executar_eventos(self, lista):
        """No fio da captura (o mesmo da tela): como sistema, o mouse e o teclado vão pra área de trabalho certa."""
        if MODO_SISTEMA or self.entrada is None:
            self.preparar_tela()
        if self.entrada is not None:
            sessao_fake = ag.SessaoTela.__new__(ag.SessaoTela)
            sessao_fake.entrada = self.entrada
            ag.SessaoTela.eventos(sessao_fake, lista)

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
                         "pede_senha": bool(self.app.cfg.get("chave")),
                         "pede_codigo": bool(self.app.cfg.get("chave") and self.app.cfg.get("totp")), "monitores": ag.listar_monitores(), "versao": VERSAO,
                         "macs": self.app.macs(), "fraco": PC_FRACO, "recursos": ["som", "pegar_arquivos", "energia", "ficha", "chat", "bloqueio"] + (["ctrl_alt_del"] if MODO_SISTEMA else [])
                         + (["gamepad"] if controle_virtual is not None and sys.platform == "win32" else [])})

        @pc.on("connectionstatechange")
        async def ao_estado():
            if pc.connectionState in ("failed", "closed"):
                await self.encerrar("a conexão caiu")

        await pc.setRemoteDescription(RTCSessionDescription(sdp=self.oferta["sdp"], type="offer"))
        # H.264 só se o outro lado aceitar (alguns navegadores só têm VP8)
        aceita_h264 = " H264/" in self.oferta["sdp"].upper()
        h264 = [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/H264"] if aceita_h264 else []
        if not aceita_h264:
            if PC_FRACO:  # VP8 é todo no processador: em PC fraco, tela um pouco menor pra não engasgar
                self.teto = QUALIDADES["fluida"]
                self.maximo = min(self.maximo, self.teto)
            self.app.registrar(f"{self.quem} não aceita H.264: imagem em VP8.", so_arquivo=True)
        for t in pc.getTransceivers():
            if t.kind == "audio":
                t.sender.replaceTrack(SomTrack(self))
                t.direction = "sendonly"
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
            if any(e.get("t") == "atalho" and e.get("nome") == "ctrl_alt_del" for e in lista):
                lista = [e for e in lista if not (e.get("t") == "atalho" and e.get("nome") == "ctrl_alt_del")]
                ok = bool(MODO_SISTEMA and servico and servico.pedir_ctrl_alt_del())
                self.mandar({"t": "aviso", "texto": "Ctrl+Alt+Del mandado." if ok else
                             "Ctrl+Alt+Del só dá com o modo serviço ligado no computador (Configurações > Segurança)."})
            if lista:
                await self.entregar_eventos(lista)
        elif t == "gamepad":
            self.usar_controle(m)
        elif t == "gamepad_fim":
            c = self.controles.pop(int(m.get("i", 0)) if str(m.get("i", "0")).isdigit() else 0, None)
            if c:
                c.fechar()
        elif t == "monitor":
            self.trocar_monitor(m.get("n", 0))
        elif t == "qualidade":
            self.maximo = min(QUALIDADES.get(m.get("q"), self.maximo), self.teto)
            self.qps = max(5, min(60, int(m.get("qps", self.qps))))
        elif t == "copiar":
            if self.perm.get("area"):
                self.mandar({"t": "area", "texto": ag.ler_area()[:100000]})
            else:
                self.mandar({"t": "negado", "texto": "O dono do computador não liberou copiar e colar."})
        elif t == "colar":
            ok = bool(self.perm.get("area")) and ag.escrever_area(str(m.get("texto", ""))[:100000])
            if ok and m.get("e_colar") and self.perm.get("controle"):
                await self.entregar_eventos([{"t": "atalho", "nome": "ctrl_v"}])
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
        elif t == "lista":
            if self.perm.get("arquivos"):
                self.mandar(await asyncio.get_running_loop().run_in_executor(None, listar_pasta, str(m.get("caminho", ""))))
            else:
                self.mandar({"t": "negado", "texto": "O dono do computador não liberou arquivos."})
        elif t == "baixar":
            if self.perm.get("arquivos"):
                asyncio.ensure_future(self.enviar_arquivo(str(m.get("caminho", ""))))
            else:
                self.mandar({"t": "negado", "texto": "O dono do computador não liberou arquivos."})
        elif t == "cancelar_baixar":
            self.baixando.discard(str(m.get("id", "")))
        elif t == "energia":
            acao = m.get("acao")
            if not self.perm.get("bloquear"):
                self.mandar({"t": "negado", "texto": "O dono do computador não liberou bloquear, suspender, reiniciar ou desligar."})
            elif acao in ("suspender", "reiniciar", "desligar"):
                self.app.historia(f"{self.quem} pediu pra {acao} o computador")
                self.mandar({"t": "energia_ok", "acao": acao})
                asyncio.get_running_loop().call_later(1.5, energia, acao)
        elif t == "chat":
            texto = str(m.get("texto", "")).strip()[:2000]
            if texto:
                self.chat.append({"eu": False, "texto": texto, "quando": time.strftime("%H:%M")})
                self.chat_novas += 1
                self.app.chegou_chat(self, texto)
        elif t == "sair":
            await self.encerrar("quem acessava saiu")

    async def enviar_arquivo(self, caminho):
        """Manda um arquivo do computador pra quem está acessando (em pedaços, sem encher a conexão)."""
        fid = secrets.token_hex(8)
        try:
            caminho = os.path.abspath(caminho)
            if not os.path.isfile(caminho):
                raise OSError("não é um arquivo")
            tamanho = os.path.getsize(caminho)
            if tamanho > 2 * 1024 ** 3:
                raise OSError("é maior que 2 GB")
            f = open(caminho, "rb")
        except OSError as e:
            self.mandar({"t": "baixado", "id": fid, "ok": False, "motivo": str(e)[:120]})
            return
        self.baixando.add(fid)
        self.app.historia(f"{self.quem} pegou o arquivo {os.path.basename(caminho)}")
        self.mandar({"t": "baixando", "id": fid, "nome": os.path.basename(caminho), "tamanho": tamanho})
        cab = bytes.fromhex(fid)
        loop = asyncio.get_running_loop()
        ok = True
        try:
            while ok:
                bloco = await loop.run_in_executor(None, f.read, 262144)
                if not bloco:
                    break
                for i in range(0, len(bloco), 16384):
                    c = self.canal
                    while c is not None and c.readyState == "open" and c.bufferedAmount > 2 * 1024 * 1024 and fid in self.baixando:
                        await asyncio.sleep(0.01)
                    if self.encerrada or fid not in self.baixando or c is None or c.readyState != "open":
                        ok = False
                        break
                    c.send(cab + bloco[i:i + 16384])
        finally:
            f.close()
            self.baixando.discard(fid)
        self.mandar({"t": "baixado", "id": fid, "ok": ok})

    def enviar_chat(self, texto):
        texto = str(texto).strip()[:2000]
        if texto:
            self.chat.append({"eu": True, "texto": texto, "quando": time.strftime("%H:%M")})
            self.mandar({"t": "chat", "texto": texto, "nome": self.app.cfg["nome"]})

    async def entrar(self, m):
        if self.liberado:
            self.mandar({"t": "liberado", "permissoes": self.perm})
            return
        guardada = self.app.usar_ficha(str(m.get("ficha", "")))
        if guardada:  # a conexão tinha caído há pouco: volta com as mesmas permissões, sem perguntar de novo
            self.perm = dict(guardada["perm"])
            self.liberar("voltou depois de cair")
            return
        chave = self.app.cfg.get("chave", "")
        prova = str(m.get("prova", ""))
        if chave and prova:
            certa = hmac.new(bytes.fromhex(chave), self.nonce.encode(), hashlib.sha256).hexdigest()
            segredo = self.app.cfg.get("totp")
            usado = None
            if hmac.compare_digest(certa, prova) and segredo:
                if not str(m.get("codigo", "")).strip():
                    self.mandar({"t": "pede_codigo", "nonce": self.nonce})  # senha certa: falta o código
                    return
                usado = totp_confere(segredo, m.get("codigo"), int(self.app.cfg.get("totp_ultimo", 0)))
            if hmac.compare_digest(certa, prova) and (not segredo or usado):
                if usado:
                    self.app.cfg["totp_ultimo"] = usado
                    salvar_config(self.app.cfg)
                self.cancelar_pergunta.set()
                self.liberar("com a senha e o código" if usado else "com a senha")
                return
            self.erros_senha += 1
            errou_codigo = hmac.compare_digest(certa, prova)
            self.app.historia(f"Código errado de {self.quem}" if errou_codigo else f"Senha errada de {self.quem}")
            if self.erros_senha >= 3:
                self.mandar({"t": "recusado", "motivo": "Errou a senha ou o código 3 vezes."})
                await self.encerrar("senha errada")
                return
            await asyncio.sleep(1.5 * self.erros_senha)  # devagar pra ninguém ficar chutando
            self.nonce = secrets.token_hex(16)
            self.mandar({"t": "codigo_errado" if errou_codigo else "senha_errada", "nonce": self.nonce})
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
        aliviar_windows(self, True)
        self.como = como
        self.inicio = time.time()
        self.ficha = self.app.nova_ficha(self)
        self.mandar({"t": "liberado", "monitores": ag.listar_monitores(), "permissoes": self.perm,
                     "qualidade": self.app.cfg.get("qualidade"), "ficha": self.ficha})
        self.app.historia(f"{self.quem} entrou ({como})")
        self.app.sessao_mudou()
        if self.app.cfg.get("avisar_telegram", True):
            self.chave_fim = secrets.token_urlsafe(18)
            threading.Thread(target=self.app.avisar_site, args=(self, como), daemon=True).start()

    def usar_controle(self, m):
        if not self.perm.get("controle") or controle_virtual is None:
            return
        try:
            i = max(0, min(3, int(m.get("i", 0))))
        except (TypeError, ValueError):
            return
        c = self.controles.get(i)
        if c is None:
            if self.aviso_controle:
                return
            try:
                c = self.controles[i] = controle_virtual.ControleVirtual()
                self.app.historia(f"{self.quem} plugou um controle de videogame (nº {i + 1})")
                self.mandar({"t": "aviso", "texto": f"Controle {i + 1} plugado no computador."})
            except OSError as e:
                self.aviso_controle = True
                self.mandar({"t": "aviso", "texto": str(e)})
                return
        try:
            c.atualizar(m)
        except OSError:
            pass

    async def encerrar(self, motivo):
        if self.encerrada:
            return
        self.encerrada = True
        for c in list(self.controles.values()):
            c.fechar()
        self.controles.clear()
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
        self.mouse.shutdown(wait=False)
        aliviar_windows(self, False)
        for f, _c in self.arquivos.values():
            try:
                f.close()
            except OSError:
                pass
        try:
            await self.pc.close()
        except Exception:
            pass
        self.baixando.clear()
        if self.liberado:
            minutos = int((time.time() - self.inicio) // 60)
            self.app.historia(f"{self.quem} saiu depois de {minutos} min ({motivo})")
            # se só caiu, deixa voltar sozinho por 3 minutos; se o dono encerrou ou a pessoa saiu, não
            self.app.soltar_ficha(self.ficha, manter=motivo in ("a conexão caiu", "reconectou", "não conectou"))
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


def calar_aviso_do_edge(perfil):
    """No Windows 7 o Edge põe uma tarja "não é mais compatível com esta versão do Windows" em cima da janela.
    Desliga só no perfil da nossa janela (o Edge da pessoa não muda)."""
    if sys.platform != "win32" or sys.getwindowsversion()[:2] >= (10, 0):
        return
    arq = os.path.join(perfil, "Local State")
    try:
        d = {}
        if os.path.exists(arq):
            with open(arq, encoding="utf-8") as f:
                d = json.load(f)
        b = d.setdefault("browser", {})
        if b.get("suppress_unsupported_os_warning") is True:
            return
        b["suppress_unsupported_os_warning"] = True
        os.makedirs(perfil, exist_ok=True)
        with open(arq + ".cc", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(arq + ".cc", arq)
    except (OSError, ValueError, AttributeError):
        pass  # é só a tarja


def abrir_janela_app(url, largura=1120, altura=740, nome="principal", titulo="Casa Conectada Acesso"):
    """Abre a página na janela própria do programa. Sem o componente da Microsoft (Windows 7 novo), usa o Edge até ele instalar."""
    if sys.platform == "win32" and janela is not None and not MODO_SISTEMA:
        try:
            if janela.abrir(nome, url, titulo, largura, altura, os.path.join(pasta_config(), "janela-propria"),
                            lambda: abrir_janela_edge(url, largura, altura)):
                return
            preparar_janela_propria()
        except Exception as e:
            janela.registrar(f"Janela própria: {e!r}")
    elif MODO_SISTEMA and servico and janela is not None and getattr(sys, "frozen", False) and janela.versao_do_motor():
        if servico.abrir_como_usuario(f'"{sys.executable}" --janela "{url}" {largura} {altura}') is not False:
            return
    abrir_janela_edge(url, largura, altura)
    if sys.platform == "win32" and janela is not None and not MODO_SISTEMA:
        threading.Thread(target=janela.vestir_janela_do_edge, args=("Casa Conectada",), daemon=True).start()


_preparando_janela = threading.Lock()


def preparar_janela_propria():
    """Uma vez por vez que o programa abre: instala em segundo plano o componente que desenha a nossa janela."""
    if not _preparando_janela.acquire(blocking=False):
        return

    def instalar():
        janela.registrar("Janela própria: instalando o componente da Microsoft (uma vez só, leva uns minutos)...")
        if janela.instalar_motor(pasta_config()):
            janela.registrar("Janela própria pronta: feche esta janela e abra o programa de novo.")
    threading.Thread(target=instalar, daemon=True).start()


def abrir_janela_edge(url, largura=1120, altura=740):
    if MODO_SISTEMA and servico:  # nunca abre navegador como sistema: abre como quem está logado
        edge = achar_edge()
        if edge:
            servico.abrir_como_usuario(f'"{edge}" --app={url} --window-size={largura},{altura} --no-first-run --no-default-browser-check')
        return
    edge = achar_edge() if sys.platform == "win32" else ""
    if edge:
        calar_aviso_do_edge(os.path.join(pasta_config(), "janela"))
        try:
            subprocess.Popen([edge, f"--app={url}", f"--window-size={largura},{altura}",
                              "--user-data-dir=" + os.path.join(pasta_config(), "janela"),
                              "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"],
                             creationflags=0x08000000)
            return
        except OSError:
            pass
    webbrowser.open(url)


def definir_iniciar_windows(ligar, alvo=None):
    if sys.platform != "win32" or MODO_SISTEMA or MODO_SERVICO:
        return
    import winreg
    chave = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
    try:
        if ligar:
            if getattr(sys, "frozen", False):
                cmd = f'"{alvo or sys.executable}" --segundo-plano'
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


# ---------------------------------------------------------------- arquivos do computador ----------
def pastas_conhecidas():
    casa = os.path.expanduser("~")
    lista = []
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

        def pasta(guid_txt):  # pega o lugar certo mesmo com OneDrive ou pasta mudada
            import uuid
            u = uuid.UUID(guid_txt)
            g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            ptr = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(ptr)) == 0:
                valor = ptr.value
                ctypes.windll.ole32.CoTaskMemFree(ptr)
                return valor
            return ""
        for nome, guid in (("Área de Trabalho", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
                           ("Documentos", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
                           ("Downloads", "374DE290-123F-4565-9164-39C4925E467B"),
                           ("Imagens", "33E28130-4E1E-4676-835A-98395C3BC3BB"),
                           ("Vídeos", "18989B1D-99B5-455B-841C-AB7C74E4DDFC"),
                           ("Músicas", "4BD8D571-6D19-48D3-BE97-422220080E43")):
            try:
                c = pasta(guid)
            except Exception:
                c = ""
            if c and os.path.isdir(c):
                lista.append({"nome": nome, "caminho": c, "pasta": True})
        lista.append({"nome": "Pasta do usuário", "caminho": casa, "pasta": True})
        for letra in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            if os.path.exists(letra + ":\\"):
                lista.append({"nome": f"Disco {letra}:", "caminho": letra + ":\\", "pasta": True})
    else:
        lista.append({"nome": "Pasta do usuário", "caminho": casa, "pasta": True})
        lista.append({"nome": "Raiz (/)", "caminho": "/", "pasta": True})
    return lista


def listar_pasta(caminho):
    """O que tem numa pasta (pastas primeiro). Sem caminho: os lugares mais usados e os discos."""
    if not caminho:
        return {"t": "lista", "caminho": "", "pai": None, "itens": pastas_conhecidas()}
    try:
        caminho = os.path.abspath(caminho)
        itens = []
        with os.scandir(caminho) as it:
            for e in it:
                if e.name.startswith((".", "$")) or e.name.lower() in ("desktop.ini", "thumbs.db", "ntuser.dat"):
                    continue
                try:
                    pasta = e.is_dir()
                    st = e.stat()
                except OSError:
                    continue
                itens.append({"nome": e.name, "caminho": e.path, "pasta": pasta, "tamanho": 0 if pasta else st.st_size,
                              "data": int(st.st_mtime)})
                if len(itens) >= 2000:
                    break
        itens.sort(key=lambda i: (not i["pasta"], i["nome"].casefold()))
        pai = os.path.dirname(caminho)
        return {"t": "lista", "caminho": caminho, "pai": "" if pai == caminho else pai, "itens": itens}
    except OSError as e:
        return {"t": "lista", "caminho": caminho, "erro": "Não deu pra abrir essa pasta: " + (e.strerror or str(e))[:80],
                "pai": os.path.dirname(caminho), "itens": []}


def energia(acao):
    """Suspender, reiniciar ou desligar este computador (pedido de quem está acessando, se o dono deixou)."""
    if ag.modo_teste() or sys.platform != "win32":
        print("energia (teste):", acao, flush=True)
        return
    import ctypes
    if acao == "suspender":
        ctypes.windll.powrprof.SetSuspendState(False, True, False)
    elif acao in ("reiniciar", "desligar"):
        subprocess.Popen(["shutdown", "/r" if acao == "reiniciar" else "/s", "/t", "8", "/c",
                          f"{NOME_APP}: pedido pra {acao} de quem está acessando."], creationflags=0x08000000)


# ---------------------------------------------------------------- instalar, atalhos, atualizar sozinho ----------
def pasta_instalacao():
    return os.path.join(os.environ.get("LOCALAPPDATA") or pasta_config(), "CasaConectadaAcesso")


def exe_instalado():
    if MODO_SISTEMA:  # no modo serviço o programa fica em Arquivos de Programas (só administrador muda)
        return sys.executable
    return os.path.join(pasta_instalacao(), NOME_EXE)


def rodar_powershell(comando, ambiente=None, espera=60):
    env = dict(os.environ)
    env.update(ambiente or {})
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", comando],
                          capture_output=True, text=True, timeout=espera, env=env, creationflags=0x08000000)


def criar_atalhos(alvo):
    """Atalho na Área de Trabalho e no Menu Iniciar (o caminho vai por variável, sem montar comando com texto)."""
    if sys.platform != "win32":
        return False
    cmd = ("$w = New-Object -ComObject WScript.Shell; "
           "foreach ($pasta in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { "
           "  if (-not $pasta) { continue }; "
           "  $a = $w.CreateShortcut((Join-Path $pasta 'Casa Conectada Acesso.lnk')); "
           "  $a.TargetPath = $env:CC_ALVO; $a.WorkingDirectory = (Split-Path $env:CC_ALVO); "
           "  $a.IconLocation = $env:CC_ALVO + ',0'; $a.Description = 'Casa Conectada Acesso'; $a.Save() }")
    try:
        return rodar_powershell(cmd, {"CC_ALVO": alvo}).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def apagar_atalhos():
    if sys.platform != "win32":
        return
    cmd = ("foreach ($pasta in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { "
           "  $a = Join-Path $pasta 'Casa Conectada Acesso.lnk'; if (Test-Path $a) { Remove-Item $a -Force } }")
    try:
        rodar_powershell(cmd)
    except (OSError, subprocess.SubprocessError):
        pass


def instalar_se_preciso(cfg):
    """Rodando o .exe baixado (fora da pasta do programa): copia pra pasta do programa, cria os atalhos e abre de lá.
    Devolve True se abriu a cópia instalada (aí esta aqui fecha)."""
    if not (CONGELADO and sys.platform == "win32"):
        return False
    destino = exe_instalado()
    if os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(destino):
        if not cfg.get("atalhos_feitos"):
            cfg["atalhos_feitos"] = criar_atalhos(destino)
            salvar_config(cfg)
        return False
    try:
        os.makedirs(pasta_instalacao(), exist_ok=True)
        if os.path.exists(destino):  # tem uma versão antiga parada: tira do caminho (se estiver rodando, só renomeia)
            velho = destino + ".velho"
            try:
                if os.path.exists(velho):
                    os.remove(velho)
            except OSError:
                pass
            os.replace(destino, velho)
        shutil.copy2(sys.executable, destino + ".novo")
        os.replace(destino + ".novo", destino)
    except OSError:
        return False
    cfg["atalhos_feitos"] = criar_atalhos(destino)
    salvar_config(cfg)
    if cfg.get("iniciar_windows"):
        definir_iniciar_windows(True, destino)
    subprocess.Popen([destino] + [a for a in sys.argv[1:] if a != "--segundo-plano"], creationflags=DETACHED, close_fds=True,
                     env=ambiente_novo())
    return True


def limpar_versao_velha():
    for nome in (exe_instalado() + ".velho", exe_instalado() + ".baixando"):
        for _ in range(10):
            try:
                if os.path.exists(nome):
                    os.remove(nome)
                break
            except OSError:
                time.sleep(1)  # a versão antiga ainda está fechando


class Atualizador:
    """Confere no GitHub se tem versão nova e se troca sozinho (só o .exe instalado; espera ninguém estar acessando)."""

    def __init__(self, prog):
        self.prog = prog
        self.estado = "" if CONGELADO else "Rodando pelo código: a atualização é pelo git."
        self.nova = ""
        self.agora = threading.Event()
        self.ocupado = False

    def rodar(self):
        self.agora.wait(60)  # espera 1 minuto depois de abrir, mas "Procurar agora" não precisa esperar
        while not self.prog.parar.is_set():
            if self.prog.cfg.get("atualizar_sozinho", True) or self.agora.is_set():
                self.conferir()
            self.agora.clear()
            self.agora.wait(6 * 3600)

    def conferir(self):
        if not CONGELADO or sys.platform != "win32" or self.ocupado:
            return
        self.ocupado = True
        try:
            self.estado = "Procurando versão nova..."
            pedido = urllib.request.Request(REPO_API, headers={"User-Agent": f"CasaConectadaAcesso/{VERSAO}",
                                                               "Accept": "application/vnd.github+json"})
            lancamentos = [r for r in json.load(urllib.request.urlopen(pedido, timeout=20))
                           if str(r.get("tag_name", "")).startswith("acesso-v") and not r.get("draft") and not r.get("prerelease")]
            info = max(lancamentos, key=lambda r: rede.versao_tupla(r["tag_name"])) if lancamentos else {}
            tag = str(info.get("tag_name", ""))
            if not tag or rede.versao_tupla(tag) <= rede.versao_tupla(VERSAO):
                self.estado = "Você está na versão mais nova."
                return
            arq = next((a for a in info.get("assets", []) if a.get("name") == ARQUIVO_ATUALIZACAO), None)
            if not arq:
                self.estado = "Versão nova sem o programa ainda; tento de novo mais tarde."
                return
            self.nova = tag.replace("acesso-v", "")
            while any(s.liberado for s in self.prog.sessoes.values()):
                self.estado = f"Versão {self.nova} pronta pra baixar: espero ninguém estar acessando."
                time.sleep(30)
            self.estado = f"Baixando a versão {self.nova}..."
            destino = exe_instalado() + ".baixando"
            h = hashlib.sha256()
            total = 0
            url = str(arq.get("browser_download_url", ""))
            if not url.startswith("https://github.com/joaovitor6002/casa-conectada/releases/download/"):
                raise ValueError("endereço de download estranho")
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "CasaConectadaAcesso"}), timeout=60) as r, \
                    open(destino, "wb") as f:
                while True:
                    bloco = r.read(1 << 20)
                    if not bloco:
                        break
                    h.update(bloco)
                    f.write(bloco)
                    total += len(bloco)
            esperado = str(arq.get("digest", ""))
            if total != int(arq.get("size", -1)) or (esperado.startswith("sha256:") and h.hexdigest() != esperado[7:]):
                os.remove(destino)
                raise ValueError("o arquivo baixado veio diferente do publicado")
            self.trocar(destino)
        except Exception as e:
            self.estado = "Não deu pra procurar atualização agora: " + str(e)[:100]
        finally:
            self.ocupado = False

    def trocar(self, baixado):
        """Troca o .exe (o que está rodando pode ser renomeado, não apagado) e abre o novo."""
        destino = exe_instalado()
        rodando_instalado = os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(destino)
        velho = destino + ".velho"
        try:
            if os.path.exists(velho):
                os.remove(velho)
        except OSError:
            velho = destino + f".velho{int(time.time())}"
        if os.path.exists(destino):
            os.replace(destino, velho)
        os.replace(baixado, destino)
        self.prog.historia(f"Atualizado pra versão {self.nova}.")
        self.estado = f"Atualizado pra {self.nova}: abrindo a versão nova..."
        if not rodando_instalado:
            return
        self.prog.desligar_para_trocar()
        if MODO_SISTEMA:
            os._exit(0)  # o serviço abre a versão nova em 2 segundos
        args = ["--atualizou"] + (["--segundo-plano"] if time.time() - self.prog.ultima_visita_ui > 10 else [])
        subprocess.Popen([destino] + args, creationflags=DETACHED, close_fds=True, env=ambiente_novo())
        os._exit(0)


# ---------------------------------------------------------------- deixar o computador ser ligado pela rede ----------
SCRIPT_PREPARAR = r"""
$ErrorActionPreference = 'Continue'
$saida = @{}
try {
  $placas = Get-NetAdapter -Physical | Where-Object { $_.MediaType -eq '802.3' -or $_.PhysicalMediaType -match '802.3' }
  $nomes = @()
  foreach ($p in $placas) {
    try { Set-NetAdapterPowerManagement -Name $p.Name -WakeOnMagicPacket Enabled -ErrorAction Stop } catch {}
    try { powercfg /deviceenablewake "$($p.InterfaceDescription)" | Out-Null } catch {}
    Get-NetAdapterAdvancedProperty -Name $p.Name -ErrorAction SilentlyContinue |
      Where-Object { $_.DisplayName -match 'Magic|Wake.?On.?Lan|WOL|Shutdown Wake' } |
      ForEach-Object {
        $ativado = $_.ValidDisplayValues | Where-Object { $_ -match '^(Enabled|Ativad|Habilitad|On)' } | Select-Object -First 1
        if ($ativado) { try { Set-NetAdapterAdvancedProperty -Name $p.Name -DisplayName $_.DisplayName -DisplayValue $ativado -ErrorAction Stop } catch {} }
      }
    $nomes += $p.Name
  }
  $saida.placas = $nomes
} catch { $saida.erro_placas = "$_" }
if ($env:CC_RAPIDA -eq '1') {
  try { New-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled -Value 0 -PropertyType DWord -Force | Out-Null; $saida.rapida = 'desligada' } catch { $saida.erro_rapida = "$_" }
}
if ($env:CC_SEMSENHA -eq '1') {
  try { powercfg /SETACVALUEINDEX SCHEME_CURRENT SUB_NONE CONSOLELOCK 0; powercfg /SETDCVALUEINDEX SCHEME_CURRENT SUB_NONE CONSOLELOCK 0; powercfg /SETACTIVE SCHEME_CURRENT; $saida.senha_ao_acordar = 'nao' } catch { $saida.erro_senha = "$_" }
}
$saida | ConvertTo-Json -Compress | Set-Content -Path $env:CC_RESULTADO -Encoding UTF8
"""


def preparar_para_ligar(desligar_rapida=True, sem_senha_ao_acordar=False):
    """Liga o "acordar pela rede" na placa de cabo e (se pedir) desliga a inicialização rápida do Windows.
    Precisa de administrador: o Windows mostra a pergunta (UAC) e a pessoa aceita."""
    if sys.platform != "win32":
        return {"ok": False, "erro": "Só no Windows."}
    pasta = os.path.join(pasta_config(), "preparar")
    os.makedirs(pasta, exist_ok=True)
    script, resultado = os.path.join(pasta, "preparar.ps1"), os.path.join(pasta, "resultado.json")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(SCRIPT_PREPARAR)
    if os.path.exists(resultado):
        os.remove(resultado)
    cmd = ("Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
           "@('-NoProfile','-ExecutionPolicy','Bypass','-File', $env:CC_SCRIPT)")
    try:
        r = rodar_powershell(cmd, {"CC_SCRIPT": script, "CC_RESULTADO": resultado, "CC_RAPIDA": "1" if desligar_rapida else "0",
                                   "CC_SEMSENHA": "1" if sem_senha_ao_acordar else "0"}, espera=180)
    except subprocess.TimeoutExpired:
        return {"ok": False, "erro": "Demorou demais."}
    try:
        with open(resultado, encoding="utf-8-sig") as f:
            dados = json.load(f)
        dados["ok"] = True
        return dados
    except (OSError, ValueError):
        return {"ok": False, "erro": "Não aceitaram a pergunta do Windows (ou deu erro)." + (" " + r.stderr[-200:] if r.stderr else "")}


def estado_ligar():
    """O que já está pronto pra ligar pela rede (sem precisar de administrador pra conferir)."""
    info = {"placas": [], "rapida": None}
    if sys.platform != "win32":
        return info
    try:
        cmd = ("$r = @(); foreach ($p in (Get-NetAdapter -Physical)) { $pm = Get-NetAdapterPowerManagement -Name $p.Name -ErrorAction SilentlyContinue; "
               "$r += @{nome=$p.Name; mac=$p.MacAddress; meio=\"$($p.MediaType) $($p.PhysicalMediaType)\"; ligada=\"$($p.Status)\"; "
               "magico=\"$($pm.WakeOnMagicPacket)\"} }; "
               "$h = (Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Power' -ErrorAction SilentlyContinue).HiberbootEnabled; "
               "@{placas=$r; rapida=$h} | ConvertTo-Json -Compress -Depth 4")
        d = json.loads(rodar_powershell(cmd, espera=30).stdout or "{}")
        placas = d.get("placas") or []
        if isinstance(placas, dict):
            placas = [placas]
        for p in placas:
            meio = str(p.get("meio", "")).lower()
            info["placas"].append({"nome": p.get("nome"), "mac": rede.mac_normal(p.get("mac")),
                                   "tipo": "wifi" if ("802.11" in meio or "wireless" in meio) else "cabo",
                                   "ligada": str(p.get("ligada")).lower() == "up", "magico": str(p.get("magico")).lower() == "enabled"})
        info["rapida"] = None if d.get("rapida") is None else bool(d.get("rapida"))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return info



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
        self.parar = threading.Event()
        CODIFICADOR["usar_placa"] = bool(self.cfg.get("placa_video", True))
        CODIFICADOR["aviso"] = self.registrar
        self.fichas = {}  # ficha -> {"quem", "perm", "expira"} (pra voltar sozinho se a conexão cair)
        self._macs = None
        self.placas = []
        self.status = {}  # id -> {"online", "quando", "nome", "versao"} dos aparelhos do catálogo
        self.pings = {}  # connectionId -> id
        self.limitador = rede.Limitador()
        self.ice_cache = (0.0, [])
        self.info_ligar = None
        self.preparando = False
        self.mexendo_servico = False
        self.resultado_servico = None
        self.atualizador = Atualizador(self)
        self.sinal = PontoDeEncontro(PREFIXO + self.cfg["id"], self.receber, self.mudou_estado)

    def iniciar(self):
        threading.Thread(target=self.sinal.rodar, daemon=True).start()
        threading.Thread(target=self.atualizador.rodar, daemon=True).start()
        threading.Thread(target=self.macs, daemon=True).start()
        if self.cfg.get("iniciar_windows") and sys.platform == "win32":
            try:  # o programa pode ter mudado de lugar (instalado/atualizado): aponta pro lugar de agora
                definir_iniciar_windows(True)
            except OSError:
                pass

    # --- endereços das placas de rede (pra ligar este computador pela rede)
    def macs(self):
        if self._macs is None:
            self.placas = rede.placas_de_rede()
            cabo = [p["mac"] for p in self.placas if p["tipo"] == "cabo"]
            self._macs = cabo + [p["mac"] for p in self.placas if p["tipo"] != "cabo"]
        return self._macs

    # --- ponte (TURN): só se a pessoa configurar
    def servidores_ice(self):
        servidores = list(ICE)
        ponte = self.cfg.get("ponte") or {}
        url = str(ponte.get("url", "")).strip() if isinstance(ponte, dict) else ""
        try:
            if url.startswith("https://"):
                quando, lista = self.ice_cache
                if time.time() - quando > 3600 or not lista:
                    dados = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "CasaConectadaAcesso"}), timeout=6))
                    lista = [d for d in (dados if isinstance(dados, list) else dados.get("iceServers", [])) if isinstance(d, dict)]
                    self.ice_cache = (time.time(), lista)
                for d in lista:
                    urls = d.get("urls") or d.get("url")
                    urls = [urls] if isinstance(urls, str) else list(urls or [])
                    urls = [u for u in urls if str(u).startswith(("turn:", "turns:"))]
                    if urls:
                        servidores.append(RTCIceServer(urls=urls, username=d.get("username"), credential=d.get("credential")))
            elif url.startswith(("turn:", "turns:")):
                servidores.append(RTCIceServer(urls=[url], username=ponte.get("usuario") or None, credential=ponte.get("senha") or None))
        except Exception as e:
            self.registrar(f"Ponte (TURN) não respondeu: {e}", so_arquivo=True)
        return servidores

    # --- fichas: quem caiu volta sozinho por 3 minutos, com as mesmas permissões
    def nova_ficha(self, sessao):
        f = secrets.token_hex(16)
        self.fichas[f] = {"quem": sessao.quem, "perm": dict(sessao.perm), "expira": None}
        return f

    def usar_ficha(self, ficha):
        agora = time.time()
        for k in [k for k, v in self.fichas.items() if v["expira"] and v["expira"] < agora]:
            del self.fichas[k]
        if len(ficha) != 32 or ficha not in self.fichas:
            return None
        return self.fichas.pop(ficha)

    def soltar_ficha(self, ficha, manter):
        if ficha in self.fichas:
            if manter:
                self.fichas[ficha]["expira"] = time.time() + 180
            else:
                del self.fichas[ficha]

    # --- aparelhos do catálogo: quem está ligado, e ligar pela rede
    def pingar(self, ids):
        for id_ in ids:
            cid = "ping_" + secrets.token_hex(6)
            self.pings[cid] = id_
            self.sinal.enviar("OFFER", PREFIXO + id_, {"sdp": {"type": "offer", "sdp": "v=0\r\n"}, "type": "media",
                                                         "connectionId": cid, "metadata": {"t": "ping"}, "browser": "casaconectada"})
        if len(self.pings) > 200:
            self.pings = dict(list(self.pings.items())[-100:])

    def ligar_aparelho(self, id_):
        """Manda o pacote mágico daqui (se estiver na mesma casa) e pede pros outros aparelhos ligados mandarem também."""
        item = next((c for c in self.cfg["catalogo"] if c.get("id") == id_), {})
        macs = [m for m in (item.get("macs") or []) if rede.mac_normal(m)]
        if not macs:
            return {"ok": False, "erro": "Ainda não sei o endereço da placa de rede dele. Conecte nele uma vez com ele ligado."}
        n = rede.mandar_pacote_magico(macs)
        pedidos = 0
        for outro, st in self.status.items():
            if outro != id_ and st.get("online"):
                self.sinal.enviar("OFFER", PREFIXO + outro, {"sdp": {"type": "offer", "sdp": "v=0\r\n"}, "type": "media",
                                                               "connectionId": "acordar_" + secrets.token_hex(6),
                                                               "metadata": {"t": "acordar", "macs": macs[:4]}, "browser": "casaconectada"})
                pedidos += 1
        self.historia(f"Pediu pra ligar {item.get('nome') or id_bonito(id_)} pela rede")
        return {"ok": True, "enviados": n, "pedidos": pedidos}

    def confirmar(self, o_que):
        """Como sistema: pergunta na tela do computador (numa janela que outros programas não conseguem clicar)."""
        if not self.nativo:
            return False
        return self.nativo.confirmar(f"Alguém pediu pra {o_que} do Casa Conectada Acesso. Foi você?")

    def ligar_servico(self):
        """Instala o serviço (o Windows pergunta se pode). Depois o programa como sistema fecha esta cópia e fica no lugar."""
        self.mexendo_servico = True
        try:
            if not (servico and CONGELADO):
                self.resultado_servico = {"ok": False, "erro": "Só dá no programa instalado (.exe)."}
                return
            pasta = os.path.join(pasta_config(), "preparar")
            os.makedirs(pasta, exist_ok=True)
            script, resultado = os.path.join(pasta, "servico.ps1"), os.path.join(pasta, "servico.json")
            with open(script, "w", encoding="utf-8-sig") as f:
                f.write(servico.SCRIPT_LIGAR)
            if os.path.exists(resultado):
                os.remove(resultado)
            rodar_powershell("Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
                             "@('-NoProfile','-ExecutionPolicy','Bypass','-File', $env:CC_SCRIPT)",
                             {"CC_SCRIPT": script, "CC_RESULTADO": resultado, "CC_EXE": sys.executable, "CC_CONFIG": pasta_config()},
                             espera=240)
            try:
                with open(resultado, encoding="utf-8-sig") as f:
                    self.resultado_servico = json.load(f)
            except (OSError, ValueError):
                self.resultado_servico = {"ok": False, "erro": "Não aceitaram a pergunta do Windows (ou deu erro)."}
            if self.resultado_servico.get("ok"):
                self.historia("Modo serviço ligado: agora dá pra ver a tela de bloqueio e as janelas de administrador.")
                definir_iniciar_windows(False)  # quem abre junto com o Windows agora é o serviço
        except Exception as e:
            self.resultado_servico = {"ok": False, "erro": str(e)[:200]}
        finally:
            self.mexendo_servico = False

    def desligar_servico(self):
        """Como sistema: devolve as configurações pro usuário, abre o programa normal pra ele e apaga o serviço."""
        self.mexendo_servico = True
        try:
            appdata = servico.appdata_do_usuario() if servico else ""
            destino = os.path.join(appdata, "CasaConectadaAcesso") if appdata else ""
            if destino:
                os.makedirs(destino, exist_ok=True)
                for n in ("config.json", "historico.json"):
                    if os.path.exists(os.path.join(pasta_config(), n)):
                        shutil.copy2(os.path.join(pasta_config(), n), os.path.join(destino, n))
            local = servico.pasta_do_usuario("F1B32785-6FBA-4FCF-9D55-7B8E7F157091", servico.token_do_usuario()) if servico else ""
            exe_usuario = os.path.join(local, "CasaConectadaAcesso", NOME_EXE) if local else ""
            if exe_usuario and not os.path.isfile(exe_usuario):
                os.makedirs(os.path.dirname(exe_usuario), exist_ok=True)
                shutil.copy2(sys.executable, exe_usuario)
            if exe_usuario:
                servico.abrir_como_usuario(f'"{exe_usuario}" --depois-do-servico')
            self.historia("Modo serviço desligado.")
            pasta = pasta_config()
            script, resultado = os.path.join(pasta, "desligar.ps1"), os.path.join(pasta, "desligar.json")
            with open(script, "w", encoding="utf-8-sig") as f:
                f.write(servico.SCRIPT_DESLIGAR)
            env = dict(os.environ, CC_RESULTADO=resultado, CC_CONFIG="")
            # fora do "job" do serviço: parar o serviço fecha este programa, mas o script tem que terminar
            subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script], env=env,
                             creationflags=0x01000000 | 0x08000000 | DETACHED, close_fds=True)
        except Exception as e:
            self.resultado_servico = {"ok": False, "erro": str(e)[:200]}
        finally:
            self.mexendo_servico = False

    def desligar_para_trocar(self):
        """Antes de abrir a versão nova: solta a porta da janela e o ID no ponto de encontro."""
        self.parar.set()
        self.sinal.parar.set()
        if sys.platform == "win32" and janela is not None:
            janela.fechar_todas()
        try:
            if self.sinal.ws:
                self.sinal.ws.fechar()
        except Exception:
            pass
        srv = getattr(self, "servidor_ui", None)
        if srv:
            srv.shutdown()
            srv.server_close()
        try:  # tira o ícone do relógio (senão fica um fantasma até passar o mouse)
            if getattr(self, "bandeja", None):
                self.bandeja.stop()
        except Exception:
            pass
        time.sleep(0.5)

    def registrar(self, texto, so_arquivo=False):
        linha = time.strftime("%d/%m %H:%M:%S ") + texto
        try:
            with open(os.path.join(pasta_config(), "acesso.log"), "a", encoding="utf-8") as f:
                f.write(linha + "\n")
        except OSError:
            pass
        print(linha, flush=True)

    def avisar_site(self, sessao, como):
        """Conta pro site Casa Conectada (se ele roda neste PC) que alguém entrou: ele avisa no Telegram com botão Encerrar."""
        corpo = json.dumps({"pc": self.cfg["nome"], "quem": sessao.quem, "como": como, "sessao": sessao.origem,
                            "chave": sessao.chave_fim, "porta": PORTA_UI}).encode()
        porta = int(os.environ.get("CASA_PORTA_SITE") or self.cfg.get("porta_site") or 5000)
        try:
            pedido = urllib.request.Request(f"http://127.0.0.1:{porta}/api/acesso/evento", data=corpo,
                                            headers={"Content-Type": "application/json"})
            urllib.request.urlopen(pedido, timeout=4).read()
        except Exception:
            pass  # sem site neste PC: tudo bem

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
        elif t == "OFFER" and meta.get("t") == "ping":  # alguém quer saber se este computador está ligado
            self.sinal.enviar("ANSWER", origem, {"sdp": {"type": "answer", "sdp": "v=0\r\n"}, "type": "media",
                                                 "connectionId": str(p.get("connectionId", ""))[:40], "browser": "casaconectada",
                                                 "metadata": {"t": "pong", "nome": self.cfg["nome"], "versao": VERSAO, "so": sys.platform,
                                                              "macs": self.macs()[:4], "acordador": True}})
        elif t == "OFFER" and meta.get("t") == "acordar":  # pediram pra este aparelho ligar outro da mesma casa
            macs = [m for m in (meta.get("macs") or [])[:4] if rede.mac_normal(m)]
            if macs and self.limitador.pode():
                n = rede.mandar_pacote_magico(macs)
                self.historia(f"Mandou o sinal pra ligar {', '.join(macs)} pela rede ({n} pacotes)")
        elif t == "ANSWER" and str(p.get("connectionId", "")).startswith("ping_"):
            id_ = self.pings.pop(p.get("connectionId"), None)
            if id_ and origem == PREFIXO + id_:
                self.status[id_] = {"online": True, "quando": time.time(), "nome": str(meta.get("nome", ""))[:40],
                                    "versao": str(meta.get("versao", ""))[:20], "so": str(meta.get("so", ""))[:20]}
                macs = [m for m in (meta.get("macs") or [])[:4] if rede.mac_normal(m)]
                for c in self.cfg["catalogo"]:
                    if c.get("id") == id_ and macs and c.get("macs") != macs:
                        c["macs"] = macs
                        salvar_config(self.cfg)
        elif t == "EXPIRE" and origem.startswith(PREFIXO) and origem not in self.sessoes:
            id_ = origem[len(PREFIXO):]
            if id_.isdigit():
                self.status[id_] = {"online": False, "quando": time.time()}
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
        conhecido = next((c for c in self.cfg["catalogo"] if c.get("id") == id_), {})
        nome_dele = conhecido.get("nome") or self.status.get(id_, {}).get("nome", "")
        self.cfg["recentes"] = ([{"id": id_, "nome": str(nome_dele)[:40], "quando": int(time.time())}]
                                + [r for r in self.cfg["recentes"] if r.get("id") != id_])[:12]
        salvar_config(self.cfg)
        abrir_janela_app(f"{APP_CONTROLAR}?nome={nome}&auto=1#id={id_}", 1280, 800, "acesso-" + id_, nome_dele or id_bonito(id_))

    def estado_ui(self):
        self.ultima_visita_ui = time.time()
        sessoes = []
        for origem, s in list(self.sessoes.items()):
            sessoes.append({"origem": origem, "quem": s.quem, "liberado": s.liberado, "como": s.como,
                            "minutos": int((time.time() - s.inicio) // 60), "permissoes": s.perm, "chat": s.chat[-100:]})
        c = self.cfg
        return {"id": c["id"], "nome": c["nome"], "versao": VERSAO, "sinal": self.estado, "sinal_detalhe": self.detalhe,
                "sinal_url": SINAL_PADRAO, "tem_senha": bool(c.get("chave")), "tem_2fa": bool(c.get("chave") and c.get("totp")), "pasta": ag.pasta_downloads(),
                "cfg": {k: c[k] for k in ("iniciar_windows", "ao_fechar", "qualidade", "qps", "espera", "permissoes", "atualizar_sozinho", "placa_video", "avisar_telegram")},
                "codificador": _NOME_CODIFICADOR.get(CODIFICADOR["escolhido"] or "", ""),
                "catalogo": [dict(x, status=self.status.get(x.get("id"), {})) for x in c["catalogo"]],
                "recentes": [dict(x, status=self.status.get(x.get("id"), {})) for x in c["recentes"]],
                "historico": self.hist[-100:], "sessoes": sessoes,
                "chat_novas": sum(s.chat_novas for s in self.sessoes.values()),
                "atualizacao": self.atualizador.estado, "congelado": CONGELADO, "instalado": os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(exe_instalado()),
                "placas": self.placas, "ligar": self.info_ligar, "preparando": self.preparando,
                "servico": {"sistema": MODO_SISTEMA, "instalado": bool(servico and servico.servico_instalado()),
                            "pode": bool(servico and CONGELADO), "mexendo": self.mexendo_servico, "resultado": self.resultado_servico},
                "ponte": {"url": (c.get("ponte") or {}).get("url", "") if isinstance(c.get("ponte"), dict) else "",
                          "usuario": (c.get("ponte") or {}).get("usuario", "") if isinstance(c.get("ponte"), dict) else "",
                          "tem_senha": bool((c.get("ponte") or {}).get("senha")) if isinstance(c.get("ponte"), dict) else False}}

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
        if "atualizar_sozinho" in d:
            c["atualizar_sozinho"] = bool(d["atualizar_sozinho"])
        if "avisar_telegram" in d:
            c["avisar_telegram"] = bool(d["avisar_telegram"])
        if "placa_video" in d:
            c["placa_video"] = CODIFICADOR["usar_placa"] = bool(d["placa_video"])
            CODIFICADOR["escolhido"] = None  # vale a partir do próximo acesso
            CODIFICADOR["ruins"].clear()
        if isinstance(d.get("ponte"), dict):
            antiga = c.get("ponte") if isinstance(c.get("ponte"), dict) else {}
            url = str(d["ponte"].get("url", "")).strip()[:500]
            if url and not url.startswith(("https://", "turn:", "turns:")):
                raise ValueError("A ponte começa com turn:, turns: ou https:// (link de credenciais).")
            c["ponte"] = {"url": url, "usuario": str(d["ponte"].get("usuario", "")).strip()[:200],
                          "senha": str(d["ponte"]["senha"])[:200] if d["ponte"].get("senha") else antiga.get("senha", "")}
            if not url:
                c["ponte"] = {}
            self.ice_cache = (0.0, [])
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
        if rota == "/favicon.ico":
            return self._arquivo("icone.png", "image/png")
        if rota == "/versao":  # outra cópia do programa quer saber se esta é mais velha
            return self._resposta(200, {"versao": VERSAO, "app": "casa-conectada-acesso", "sistema": MODO_SISTEMA})
        if rota == "/abrir":  # outra cópia do programa pediu pra mostrar a janela
            if time.time() - getattr(self.prog, "ultimo_abrir", 0) > 3:  # uma vez a cada 3 s, no máximo
                self.prog.ultimo_abrir = time.time()
                self.prog.abrir_janela()
            return self._resposta(200, {"ok": True})
        if rota == "/api/estado":
            if self.headers.get("X-Token") != self.prog.token_ui:
                return self._resposta(403, {"erro": "proibido"})
            try:
                estado = self.prog.estado_ui()
            except Exception as e:  # sem isto a janela ficava em branco, sem dizer por quê
                self.prog.registrar(f"Erro ao montar a janela: {e!r}", so_arquivo=True)
                return self._resposta(500, {"erro": f"Erro no programa: {e!r}"[:200]})
            return self._resposta(200, estado)
        self._resposta(404, {"erro": "não achei"})

    def fim_externo(self):
        """O site (botão Encerrar no Telegram) pede pra encerrar um acesso: só com a chave que mandamos pra ele."""
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 4096)
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._resposta(400, {"erro": "pedido estranho"})
        p = self.prog
        s = p.sessoes.get(str(d.get("sessao", "")))
        chave = getattr(s, "chave_fim", "") if s else ""
        if not s or not chave or not hmac.compare_digest(str(d.get("chave", "")), chave):
            return self._resposta(404, {"erro": "Esse acesso já acabou."})
        asyncio.run_coroutine_threadsafe(s.encerrar("o dono encerrou pelo Telegram"), p.loop)
        p.historia(f"Acesso de {s.quem} encerrado pelo Telegram")
        return self._resposta(200, {"ok": True})

    def do_POST(self):
        if self._host_ok() and self.path.split("?")[0] == "/api/fim-externo":
            return self.fim_externo()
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
            sensivel = {"/api/senha": "mudar a senha de acesso", "/api/desinstalar": "desinstalar o programa",
                        "/api/2fa": "mudar o código de 6 dígitos",
                        "/api/servico": "desligar o modo serviço"}.get(rota)
            if rota == "/api/config" and ("permissoes" in d or "ponte" in d):
                sensivel = "mudar o que quem acessa pode fazer" if "permissoes" in d else "mudar a ponte"
            if MODO_SISTEMA and sensivel and not p.confirmar(sensivel):
                return self._resposta(403, {"erro": "Não foi confirmado na tela do computador."})
            if rota == "/api/config":
                p.mudar_config(d)
            elif rota == "/api/2fa":
                acao = d.get("acao")
                if acao == "novo":
                    if not p.cfg.get("chave"):
                        return self._resposta(400, {"erro": "Primeiro crie uma senha de acesso: o código vem junto com ela."})
                    p.totp_pendente = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
                    uri = (f"otpauth://totp/Casa%20Conectada:{urllib.parse.quote(p.cfg['nome'])}?secret={p.totp_pendente}"
                           f"&issuer=Casa%20Conectada&digits=6&period=30")
                    try:
                        import segno
                        qr = segno.make(uri, error="m").svg_inline(scale=5, dark="#111", light="#fff", border=2)
                    except Exception:
                        qr = ""
                    return self._resposta(200, {"segredo": p.totp_pendente, "uri": uri, "qr": qr})
                if acao == "confirmar":
                    pendente = getattr(p, "totp_pendente", "")
                    usado = totp_confere(pendente, d.get("codigo", ""))
                    if not usado:
                        return self._resposta(400, {"erro": "Código não bateu. Confira a hora do celular e digite o código que está aparecendo agora."})
                    p.cfg.update(totp=pendente, totp_ultimo=usado)
                    p.totp_pendente = ""
                    salvar_config(p.cfg)
                    p.historia("Código de 6 dígitos ligado: quem entrar com a senha também precisa do código.")
                elif acao == "desligar":
                    p.cfg.pop("totp", None)
                    p.cfg.pop("totp_ultimo", None)
                    salvar_config(p.cfg)
                    p.historia("Código de 6 dígitos desligado.")
            elif rota == "/api/senha":
                senha = str(d.get("senha", ""))
                if senha and len(senha) < 6:
                    return self._resposta(400, {"erro": "Use pelo menos 6 letras ou números."})
                p.definir_senha(senha)
            elif rota == "/api/servico":
                if p.mexendo_servico:
                    return self._resposta(409, {"erro": "Já está mexendo no modo serviço."})
                threading.Thread(target=p.ligar_servico if not MODO_SISTEMA else p.desligar_servico, daemon=True).start()
            elif rota == "/api/conectar":
                id_ = "".join(ch for ch in str(d.get("id", "")) if ch.isdigit())
                if len(id_) != 9:
                    return self._resposta(400, {"erro": "O ID tem 9 números."})
                if id_ == p.cfg["id"]:
                    return self._resposta(400, {"erro": "Esse é o ID deste computador."})
                p.conectar_em(id_)
            elif rota == "/api/recentes":
                id_ = "".join(ch for ch in str(d.get("id", "")) if ch.isdigit())
                p.cfg["recentes"] = [r for r in p.cfg["recentes"] if r.get("id") != id_] if id_ else []
                salvar_config(p.cfg)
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
            elif rota == "/api/sair" and MODO_SISTEMA:
                return self._resposta(403, {"erro": "No modo serviço quem fecha é o Windows."})
            elif rota == "/api/sair":  # a versão nova pediu pra esta fechar
                threading.Thread(target=lambda: (time.sleep(0.3), p.desligar_para_trocar(), os._exit(0)), daemon=True).start()
            elif rota == "/api/atualizar":
                p.atualizador.agora.set()
                if not CONGELADO:
                    p.atualizador.estado = "Rodando pelo código: a atualização é pelo git."
            elif rota == "/api/pingar":
                ids = []
                for c in p.cfg["catalogo"] + p.cfg["recentes"]:
                    if c.get("id") and c["id"] not in ids:
                        ids.append(c["id"])
                p.pingar(ids[:50])
            elif rota == "/api/ligar":
                return self._resposta(200, p.ligar_aparelho("".join(ch for ch in str(d.get("id", "")) if ch.isdigit())))
            elif rota == "/api/estado-ligar":
                def conferir():
                    p.info_ligar = dict(p.info_ligar or {}, **estado_ligar())
                threading.Thread(target=conferir, daemon=True).start()
            elif rota == "/api/preparar-ligar":
                if p.preparando:
                    return self._resposta(409, {"erro": "Já está preparando."})

                def preparar(rapida=bool(d.get("rapida", True)), sem_senha=bool(d.get("sem_senha", False)),
                             iniciar=bool(d.get("iniciar", True))):
                    p.preparando = True
                    try:
                        if iniciar:
                            p.mudar_config({"iniciar_windows": True})
                        r = preparar_para_ligar(rapida, sem_senha)
                        p.info_ligar = dict(estado_ligar(), resultado=r)
                        if r.get("ok"):
                            p.historia("Computador preparado pra ser ligado pela rede.")
                    finally:
                        p.preparando = False
                threading.Thread(target=preparar, daemon=True).start()
            elif rota == "/api/desinstalar":
                def desinstalar():
                    time.sleep(0.5)
                    definir_iniciar_windows(False)
                    apagar_atalhos()
                    pasta = pasta_instalacao()
                    if sys.platform == "win32" and os.path.isdir(pasta) and os.path.basename(pasta) == "CasaConectadaAcesso":
                        subprocess.Popen(["cmd", "/c", "timeout", "/t", "4", "/nobreak", ">nul", "&", "rmdir", "/s", "/q", pasta],
                                         creationflags=DETACHED | 0x08000000, close_fds=True)
                    p.desligar_para_trocar()
                    os._exit(0)
                p.historia("Programa desinstalado.")
                threading.Thread(target=desinstalar, daemon=True).start()
            elif rota == "/api/abrir-pasta":
                if sys.platform == "win32":
                    os.startfile(ag.pasta_downloads())
            else:
                return self._resposta(404, {"erro": "não achei"})
        except Exception as e:
            return self._resposta(500, {"erro": str(e)[:200]})
        self._resposta(200, {"ok": True})


class ServidorUI(ThreadingHTTPServer):
    """No Windows, o "reuse" do Python deixa DOIS programas abrirem a mesma porta: abrindo duas vezes rápido (PC lento),
    a janela de um falava com o outro e ficava sem ID. Aqui a porta é só de um."""
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def ligar_servidor_ui(prog):
    """Devolve o servidor, ou None se já tem outra cópia do programa aberta (a porta está ocupada)."""
    TratadorUI.prog = prog
    try:
        srv = ServidorUI(("127.0.0.1", PORTA_UI), TratadorUI)
    except OSError:
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prog.servidor_ui = srv
    try:  # pra uma versão nova conseguir pedir pra esta fechar (só quem tem acesso aos arquivos do usuário lê)
        with open(os.path.join(pasta_config(), "instancia.json"), "w", encoding="utf-8") as f:
            json.dump({"token": prog.token_ui, "pid": os.getpid(), "versao": VERSAO}, f)
    except OSError:
        pass
    return srv


def copia_aberta_e_sistema():
    try:
        return bool(json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/versao", timeout=2)).get("sistema"))
    except Exception:
        return False


def versao_da_copia_aberta():
    """None: não tem outra cópia aberta. "": tem, mas é a 2.0 (não sabe dizer a versão). Senão, a versão dela."""
    try:
        d = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/versao", timeout=2))
        return str(d.get("versao", ""))
    except urllib.error.HTTPError:
        return ""
    except Exception:
        return None


def fechar_copia_do_usuario():
    """Como sistema: a cópia normal (do usuário) estava aberta; pede pra ela fechar usando a chave dela."""
    appdata = servico.appdata_do_usuario() if servico else ""
    try:
        with open(os.path.join(appdata, "CasaConectadaAcesso", "instancia.json"), encoding="utf-8") as f:
            token = json.load(f).get("token", "")
        r = urllib.request.Request(f"http://127.0.0.1:{PORTA_UI}/api/sair", data=b"{}", method="POST",
                                   headers={"X-Token": token, "Content-Type": "application/json"})
        urllib.request.urlopen(r, timeout=3).read()
    except Exception:
        pass
    for _ in range(20):
        time.sleep(0.5)
        if versao_da_copia_aberta() is None:
            return


def fechar_copia_aberta():
    """Fecha a cópia antiga que está aberta (pedindo com educação; se não der, fecha o processo dela)."""
    try:
        with open(os.path.join(pasta_config(), "instancia.json"), encoding="utf-8") as f:
            token = json.load(f).get("token", "")
        r = urllib.request.Request(f"http://127.0.0.1:{PORTA_UI}/api/sair", data=b"{}", method="POST",
                                   headers={"X-Token": token, "Content-Type": "application/json"})
        urllib.request.urlopen(r, timeout=3).read()
        for _ in range(20):  # aceitou: espera ela fechar
            time.sleep(0.5)
            if versao_da_copia_aberta() is None:
                return
    except Exception:
        pass
    if sys.platform == "win32":  # a 2.0 não sabe fechar sozinha: acha quem está usando a porta e fecha
        try:
            saida = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=15,
                                   creationflags=0x08000000).stdout
            for linha in saida.splitlines():
                partes = linha.split()
                if len(partes) >= 5 and partes[1] == f"127.0.0.1:{PORTA_UI}" and partes[-1].isdigit():
                    pid = int(partes[-1])
                    if pid not in (os.getpid(), os.getppid()):
                        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                                       creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            pass
        for _ in range(20):
            time.sleep(0.5)
            if versao_da_copia_aberta() is None:
                return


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
        """Aviso de que alguém está acessando: pequeno, no canto de baixo (perto do relógio), vira uma bolinha sozinho,
        dá pra arrastar, e não aparece na imagem de quem acessa (só pra quem está na frente do computador)."""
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
            b.configure(bg=self.ESCURO, highlightthickness=1, highlightbackground="#2F4A8A")
            self.barra_aberta, self.barra_margem, self.arrasto = True, (16, 16), None
            self.lbl_ponto = tk.Label(b, text="●", fg=self.VERDE, bg=self.ESCURO, font=("Segoe UI", 12), cursor="fleur")
            self.lbl_ponto.pack(side="left", padx=(10, 2), pady=4)
            self.texto_barra = tk.Label(b, fg="white", bg=self.ESCURO, font=("Segoe UI", 9, "bold"), cursor="fleur")
            self.texto_barra.pack(side="left", padx=(2, 8))
            self.botoes_barra = tk.Frame(b, bg=self.ESCURO)
            self.botoes_barra.pack(side="left")
            estilo = {"relief": "flat", "fg": "white", "bd": 0, "highlightthickness": 0, "font": ("Segoe UI", 9), "padx": 9}
            tk.Button(self.botoes_barra, text="Abrir", command=self.prog.abrir_janela, bg="#1C2C57", activebackground="#26386A",
                      activeforeground="white", **estilo).pack(side="left", padx=(0, 4), pady=4)
            tk.Button(self.botoes_barra, text="Encerrar", command=self.prog.encerrar_todas, bg="#E5534B", activebackground="#ff6b62",
                      activeforeground="white", **estilo).pack(side="left", padx=(0, 4), pady=4)
            tk.Button(self.botoes_barra, text="–", command=lambda: self._encolher(True), bg="#1C2C57", activebackground="#26386A",
                      activeforeground="white", **estilo).pack(side="left", padx=(0, 6), pady=4)
            for w in (b, self.lbl_ponto, self.texto_barra):
                w.bind("<ButtonPress-1>", self._pegar)
                w.bind("<B1-Motion>", self._arrastar)
                w.bind("<ButtonRelease-1>", self._soltar)
            b.after(150, lambda: self._esconder_da_imagem(b))
            b.after(7000, lambda: self._encolher(True))
        novas = sum(s.chat_novas for s in ativos)
        self.texto_completo = ", ".join(s.quem for s in ativos) + " está acessando" + (f"  ·  {novas} mensagem(ns)" if novas else "")
        if novas and not self.barra_aberta:
            self._encolher(False)
        self._mostrar_texto()

    def _mostrar_texto(self):
        if self.barra_aberta:
            self.texto_barra.config(text=self.texto_completo, font=("Segoe UI", 9, "bold"))
            self.botoes_barra.pack(side="left")
        else:
            self.texto_barra.config(text="acesso", font=("Segoe UI", 8))
            self.botoes_barra.pack_forget()
        self._posicionar()

    def _encolher(self, sim):
        if self.janela_barra is None:
            return
        self.barra_aberta = not sim
        self._mostrar_texto()

    def _area_util(self):
        """Tamanho da tela sem a barra de tarefas."""
        b = self.janela_barra
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
                return r.left, r.top, r.right, r.bottom
        return 0, 0, b.winfo_screenwidth(), b.winfo_screenheight() - 48

    def _posicionar(self):
        b = self.janela_barra
        b.update_idletasks()
        _e, _c, d, baixo = self._area_util()
        w, h = b.winfo_reqwidth(), b.winfo_reqheight()
        mx, my = self.barra_margem
        b.geometry(f"+{max(0, d - mx - w)}+{max(0, baixo - my - h)}")

    def _pegar(self, e):
        b = self.janela_barra
        self.arrasto = (e.x_root, e.y_root, b.winfo_x(), b.winfo_y(), False)

    def _arrastar(self, e):
        if not self.arrasto:
            return
        x0, y0, wx, wy, _ = self.arrasto
        if abs(e.x_root - x0) + abs(e.y_root - y0) > 4:
            self.arrasto = (x0, y0, wx, wy, True)
            self.janela_barra.geometry(f"+{wx + e.x_root - x0}+{wy + e.y_root - y0}")

    def _soltar(self, _e):
        if not self.arrasto:
            return
        mexeu = self.arrasto[4]
        self.arrasto = None
        b = self.janela_barra
        if mexeu:  # guarda a distância até o canto de baixo à direita (assim abrir/fechar não pula)
            _e2, _c, d, baixo = self._area_util()
            self.barra_margem = (d - b.winfo_x() - b.winfo_width(), baixo - b.winfo_y() - b.winfo_height())
        elif not self.barra_aberta:
            self._encolher(False)
            b.after(8000, lambda: self._encolher(True))

    def _esconder_da_imagem(self, janela):
        """Windows 10 (2004) em diante: a janela some da captura de tela (quem acessa não vê), mas continua aqui."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(janela.wm_frame(), 16)
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x00000011)
        except Exception:
            pass

    def confirmar(self, texto, segundos=60):
        """Sim ou não numa janelinha por cima de tudo (chamado de outro fio)."""
        resposta = {"ok": False}
        pronto = threading.Event()

        def mostrar():
            tk = self.tk
            d = tk.Toplevel(self.raiz)
            d.title("Casa Conectada Acesso: confirmar")
            d.attributes("-topmost", True)
            d.configure(bg=self.ESCURO, padx=24, pady=20)
            d.resizable(False, False)
            tk.Label(d, text=texto, fg="white", bg=self.ESCURO, font=("Segoe UI", 11), wraplength=380, justify="left").pack(anchor="w")
            linha = tk.Frame(d, bg=self.ESCURO)
            linha.pack(fill="x", pady=(16, 0))

            def fim(ok):
                if not pronto.is_set():
                    resposta["ok"] = ok
                    pronto.set()
                    d.destroy()
            tk.Button(linha, text="Não", command=lambda: fim(False), relief="flat", bg="#1C2C57", fg="white",
                      font=("Segoe UI", 10), padx=18, pady=6, bd=0, highlightthickness=0).pack(side="right")
            tk.Button(linha, text="Sim, fui eu", command=lambda: fim(True), relief="flat", bg=self.VERDE, fg="white",
                      font=("Segoe UI", 10, "bold"), padx=18, pady=6, bd=0, highlightthickness=0).pack(side="right", padx=8)
            d.protocol("WM_DELETE_WINDOW", lambda: fim(False))
            d.after(segundos * 1000, lambda: fim(False))
            d.update_idletasks()
            d.geometry(f"+{(d.winfo_screenwidth() - d.winfo_reqwidth()) // 2}+{(d.winfo_screenheight() - d.winfo_reqheight()) // 3}")
            d.lift()
            d.focus_force()
        self.agendar(mostrar)
        pronto.wait(segundos + 5)
        return resposta["ok"]

    def perguntar(self, quem, segundos, perms, cancelar=None):
        """Chamado de outra thread: mostra a pergunta (com o que a pessoa pode fazer) e espera."""
        resposta = {"ok": False, "perms": dict(perms)}
        pronto = threading.Event()
        nomes = {"controle": "Controlar o mouse e o teclado", "area": "Copiar e colar entre os dois",
                 "arquivos": "Mandar e pegar arquivos", "som": "Ouvir o som do computador",
                 "bloquear": "Bloquear, suspender, reiniciar ou desligar"}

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
    if MODO_SISTEMA:
        return None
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
    prog.bandeja = icone
    return icone


def vigiar_fechar(prog):
    """Se a pessoa escolheu 'fechar de vez', o programa sai quando a janela fecha (e ninguém está acessando)."""
    while True:
        time.sleep(3)
        if (prog.cfg.get("ao_fechar") == "sair" and prog.ultima_visita_ui and time.time() - prog.ultima_visita_ui > 75
                and not prog.sessoes):
            os._exit(0)


def principal():
    if "--janela" in sys.argv:  # só a janela, como a pessoa logada (o programa principal está rodando como sistema)
        i = sys.argv.index("--janela")
        url, larg, alt = (sys.argv[i + 1:i + 4] + ["", "1120", "740"])[:3]
        if url.startswith((f"http://127.0.0.1:{PORTA_UI}/", APP_CONTROLAR)):
            if hasattr(ag, "acertar_dpi"):
                ag.acertar_dpi()
            if janela is None or not janela.abrir_e_esperar(url, "Casa Conectada Acesso", int(larg), int(alt),
                                                            os.path.join(pasta_config(), "janela-propria")):
                abrir_janela_edge(url, int(larg), int(alt))
        return
    if MODO_SERVICO:  # quem chamou foi o gerenciador de serviços do Windows
        sys.exit(servico.rodar_servico() if servico else 1)
    teste = "--teste" in sys.argv
    sem_janela = "--sem-janela" in sys.argv or teste or os.environ.get("CASA_ACESSO_SEM_JANELA")
    if MODO_SISTEMA:
        principal_sistema()
        return
    if "--depois-do-servico" in sys.argv:  # o modo serviço acabou de ser desligado: espera ele sair da porta
        for _ in range(60):
            if versao_da_copia_aberta() is None:
                break
            time.sleep(0.5)
    if not sem_janela and servico and servico.servico_instalado():
        for _ in range(20):  # modo serviço: quem fica aberto é o programa como sistema; esta cópia só mostra a janela
            if copia_aberta_e_sistema():
                if "--segundo-plano" not in sys.argv:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/abrir", timeout=3).read()
                    except Exception:
                        pass
                return
            time.sleep(1)
    if not sem_janela:
        threading.Thread(target=limpar_versao_velha, daemon=True).start()
        aberta = versao_da_copia_aberta()
        if aberta is not None:
            if "--atualizou" in sys.argv or rede.versao_tupla(aberta or "2.0") < rede.versao_tupla(VERSAO):
                fechar_copia_aberta()  # esta é mais nova: fecha a antiga e fica no lugar dela
            else:  # já está aberto: só mostra a janela da cópia que está rodando
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/abrir", timeout=2).read()
                except Exception:
                    pass
                return
        if instalar_se_preciso(ler_config()):
            return  # a cópia instalada (com atalho na Área de Trabalho) abriu no lugar desta
    prog = Programa()
    srv = None
    if not sem_janela:  # a porta primeiro: se outra cópia já está com ela, esta só manda a outra aparecer e fecha
        for _ in range(12):
            srv = ligar_servidor_ui(prog)
            if srv or ("--atualizou" not in sys.argv and versao_da_copia_aberta() is not None):
                break
            time.sleep(0.5)
        if srv is None:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORTA_UI}/abrir", timeout=3).read()
            except Exception:
                pass
            return
    print(f"{NOME_APP} {VERSAO} - ID deste computador: {id_bonito(prog.cfg['id'])}", flush=True)
    prog.iniciar()
    if teste:  # pro GitHub conferir que liga no ponto de encontro de verdade
        fim = time.time() + 40
        while time.time() < fim and prog.estado != "pronto":
            time.sleep(0.5)
        print("RESULTADO:", prog.estado, prog.detalhe, flush=True)
        sys.exit(0 if prog.estado == "pronto" else 1)
    if sem_janela:
        ligar_servidor_ui(prog)
        print(f"Janela: http://127.0.0.1:{PORTA_UI}/?t={prog.token_ui}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return
    if hasattr(ag, "acertar_dpi"):
        ag.acertar_dpi()
    if janela is not None:
        janela.registrar = prog.registrar
        janela.identificar_programa()
    ligar_bandeja(prog)
    threading.Thread(target=vigiar_fechar, args=(prog,), daemon=True).start()
    nativo = Nativo(prog)
    if "--segundo-plano" not in sys.argv:
        prog.abrir_janela()
    nativo.rodar()


def principal_sistema():
    """O programa aberto pelo serviço, como sistema, na sessão de quem está na frente do PC."""
    if servico:
        def downloads():
            pasta = servico.downloads_do_usuario() or os.path.join(pasta_config(), "recebidos")
            pasta = os.path.join(pasta, "Casa Conectada")
            os.makedirs(pasta, exist_ok=True)
            return pasta
        ag.pasta_downloads = downloads  # arquivos recebidos vão pra pasta Downloads de quem está logado
    threading.Thread(target=limpar_versao_velha, daemon=True).start()
    aberta = versao_da_copia_aberta()
    if aberta is not None and not copia_aberta_e_sistema():
        fechar_copia_do_usuario()
    prog = Programa()
    prog.registrar(f"{NOME_APP} {VERSAO} (modo serviço) - ID {id_bonito(prog.cfg['id'])}")
    prog.iniciar()
    srv = None
    for _ in range(30):
        srv = ligar_servidor_ui(prog)
        if srv:
            break
        fechar_copia_do_usuario()
        time.sleep(1)
    if hasattr(ag, "acertar_dpi"):
        ag.acertar_dpi()
    nativo = Nativo(prog)
    nativo.rodar()


if __name__ == "__main__":
    principal()
