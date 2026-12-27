"""Servidor da Casa Conectada.

- Serve o site (../site-online)
- Login de verdade (senha com hash, token com validade)
- Aparelhos salvos no servidor, com status real
- Controle por ADB: teclas, abrir apps, digitar texto
- Ligar aparelhos pela rede (Wake-on-LAN)
- Cenas (vários passos num clique) e horários
- Histórico de tudo que foi feito
- Servidor de arquivos (pasta compartilhada)
- Assistente de IA que controla os aparelhos
- Só aceita conexões da rede local (rede de casa ou o próprio PC)

Como rodar:  python servidor.py
Na primeira vez ele pede para você criar usuário e senha.

Os dados ficam FORA do OneDrive, em C:\\Users\\<você>\\CasaConectada
"""
import getpass
import ipaddress
import json
from collections import deque
import struct
import http.client
import os
import re
import html as html_mod
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

# No Python portátil do Windows 7 o codec "idna" (usado para abrir a porta e
# acessar endereços) às vezes não carrega. Nossos endereços são só números
# (192.168.0.X), então usar o ASCII no lugar dele dá o mesmo resultado.
try:
    import encodings.idna  # noqa: F401
    "localhost".encode("idna")
except Exception as _erro_idna:  # noqa: BLE001
    import codecs

    def _idna_reserva(nome):
        return codecs.lookup("ascii") if nome == "idna" else None

    codecs.register(_idna_reserva)
    print(f"(aviso: codec idna indisponível, usando ASCII: {_erro_idna})")
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, Request, current_app, jsonify, request, send_file, send_from_directory
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

PASTA = Path(__file__).resolve().parent
if str(PASTA) not in sys.path:  # o Python portátil do Windows 7 (python38._pth) não procura na pasta do próprio servidor
    sys.path.insert(0, str(PASTA))
PASTA_SITE = PASTA.parent / "site-online"

# Dados sensíveis e arquivos grandes ficam fora da pasta do projeto (e do OneDrive)
PASTA_DADOS = Path(os.environ.get("CASA_DADOS", str(Path.home() / "CasaConectada")))
PASTA_COMPARTILHADA = PASTA_DADOS / "compartilhado"
ARQ_USUARIOS = PASTA_DADOS / "usuarios.json"
ARQ_APAGADOS = PASTA_DADOS / "usuarios_apagados.json"  # quem foi apagado e quando (para sincronizar)
ARQ_DISPOSITIVOS = PASTA_DADOS / "dispositivos.json"
ARQ_CENAS = PASTA_DADOS / "cenas.json"
ARQ_AGENDAS = PASTA_DADOS / "agendas.json"
ARQ_APAGADOS_LISTAS = PASTA_DADOS / "apagados_listas.json"  # aparelhos/cenas/horários apagados (sincronizar)
ARQ_NOTIFICACOES = PASTA_DADOS / "notificacoes.json"
ARQ_PRESENCA_SYNC = PASTA_DADOS / "presenca.json"
ARQ_ROTINAS = PASTA_DADOS / "rotinas.json"  # o que fazer quando alguém chega ou sai
ARQ_INTERNET = PASTA_DADOS / "internet.json"  # testes de velocidade
ARQ_REDE_CONHECIDOS = PASTA_DADOS / "rede_conhecidos.json"  # aparelhos já vistos no Wi-Fi e os nomes dados
LISTAS_SYNC = (ARQ_DISPOSITIVOS, ARQ_CENAS, ARQ_AGENDAS, ARQ_NOTIFICACOES, ARQ_PRESENCA_SYNC, ARQ_ROTINAS, ARQ_INTERNET,
               ARQ_REDE_CONHECIDOS, PASTA_DADOS / "quedas.json", PASTA_DADOS / "mural.json", PASTA_DADOS / "compras.json",
               PASTA_DADOS / "lembretes.json", PASTA_DADOS / "visitas.json", PASTA_DADOS / "energia.json", PASTA_DADOS / "jogo.json",
               PASTA_DADOS / "tvs_rg.json")
ARQUIVOS_SINCRONIZADOS = set(LISTAS_SYNC)
ARQ_HISTORICO = PASTA_DADOS / "historico.jsonl"
ARQ_SEGREDO = PASTA_DADOS / "segredo.key"
ARQ_CHAVE_IA = PASTA_DADOS / "chave_anthropic.txt"
ARQ_CHAVE_GEMINI = PASTA_DADOS / "chave_gemini.txt"  # chave do Google Gemini (AI Studio)
PASTA_CAPAS = PASTA_DADOS / "capas"  # fotos de capa dos aparelhos

# Caminho do ADB (pode trocar pela variável de ambiente ADB_PATH)
# Procura o adb.exe a partir da pasta deste arquivo (python\tvdetox\...),
# assim continua funcionando mesmo se a pasta "python" mudar de lugar.
ADB = os.environ.get(
    "ADB_PATH",
    str(
        Path(__file__).resolve().parents[2]
        / "tvdetox" / "platform-tools-latest-windows" / "platform-tools" / "adb.exe"
    ),
)
if not Path(ADB).exists() and shutil.which("adb"):
    ADB = shutil.which("adb")
PORTA = int(os.environ.get("PORTA", "5000"))
VALIDADE_TOKEN = 12 * 3600  # o login vale 12 horas
LIMITE_UPLOAD = 2 * 1024 * 1024 * 1024  # 2 GB por arquivo enviado
MODELO_IA = os.environ.get("IA_MODELO", "claude-sonnet-5-5")
# Gemini: tenta o primeiro; se der erro ou demorar, tenta o próximo
# (a conta grátis tem limite por modelo: o flash-lite é rápido e tem bem mais pedidos por dia; se um esgotar, vai pro próximo)
MODELOS_GEMINI = [os.environ.get("IA_MODELO_GEMINI", "gemini-3.5-flash-lite"), "gemini-3-flash-preview",
                  "gemini-3.1-flash-lite", "gemini-3.6-flash"]

TECLAS = {
    "BACK": 4,
    "HOME": 3,
    "DPAD_UP": 19,
    "DPAD_DOWN": 20,
    "DPAD_LEFT": 21,
    "DPAD_RIGHT": 22,
    "DPAD_CENTER": 23,
    "VOLUME_UP": 24,
    "VOLUME_DOWN": 25,
    "POWER": 26,
    "MUTE": 164,
    "MEDIA_PLAY_PAUSE": 85,
    "MEDIA_REWIND": 89,
    "MEDIA_FAST_FORWARD": 90,
    "MEDIA_NEXT": 87,
    "MEDIA_PREVIOUS": 88,
    "MENU": 82,
    "SETTINGS": 176,
    "TV_INPUT": 178,
    **{f"TV_INPUT_HDMI_{n}": 242 + n for n in range(1, 5)},
    "CHANNEL_UP": 166,
    "CHANNEL_DOWN": 167,
    "GUIDE": 172,
    "INFO": 165,
    "CAPTIONS": 175,
    "SEARCH": 84,
    "APP_SWITCH": 187,
    "DEL": 67,
    "WAKEUP": 224,
    "SLEEP": 223,
    **{f"NUM_{n}": 7 + n for n in range(10)},
}
TIPOS = {"tv", "notebook", "celular", "servidor", "outro"}
TIPOS_PASSO = {"comando", "app", "texto", "mensagem", "esperar", "acordar", "pc"}
ACOES_PASSO_PC = {"bloquear": "Bloquear", "suspender": "Pôr pra dormir", "desligar": "Desligar", "reiniciar": "Reiniciar"}
PAPEIS = {"admin", "usuario"}
NOME_USUARIO_RE = re.compile(r"^[a-z0-9_.-]{3,20}$")
LIMITE_CAPA = 5 * 1024 * 1024  # 5 MB por foto de capa
TIPOS_IMAGEM = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

# Apps conhecidos (o resto aparece com o nome do pacote)
APPS_CONHECIDOS = {
    "com.netflix.ninja": "Netflix",
    "com.google.android.youtube.tv": "YouTube",
    "com.amazon.amazonvideo.livingroom": "Prime Video",
    "com.disney.disneyplus": "Disney+",
    "com.wbd.stream": "Max",
    "com.spotify.tv.android": "Spotify",
    "com.plexapp.android": "Plex",
    "tv.twitch.android.app": "Twitch",
    "com.apple.atve.androidtv.appletv": "Apple TV",
}

PACOTE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
HORA_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PORTAS_STATUS = {
    "tv": [5555],
    "celular": [5555],
    "notebook": [5000, 445, 135, 3389, 22],
    "servidor": [5000, 445, 135, 3389, 22],
    "outro": [5555, 80, 443, 22, 445],
}

trava_arquivos = threading.RLock()
trava_mapa_adb = threading.Lock()
travas_adb = {}  # uma trava por aparelho: uma TV lenta não trava as outras
shells_adb = {}  # sessões "adb shell" abertas, para as teclas saírem na hora
trava_historico = threading.Lock()
conexoes = set()
tentativas_login = {}  # ip -> horários das tentativas que falharam
uso_chat = {}  # usuário -> horários das mensagens enviadas à IA
cache_apps = {}  # id do aparelho -> (quando, lista)
identificados = set()  # aparelhos dos quais já lemos MAC/serial nesta execução
ultima_busca = {}  # ip -> o que a última busca achou nele (serial, MAC, modelo)
MAC_FALSO = "02:00:00:00:00:00"
cenas_rodando = set()

TEXTO_CHAVE = (
    "# Cole sua chave de API da Anthropic na linha de baixo (sem aspas).\n"
    "# Crie a chave em console.anthropic.com > API Keys.\n"
    "# Linhas que começam com # são ignoradas. Não compartilhe este arquivo.\n"
)


# ---------- Arquivos de dados ----------
def ler_json(caminho, padrao):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def _carimbar_lista(caminho, dados):
    """Marca a hora em cada aparelho/cena/horário que mudou e guarda quem foi apagado (para sincronizar)."""
    antigos = {d.get("id"): d for d in ler_json(caminho, []) if isinstance(d, dict)}
    agora = time.time()
    ids = set()
    for d in dados:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        ids.add(d["id"])
        velho = antigos.get(d["id"])
        if velho is None or _sem_carimbo(velho) != _sem_carimbo(d):
            d["atualizado"] = agora
        elif "atualizado" in velho:
            d["atualizado"] = velho["atualizado"]
    removidos = set(antigos) - ids - {None}
    if removidos:
        todos = ler_json(ARQ_APAGADOS_LISTAS, {})
        todos.setdefault(caminho.stem, {}).update({i: agora for i in removidos})
        todos[caminho.stem] = {i: t for i, t in todos[caminho.stem].items() if agora - float(t or 0) < 30 * 86400}
        salvar_json(ARQ_APAGADOS_LISTAS, todos, carimbar=False)


def salvar_json(caminho, dados, carimbar=True):
    sincroniza = carimbar and caminho in ARQUIVOS_SINCRONIZADOS
    if sincroniza:
        _carimbar_lista(caminho, dados)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporario, caminho)
    if sincroniza:
        avisar_mudanca()


def migrar_arquivos_antigos():
    """Versão anterior guardava senha e lista dentro da pasta do projeto (OneDrive).
    Move para a pasta de dados, mantendo o seu login."""
    for nome in ("usuarios.json", "segredo.key", "dispositivos.json"):
        velho, novo = PASTA / nome, PASTA_DADOS / nome
        if velho.exists() and not novo.exists():
            shutil.move(str(velho), str(novo))
            print(f"Movi {nome} para {PASTA_DADOS} (fora do OneDrive).")


def preparar_pastas():
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    migrar_arquivos_antigos()
    PASTA_COMPARTILHADA.mkdir(exist_ok=True)
    PASTA_CAPAS.mkdir(exist_ok=True)
    if not ARQ_SEGREDO.exists():
        ARQ_SEGREDO.write_text(secrets.token_hex(32), encoding="utf-8")
    if not ARQ_CHAVE_IA.exists():
        ARQ_CHAVE_IA.write_text(TEXTO_CHAVE, encoding="utf-8")


def ler_chave_ia():
    """Chave da IA: variável de ambiente ANTHROPIC_API_KEY ou o arquivo chave_anthropic.txt."""
    chave = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if chave:
        return chave
    try:
        for linha in ARQ_CHAVE_IA.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#"):
                return linha
    except OSError:
        pass
    return ""


def ler_chave_gemini():
    """Chave do Gemini: variável GEMINI_API_KEY ou o arquivo chave_gemini.txt."""
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if chave:
        return chave
    try:
        for linha in ARQ_CHAVE_GEMINI.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#"):
                return linha
    except OSError:
        pass
    return ""


def ia_configurada():
    return bool(ler_chave_ia() or ler_chave_gemini())


def ler_usuarios():
    """{usuario: {"hash": ..., "papel": "admin" | "usuario"}}.
    No formato antigo (só o hash) o usuário vira administrador."""
    with trava_arquivos:
        brutos = ler_json(ARQ_USUARIOS, {})
    usuarios = {}
    for nome, valor in brutos.items():
        if isinstance(valor, str):
            usuarios[nome] = {"hash": valor, "papel": "admin"}
        elif isinstance(valor, dict) and valor.get("hash"):
            papel = valor.get("papel") if valor.get("papel") in PAPEIS else "usuario"
            usuarios[nome] = {"hash": valor["hash"], "papel": papel}
            for extra in ("email", "telefone", "nome", "foto", "foto_v", "pendente", "atualizado", "ntfy", "silencio",
                          "tour_visto", "dois_fatores"):
                if valor.get(extra):
                    usuarios[nome][extra] = valor[extra]
    return usuarios


def _sem_carimbo(info):
    return {k: v for k, v in info.items() if k != "atualizado"} if isinstance(info, dict) else info


def salvar_usuarios(usuarios):
    """Salva e marca a hora em quem mudou (e em quem foi apagado), para os outros servidores saberem."""
    with trava_arquivos:
        antigos = ler_json(ARQ_USUARIOS, {})
        agora = time.time()
        for nome, info in usuarios.items():
            velho = antigos.get(nome)
            if velho is None or _sem_carimbo(velho) != _sem_carimbo(info):
                info["atualizado"] = agora
            elif isinstance(velho, dict) and "atualizado" in velho:
                info["atualizado"] = velho["atualizado"]
        removidos = set(antigos) - set(usuarios)
        if removidos:
            apagados = ler_json(ARQ_APAGADOS, {})
            apagados.update({n: agora for n in removidos})
            salvar_json(ARQ_APAGADOS, apagados)
        salvar_json(ARQ_USUARIOS, usuarios)
    avisar_mudanca()


def avisar_mudanca():
    evento = globals().get("aviso_sync")
    if evento is not None:
        evento.set()  # o servidor que recebe sincroniza na hora


def primeiro_acesso():
    """Na primeira vez, pede usuário e senha no terminal."""
    if ARQ_USUARIOS.exists():
        return
    print("\n=== Primeiro acesso: crie o login do site ===")
    usuario = ""
    while not usuario:
        usuario = input("Usuário: ").strip().lower()
    while True:
        senha = getpass.getpass("Senha (mínimo 8 caracteres): ")
        if len(senha) < 8:
            print("Senha curta demais, tente de novo.")
            continue
        if senha != getpass.getpass("Repita a senha: "):
            print("As senhas não batem, tente de novo.")
            continue
        break
    salvar_json(ARQ_USUARIOS, {usuario: {"hash": generate_password_hash(senha), "papel": "admin"}})
    print("Login criado!\n")


preparar_pastas()
if not ARQ_USUARIOS.exists() and not sys.stdin.isatty():
    print("Ainda não tem login. Rode uma vez no terminal: python servidor.py --criar-login")
    sys.exit(1)
primeiro_acesso()
if "--criar-login" in sys.argv:
    sys.exit(0)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 128 * 1024  # envio de arquivos tem limite próprio
_segredo = ARQ_SEGREDO.read_text(encoding="utf-8").strip()
serializador = URLSafeTimedSerializer(_segredo, salt="casa-conectada")
serializador_download = URLSafeTimedSerializer(_segredo, salt="casa-download")
serializador_ver = URLSafeTimedSerializer(_segredo, salt="casa-ver")  # links da galeria (fotos e vídeos)
TIPOS_MIDIA = {".jpg": "foto", ".jpeg": "foto", ".png": "foto", ".gif": "foto", ".webp": "foto", ".bmp": "foto",
               ".mp4": "video", ".webm": "video", ".mov": "video", ".m4v": "video",
               ".mp3": "audio", ".m4a": "audio", ".ogg": "audio", ".wav": "audio", ".aac": "audio"}
HASH_FALSO = generate_password_hash(secrets.token_hex(8))



class PedidoComLimite(Request):
    """Deixa cada rota ter seu limite de tamanho, igual no Flask novo, também no Flask antigo do Windows 7
    (lá a propriedade é só leitura e dava 'can't set attribute')."""
    _limite_rota = None

    @property
    def max_content_length(self):
        if self._limite_rota is not None:
            return self._limite_rota
        return current_app.config.get("MAX_CONTENT_LENGTH")

    @max_content_length.setter
    def max_content_length(self, valor):
        self._limite_rota = valor


app.request_class = PedidoComLimite


def limitar_corpo(limite):
    request.max_content_length = limite


# ---------- Segurança ----------
REDES_LOCAIS = [
    ipaddress.ip_network(rede)
    for rede in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
        "fc00::/7",
    )
]


def e_rede_local(ip):
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in rede for rede in REDES_LOCAIS if rede.version == ip.version)


@app.before_request
def so_rede_local():
    try:
        ip = ipaddress.ip_address(request.remote_addr)
    except ValueError:
        return jsonify({"erro": "acesso negado"}), 403
    if not e_rede_local(ip):
        return jsonify({"erro": "acesso negado"}), 403
    if "Cf-Connecting-Ip" in request.headers:  # veio de fora pelo túnel do Cloudflare
        tunel = globals().get("estado_tunel") or {}
        # o túnel pode ter sido aberto por este servidor (proc) ou ter ficado de uma vez anterior (pid_externo)
        if request.remote_addr not in ("127.0.0.1", "::1") or not (tunel.get("proc") or tunel.get("pid_externo")):
            return jsonify({"erro": "acesso negado"}), 403
        if request.path.startswith(("/api/sync/", "/api/pareamento/trocar", "/api/atualizacao/pacote", "/api/cadastro", "/consertar", "/api/componentes/")):
            return jsonify({"erro": "Isso só funciona dentro de casa."}), 403


def ip_cliente():
    """IP de quem pediu. Pelo túnel, usa o IP real da pessoa (pra contar tentativas de senha)."""
    if "Cf-Connecting-Ip" in request.headers and request.remote_addr in ("127.0.0.1", "::1"):
        return "fora:" + request.headers["Cf-Connecting-Ip"][:64]
    return request.remote_addr


@app.after_request
def cabecalhos(resposta):
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    resposta.headers["X-Frame-Options"] = "DENY"
    resposta.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/"):
        resposta.headers["Cache-Control"] = "no-store"
    return resposta


def exige_login(funcao):
    @wraps(funcao)
    def interna(*args, **kwargs):
        cabecalho = request.headers.get("Authorization", "")
        if not cabecalho.startswith("Bearer "):
            return jsonify({"erro": "não autenticado"}), 401
        try:
            dados = serializador.loads(cabecalho[7:], max_age=VALIDADE_TOKEN)
        except (BadSignature, SignatureExpired):
            return jsonify({"erro": "sessão expirada, entre de novo"}), 401
        request.usuario = dados.get("u", "")
        info = ler_usuarios().get(request.usuario)
        if info is None or info.get("pendente"):  # usuário apagado: o login antigo deixa de valer
            return jsonify({"erro": "sessão expirada, entre de novo"}), 401
        request.papel = info["papel"]
        return funcao(*args, **kwargs)

    return interna


def exige_admin(funcao):
    """Só o administrador pode: cadastrar/editar aparelhos, cenas, horários e usuários."""
    @wraps(funcao)
    def checa_admin(*args, **kwargs):
        if getattr(request, "papel", "") != "admin":
            return jsonify({"erro": "Só o administrador pode fazer isso."}), 403
        return funcao(*args, **kwargs)

    return exige_login(checa_admin)


def bloqueado_por_tentativas(ip):
    agora = time.time()
    recentes = [t for t in tentativas_login.get(ip, []) if agora - t < 300]
    tentativas_login[ip] = recentes
    return len(recentes) >= 5


# ---------- Histórico ----------
def registrar(origem, usuario, acao, ok, erro=""):
    """Anota o que foi feito (origem: site, ia, cena, agenda)."""
    linha = json.dumps(
        {
            "t": int(time.time()),
            "origem": origem,
            "usuario": usuario,
            "acao": acao,
            "ok": bool(ok),
            "erro": erro,
        },
        ensure_ascii=False,
    )
    with trava_historico:
        with open(ARQ_HISTORICO, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
        if ARQ_HISTORICO.stat().st_size > 1_000_000:  # mantém só as últimas 500
            linhas = ARQ_HISTORICO.read_text(encoding="utf-8").splitlines()[-500:]
            ARQ_HISTORICO.write_text("\n".join(linhas) + "\n", encoding="utf-8")


@app.route("/api/historico")
@exige_login
def historico():
    try:
        limite = max(1, min(300, int(request.args.get("limite", 100))))
    except ValueError:
        limite = 100
    with trava_historico:
        try:
            linhas = ARQ_HISTORICO.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            linhas = []
    itens = []
    for linha in reversed(linhas[-limite:]):
        try:
            itens.append(json.loads(linha))
        except json.JSONDecodeError:
            continue
    return jsonify({"itens": itens})


# ---------- Site ----------
@app.route("/")
def inicio():
    resposta = send_from_directory(PASTA_SITE, "index.html", max_age=0)
    resposta.headers["Cache-Control"] = "no-cache, must-revalidate"  # o celular sempre pega a versão nova do site
    return resposta


def _rota_arquivo_site(nome, tipo):
    app.add_url_rule(
        "/" + nome,
        endpoint="site_" + nome,
        view_func=lambda: send_from_directory(PASTA_SITE, nome, mimetype=tipo),
    )


@app.route("/broadway/<nome>")
def arquivo_broadway(nome):
    """Decodificador de vídeo em JavaScript (Broadway, BSD): faz a tela ao vivo funcionar no iPhone."""
    if nome not in ("Decoder.js", "YUVCanvas.js", "Player.js"):
        return jsonify({"erro": "não encontrado"}), 404
    resposta = send_from_directory(PASTA_SITE / "broadway", nome, mimetype="text/javascript")
    resposta.headers["Cache-Control"] = "public, max-age=86400"
    return resposta


for _nome, _tipo in (
    ("manifest.webmanifest", "application/manifest+json"),
    ("icone-192.png", "image/png"),
    ("icone-512.png", "image/png"),
    ("sw.js", "text/javascript"),
    ("jmuxer.min.js", "text/javascript"),
):
    _rota_arquivo_site(_nome, _tipo)


@app.route("/status")
def status():
    return jsonify({"ok": True, "endereco": f"http://{ip_da_rede()}:{PORTA}"})


# ---------- Login ----------
def sem_acento(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c)).casefold().strip()


def achar_conta(digitado, usuarios=None):
    """Acha a conta pelo usuário de entrada, pelo e-mail ou pelo nome de exibição.
    Devolve (usuario, erro). Nome repetido em mais de uma conta não vale."""
    usuarios = usuarios if usuarios is not None else ler_usuarios()
    bruto = re.sub(r"\s+", " ", str(digitado or "")).strip()
    if bruto.lower() in usuarios:
        return bruto.lower(), ""
    if "@" in bruto:
        donos = [u for u, i in usuarios.items() if i.get("email", "").lower() == bruto.lower()]
        if len(donos) > 1:
            return "", "Esse e-mail está em mais de uma conta. Digite o usuário."
        return (donos[0], "") if donos else ("", "")
    chave = sem_acento(bruto)
    if not chave:
        return "", ""
    donos = [u for u, i in usuarios.items() if i.get("nome") and sem_acento(i["nome"]) == chave]
    if len(donos) > 1:
        return "", "Tem mais de uma pessoa com esse nome. Entre com o seu usuário."
    return (donos[0], "") if donos else ("", "")


@app.route("/api/login", methods=["POST"])
def login():
    ip = ip_cliente()
    if bloqueado_por_tentativas(ip):
        return jsonify({"erro": "Muitas tentativas. Espere 5 minutos."}), 429

    dados = request.get_json(silent=True) or {}
    senha = str(dados.get("senha", ""))
    usuarios = ler_usuarios()
    usuario, aviso = achar_conta(dados.get("usuario", ""), usuarios)
    if aviso:
        return jsonify({"erro": aviso}), 400

    info = usuarios.get(usuario)
    hash_salvo = info["hash"] if info else None
    # Confere sempre uma senha, mesmo se o usuário não existe (evita pistas)
    senha_ok = check_password_hash(hash_salvo or HASH_FALSO, senha)

    if not hash_salvo or not senha_ok:
        tentativas_login.setdefault(ip, []).append(time.time())
        if len([t for t in tentativas_login[ip] if time.time() - t < 300]) == 5:
            notificar(f"5 tentativas erradas de entrar no site (aparelho {ip}, usuário \"{usuario[:20]}\"). "
                      "Ele ficou bloqueado por 5 minutos.", "seguranca", "admin", "historico")
        return jsonify({"erro": "Usuário ou senha errados."}), 401

    if info.get("pendente"):
        return jsonify({"erro": "Sua conta está esperando o administrador aprovar."}), 403
    confianca = ""
    if info.get("dois_fatores"):
        recusa, confianca = conferir_segundo_passo(usuario, info, dados, ip)
        if recusa:
            return recusa
    tentativas_login.pop(ip, None)  # só zera depois do código: senão dava pra tentar códigos sem fim
    token = serializador.dumps({"u": usuario})
    return jsonify({"token": token, "confianca": confianca, "usuario": usuario, "papel": info["papel"],
                    "nome": info.get("nome") or usuario, "foto_v": info.get("foto_v", 0)})


@app.route("/api/eu")
@exige_login
def eu():
    info = ler_usuarios().get(request.usuario, {})
    return jsonify({"usuario": request.usuario, "papel": request.papel,
                    "nome": info.get("nome") or request.usuario, "foto_v": info.get("foto_v", 0),
                    "tour_visto": bool(info.get("tour_visto"))})


@app.route("/api/eu/tour", methods=["POST"])
@exige_login
def marcar_tour_visto():
    """Guarda no servidor que a pessoa já viu o tour (vale em qualquer aparelho e endereço)."""
    usuarios = ler_usuarios()
    if request.usuario in usuarios and not usuarios[request.usuario].get("tour_visto"):
        usuarios[request.usuario]["tour_visto"] = True
        salvar_usuarios(usuarios)
    return jsonify({"ok": True})


# ---------- Usuários (só o administrador mexe) ----------
@app.route("/api/usuarios")
@exige_admin
def listar_usuarios():
    usuarios = ler_usuarios()
    return jsonify({"usuarios": [
        {"usuario": u, "papel": i["papel"], "email": i.get("email", ""), "telefone": i.get("telefone", ""),
         "nome": i.get("nome", ""), "foto_v": i.get("foto_v", 0), "pendente": bool(i.get("pendente")),
         "dois_fatores": bool(i.get("dois_fatores"))}
        for u, i in sorted(usuarios.items(), key=lambda par: (not par[1].get("pendente"), par[0]))
    ]})


@app.route("/api/usuarios", methods=["POST"])
@exige_admin
def criar_usuario():
    dados = request.get_json(silent=True) or {}
    nome = str(dados.get("usuario", "")).strip().lower()
    senha = str(dados.get("senha", ""))
    papel = dados.get("papel") if dados.get("papel") in PAPEIS else "usuario"
    if not NOME_USUARIO_RE.match(nome):
        return jsonify({"erro": "Usuário inválido: 3 a 20 letras minúsculas, números, . _ -"}), 400
    if len(senha) < 8:
        return jsonify({"erro": "A senha precisa ter pelo menos 8 caracteres."}), 400
    contato, erro = limpar_contato(dados)
    if erro:
        return jsonify({"erro": erro}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        if nome in usuarios:
            return jsonify({"erro": "Esse usuário já existe."}), 409
        usuarios[nome] = {"hash": generate_password_hash(senha), "papel": papel}
        usuarios[nome].update({k: v for k, v in contato.items() if v})
        if limpar_nome_exibicao(dados.get("nome")):
            usuarios[nome]["nome"] = limpar_nome_exibicao(dados.get("nome"))
        salvar_usuarios(usuarios)
    registrar("site", request.usuario, f"Criou o usuário {nome} ({papel})", True)
    return jsonify({"usuario": nome, "papel": papel}), 201


@app.route("/api/usuarios/<nome>", methods=["DELETE"])
@exige_admin
def apagar_usuario(nome):
    if nome == request.usuario:
        return jsonify({"erro": "Você não pode apagar o próprio usuário."}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        if nome not in usuarios:
            return jsonify({"erro": "usuário não encontrado"}), 404
        apagar_foto(usuarios[nome])
        del usuarios[nome]
        salvar_usuarios(usuarios)
    registrar("site", request.usuario, f"Apagou o usuário {nome}", True)
    return jsonify({"ok": True})


@app.route("/api/usuarios/<nome>", methods=["PUT"])
@exige_admin
def editar_usuario(nome):
    """Troca a senha, o papel, o e-mail e/ou o telefone de um usuário."""
    dados = request.get_json(silent=True) or {}
    contato, erro = limpar_contato(dados)
    if erro:
        return jsonify({"erro": erro}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        if nome not in usuarios:
            return jsonify({"erro": "usuário não encontrado"}), 404
        if "papel" in dados:
            papel = dados.get("papel")
            if papel not in PAPEIS:
                return jsonify({"erro": "papel inválido"}), 400
            if nome == request.usuario and papel != "admin":
                return jsonify({"erro": "Você não pode tirar o seu próprio acesso de administrador."}), 400
            usuarios[nome]["papel"] = papel
        if dados.get("senha"):
            senha = str(dados["senha"])
            if len(senha) < 8:
                return jsonify({"erro": "A senha precisa ter pelo menos 8 caracteres."}), 400
            usuarios[nome]["hash"] = generate_password_hash(senha)
        usuarios[nome].update(contato)
        if "nome" in dados:
            exibicao = limpar_nome_exibicao(dados.get("nome"))
            if exibicao is None:
                return jsonify({"erro": "Nome inválido (até 40 letras)."}), 400
            usuarios[nome]["nome"] = exibicao
        if dados.get("tirar_codigo") and nome != request.usuario:  # a pessoa perdeu o celular: outro administrador libera
            usuarios[nome].pop("dois_fatores", None)
        aprovou = bool(dados.get("aprovar")) and usuarios[nome].pop("pendente", None)
        salvar_usuarios(usuarios)
    if aprovou:
        notificar("Bem-vindo(a)! Sua conta foi aprovada. Coloque sua foto em Minha conta.", "conta", nome, "conta")
    registrar("site", request.usuario, f"{'Aprovou' if aprovou else 'Alterou'} o usuário {nome}", True)
    return jsonify({"ok": True})


# ---------- Código de 6 dígitos no login (app autenticador) ----------
import struct  # noqa: E402

serializador_confia = URLSafeTimedSerializer(_segredo, salt="casa-aparelho-confiado")
DIAS_CONFIADO = 30
_codigo_novo = {}    # usuario -> segredo esperando a pessoa confirmar
_codigo_usado = {}   # usuario -> último intervalo aceito (o mesmo código não vale duas vezes)
_codigo_errado = {}  # usuario -> horários dos códigos errados (vale pra qualquer IP)


def codigo_do_momento(segredo, passo):
    chave = base64.b32decode(segredo + "=" * (-len(segredo) % 8))
    h = _hmac.new(chave, struct.pack(">Q", passo), _hashlib.sha1).digest()
    i = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[i:i + 4])[0] & 0x7FFFFFFF) % 1000000)


def codigo_confere(usuario, segredo, digitado):
    digitado = re.sub(r"\s", "", str(digitado or ""))
    if not re.fullmatch(r"[0-9]{6}", digitado):
        return False
    agora = int(time.time() // 30)
    for passo in (agora, agora - 1, agora + 1):
        if passo > _codigo_usado.get(usuario, 0) and _hmac.compare_digest(codigo_do_momento(segredo, passo), digitado):
            _codigo_usado[usuario] = passo
            return True
    return False


def _hash_reserva(usuario, codigo):
    limpo = re.sub(r"[^a-z0-9]", "", str(codigo or "").lower())
    return _hmac.new(_segredo.encode(), f"codigo-reserva:{usuario}:{limpo}".encode(), _hashlib.sha256).hexdigest()


def segredo_do_codigo(info):
    return decifrar(base64.b64decode(info["dois_fatores"]["segredo"])).decode()


def conferir_segundo_passo(usuario, info, dados, ip):
    """Depois da senha certa. Devolve (resposta de recusa ou None, recibo pra confiar neste aparelho)."""
    dois = info["dois_fatores"]
    try:
        recibo = serializador_confia.loads(str(dados.get("confianca") or ""), max_age=DIAS_CONFIADO * 86400)
        if recibo.get("u") == usuario and recibo.get("i") == dois.get("id"):
            return None, ""
    except (BadSignature, AttributeError):
        pass
    codigo = str(dados.get("codigo") or "").strip()
    if not codigo:
        return jsonify({"precisa_codigo": True}), ""
    agora = time.time()
    with trava_arquivos:
        erros = _codigo_errado[usuario] = [t for t in _codigo_errado.get(usuario, []) if agora - t < 900]
        if len(erros) >= 10:
            return (jsonify({"erro": "Muitos códigos errados. Espere 15 minutos."}), 429), ""
        certo = codigo_confere(usuario, segredo_do_codigo(info), codigo)
        if not certo:
            marca = _hash_reserva(usuario, codigo)
            usuarios = ler_usuarios()
            reservas = (usuarios.get(usuario, {}).get("dois_fatores") or {}).get("reservas", [])
            if marca in reservas:  # código de reserva: vale uma vez só
                usuarios[usuario]["dois_fatores"]["reservas"] = [r for r in reservas if r != marca]
                salvar_usuarios(usuarios)
                certo = True
        if not certo:
            erros.append(agora)
            tentativas_login.setdefault(ip, []).append(agora)
    if not certo:
        if len(erros) == 5:
            notificar(f"Alguém acertou a senha de {usuario} e errou o código de 6 dígitos 5 vezes. Se não foi você, troque a senha.",
                      "seguranca", usuario, "conta")
        return (jsonify({"erro": "Código errado. Use o que está aparecendo agora no aplicativo.", "precisa_codigo": True}), 401), ""
    _codigo_errado.pop(usuario, None)
    return None, serializador_confia.dumps({"u": usuario, "i": dois.get("id")}) if dados.get("confiar") else ""


@app.route("/api/eu/codigo", methods=["POST"])
@exige_login
def rota_codigo_login():
    d, ip = request.get_json(silent=True) or {}, ip_cliente()
    if bloqueado_por_tentativas(ip):
        return jsonify({"erro": "Muitas tentativas. Espere 5 minutos."}), 429
    info, acao = ler_usuarios().get(request.usuario, {}), d.get("acao")
    if acao in ("novo", "desligar") and not check_password_hash(info.get("hash") or HASH_FALSO, str(d.get("senha", ""))):
        tentativas_login.setdefault(ip, []).append(time.time())
        return jsonify({"erro": "Senha errada."}), 400
    if acao == "novo":
        segredo = _codigo_novo[request.usuario] = base64.b32encode(secrets.token_bytes(20)).decode()
        nome = urllib.parse.quote(f"Casa Conectada:{request.usuario}")
        return jsonify({"segredo": segredo, "uri": f"otpauth://totp/{nome}?secret={segredo}&issuer=Casa%20Conectada"})
    if acao == "confirmar":
        segredo = _codigo_novo.get(request.usuario)
        if not segredo:
            return jsonify({"erro": "Comece de novo."}), 400
        if not codigo_confere(request.usuario, segredo, d.get("codigo")):
            tentativas_login.setdefault(ip, []).append(time.time())
            return jsonify({"erro": "Código errado. Confira se a hora do celular está certa."}), 400
        _codigo_novo.pop(request.usuario, None)
        reservas = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
        novo = {"id": secrets.token_hex(6), "segredo": base64.b64encode(cifrar(segredo.encode())).decode(),
                "reservas": [_hash_reserva(request.usuario, r) for r in reservas]}
    elif acao == "desligar":
        novo, reservas = None, []
    else:
        return jsonify({"erro": "ação desconhecida"}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        usuarios[request.usuario].pop("dois_fatores", None)
        if novo:
            usuarios[request.usuario]["dois_fatores"] = novo
        salvar_usuarios(usuarios)
    registrar("site", request.usuario, ("Ligou" if novo else "Desligou") + " o código de 6 dígitos no login", True)
    return jsonify({"ok": True, "reservas": reservas})


def tirar_codigo_pelo_terminal(usuario):
    """No próprio computador do servidor: python servidor.py --tirar-codigo USUARIO (perdeu o celular e os códigos de reserva)."""
    with trava_arquivos:
        usuarios = ler_usuarios()
        if usuario not in usuarios:
            print("Usuário não encontrado:", usuario)
            return
        usuarios[usuario].pop("dois_fatores", None)
        salvar_usuarios(usuarios)
    print("Pronto:", usuario, "entra só com a senha de novo.")


# ---------- E-mail: códigos para recuperar a senha ----------
import smtplib  # noqa: E402
import ssl  # noqa: E402
import hashlib as _hashlib  # noqa: E402
import hmac as _hmac  # noqa: E402
from email.message import EmailMessage  # noqa: E402

ARQ_EMAIL = PASTA_DADOS / "email.json"  # Gmail e senha de app que o site usa para enviar
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")
TELEFONE_RE = re.compile(r"^[0-9()+\-\s]{8,20}$")
VALIDADE_CODIGO = 10 * 60  # o código vale 10 minutos
codigos_senha = {}  # usuario -> {"hash", "expira", "tentativas", "enviado"}


def limpar_contato(dados):
    """Confere e-mail e telefone vindos do site. Devolve (campos, erro)."""
    campos = {}
    if "email" in dados:
        email = str(dados.get("email") or "").strip().lower()
        if email and not EMAIL_RE.match(email):
            return None, "E-mail inválido. Exemplo: nome@gmail.com"
        campos["email"] = email
    if "telefone" in dados:
        telefone = str(dados.get("telefone") or "").strip()
        if telefone and not TELEFONE_RE.match(telefone):
            return None, "Telefone inválido. Exemplo: (83) 99999-9999"
        campos["telefone"] = telefone
    return campos, ""


def mascarar_email(email):
    nome, _, dominio = email.partition("@")
    return (nome[:2] + "***" if len(nome) > 2 else nome[:1] + "***") + "@" + dominio


def config_email():
    cfg = ler_json(ARQ_EMAIL, {})
    return str(cfg.get("gmail", "")).strip(), str(cfg.get("senha_app", "")).replace(" ", "").strip()


def enviar_email(para, assunto, texto):
    gmail, senha = config_email()
    if not gmail or not senha:
        raise RuntimeError("O envio de e-mail ainda não foi configurado (aba Usuários).")
    msg = EmailMessage()
    msg["From"] = f"Casa Conectada <{gmail}>"
    msg["To"] = para
    msg["Subject"] = assunto
    msg.set_content(texto)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=20) as s:
            s.login(gmail, senha)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("O Gmail recusou o login: confira o e-mail e a senha de app (16 letras).")
    except (OSError, smtplib.SMTPException) as erro:
        raise RuntimeError(f"Não consegui enviar o e-mail: {erro}")


def hash_codigo(usuario, codigo):
    return _hmac.new(_segredo.encode(), f"codigo-senha:{usuario}:{codigo}".encode(), _hashlib.sha256).hexdigest()


@app.route("/api/email/config")
@exige_admin
def ver_config_email():
    gmail, senha = config_email()
    return jsonify({"gmail": gmail, "configurado": bool(gmail and senha)})


@app.route("/api/email/config", methods=["POST"])
@exige_admin
def salvar_config_email():
    dados = request.get_json(silent=True) or {}
    gmail = str(dados.get("gmail", "")).strip().lower()
    senha = str(dados.get("senha_app", "")).replace(" ", "").strip()
    if not EMAIL_RE.match(gmail):
        return jsonify({"erro": "Coloque o Gmail que vai enviar os códigos."}), 400
    atual_gmail, atual_senha = config_email()
    if not senha:
        senha = atual_senha if atual_gmail == gmail else ""
    if len(senha) != 16 or not senha.isalpha():
        return jsonify({"erro": "A senha de app do Google tem 16 letras (pode colar com os espaços)."}), 400
    salvar_json(ARQ_EMAIL, {"gmail": gmail, "senha_app": senha, "atualizado": time.time()})
    avisar_mudanca()
    registrar("site", request.usuario, "Configurou o e-mail do site", True)
    return jsonify({"ok": True})


@app.route("/api/email/teste", methods=["POST"])
@exige_admin
def testar_email():
    gmail, _ = config_email()
    para = ler_usuarios().get(request.usuario, {}).get("email") or gmail
    try:
        enviar_email(para, "Casa Conectada: teste de e-mail",
                     "Se você recebeu esta mensagem, o envio de códigos do Casa Conectada está funcionando.")
    except RuntimeError as erro:
        return jsonify({"erro": str(erro)}), 502
    return jsonify({"ok": True, "para": para})


@app.route("/api/senha/esqueci", methods=["POST"])
def senha_esqueci():
    ip = ip_cliente()
    if bloqueado_por_tentativas(ip):
        return jsonify({"erro": "Muitas tentativas. Espere 5 minutos."}), 429
    usuarios = ler_usuarios()
    usuario, aviso = achar_conta((request.get_json(silent=True) or {}).get("usuario", ""), usuarios)
    if aviso:
        return jsonify({"erro": aviso}), 400
    info = usuarios.get(usuario)
    if not info:
        tentativas_login.setdefault(ip, []).append(time.time())
        return jsonify({"erro": "Não achei nenhuma conta com esse usuário ou e-mail."}), 404
    if not info.get("email"):
        return jsonify({"erro": "Esse usuário não tem e-mail cadastrado. Peça ao administrador para trocar a senha."}), 400
    anterior = codigos_senha.get(usuario)
    if anterior and time.time() - anterior["enviado"] < 60:
        return jsonify({"erro": "Já mandei um código agora há pouco. Espere 1 minuto para pedir outro."}), 429
    codigo = f"{secrets.randbelow(1000000):06d}"
    try:
        enviar_email(info["email"], f"Casa Conectada: seu código é {codigo}",
                     f"Olá, {usuario}!\n\nSeu código para criar uma senha nova no Casa Conectada é:\n\n"
                     f"    {codigo}\n\nEle vale por 10 minutos. Se não foi você que pediu, ignore este e-mail.")
    except RuntimeError as erro:
        return jsonify({"erro": str(erro)}), 502
    codigos_senha[usuario] = {"hash": hash_codigo(usuario, codigo), "expira": time.time() + VALIDADE_CODIGO,
                              "tentativas": 0, "enviado": time.time()}
    registrar("site", usuario, "Pediu código para trocar a senha", True)
    return jsonify({"ok": True, "para": mascarar_email(info["email"]), "usuario": usuario})


@app.route("/api/senha/redefinir", methods=["POST"])
def senha_redefinir():
    dados = request.get_json(silent=True) or {}
    usuario = str(dados.get("usuario", "")).strip().lower()
    codigo = str(dados.get("codigo", "")).strip()
    nova = str(dados.get("nova", ""))
    pedido = codigos_senha.get(usuario)
    if not pedido or time.time() > pedido["expira"]:
        codigos_senha.pop(usuario, None)
        return jsonify({"erro": "Código vencido ou não pedido. Peça um código novo."}), 400
    if pedido["tentativas"] >= 5:
        codigos_senha.pop(usuario, None)
        return jsonify({"erro": "Errou o código muitas vezes. Peça um código novo."}), 429
    if not _hmac.compare_digest(pedido["hash"], hash_codigo(usuario, codigo)):
        pedido["tentativas"] += 1
        return jsonify({"erro": f"Código errado. Restam {5 - pedido['tentativas']} tentativas."}), 400
    if len(nova) < 8:
        return jsonify({"erro": "A senha nova precisa ter pelo menos 8 caracteres."}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        if usuario not in usuarios:
            return jsonify({"erro": "Usuário não encontrado."}), 404
        usuarios[usuario]["hash"] = generate_password_hash(nova)
        salvar_usuarios(usuarios)
    codigos_senha.pop(usuario, None)
    registrar("site", usuario, "Trocou a senha pelo código do e-mail", True)
    notificar("Sua senha foi trocada pelo código do e-mail. Se não foi você, avise o administrador.",
              "seguranca", usuario, "conta")
    return jsonify({"ok": True})


@app.route("/api/eu/conta")
@exige_login
def minha_conta():
    info = ler_usuarios().get(request.usuario, {})
    return jsonify({"usuario": request.usuario, "email": info.get("email", ""), "telefone": info.get("telefone", ""),
                    "nome": info.get("nome", ""), "foto_v": info.get("foto_v", 0),
                    "dois_fatores": bool(info.get("dois_fatores"))})


@app.route("/api/eu/conta", methods=["POST"])
@exige_login
def salvar_minha_conta():
    dados = request.get_json(silent=True) or {}
    campos, erro = limpar_contato(dados)
    if erro:
        return jsonify({"erro": erro}), 400
    if "nome" in dados:
        exibicao = limpar_nome_exibicao(dados.get("nome"))
        if exibicao is None:
            return jsonify({"erro": "Coloque como você quer ser chamado (até 40 letras)."}), 400
        campos["nome"] = exibicao
    with trava_arquivos:
        usuarios = ler_usuarios()
        usuarios[request.usuario].update(campos)
        salvar_usuarios(usuarios)
    return jsonify({"ok": True})


@app.route("/api/eu/senha", methods=["POST"])
@exige_login
def trocar_minha_senha():
    dados = request.get_json(silent=True) or {}
    ip = ip_cliente()
    if bloqueado_por_tentativas(ip):
        return jsonify({"erro": "Muitas tentativas. Espere 5 minutos."}), 429
    with trava_arquivos:
        usuarios = ler_usuarios()
        info = usuarios.get(request.usuario)
        if not info or not check_password_hash(info["hash"], str(dados.get("atual", ""))):
            tentativas_login.setdefault(ip, []).append(time.time())
            return jsonify({"erro": "A senha atual está errada."}), 400
        nova = str(dados.get("nova", ""))
        if len(nova) < 8:
            return jsonify({"erro": "A senha nova precisa ter pelo menos 8 caracteres."}), 400
        info["hash"] = generate_password_hash(nova)
        salvar_usuarios(usuarios)
    registrar("site", request.usuario, "Trocou a própria senha", True)
    return jsonify({"ok": True})


# ---------- Perfil (foto e nome) e cadastro pelo site ----------
PASTA_FOTOS = PASTA_DADOS / "fotos"  # fotos de perfil dos usuários
LIMITE_FOTO = 5 * 1024 * 1024
MAX_PENDENTES = 20
cadastros_por_ip = {}  # ip -> horários dos cadastros feitos (evita enxurrada)


def limpar_nome_exibicao(texto):
    nome = re.sub(r"\s+", " ", str(texto or "")).strip()
    if not nome or len(nome) > 40:
        return None
    return nome


def apagar_foto(info):
    if info.get("foto"):
        try:
            (PASTA_FOTOS / Path(info["foto"]).name).unlink()
        except OSError:
            pass


@app.route("/api/eu/foto", methods=["POST"])
@exige_login
def enviar_minha_foto():
    limitar_corpo(LIMITE_FOTO)
    arquivo = request.files.get("foto")
    if arquivo is None:
        return jsonify({"erro": "Escolha uma imagem."}), 400
    cabeca = arquivo.stream.read(12)
    arquivo.stream.seek(0)
    extensao = tipo_da_imagem(cabeca)
    if extensao is None:
        return jsonify({"erro": "Use uma imagem JPG, PNG ou WEBP."}), 400
    PASTA_FOTOS.mkdir(parents=True, exist_ok=True)
    with trava_arquivos:
        usuarios = ler_usuarios()
        info = usuarios[request.usuario]
        apagar_foto(info)
        nome_arquivo = request.usuario + extensao
        arquivo.save(PASTA_FOTOS / nome_arquivo)
        info["foto"] = nome_arquivo
        info["foto_v"] = int(time.time())
        salvar_usuarios(usuarios)
    return jsonify({"ok": True, "foto_v": info["foto_v"]})


@app.route("/api/eu/foto", methods=["DELETE"])
@exige_login
def apagar_minha_foto():
    with trava_arquivos:
        usuarios = ler_usuarios()
        info = usuarios[request.usuario]
        apagar_foto(info)
        info.pop("foto", None)
        info.pop("foto_v", None)
        salvar_usuarios(usuarios)
    return jsonify({"ok": True})


@app.route("/api/usuarios/<nome>/foto")
@exige_login
def ver_foto_usuario(nome):
    info = ler_usuarios().get(nome)
    if not info or not info.get("foto"):
        return jsonify({"erro": "sem foto"}), 404
    caminho = PASTA_FOTOS / Path(info["foto"]).name
    if not caminho.is_file() or caminho.suffix not in TIPOS_IMAGEM:
        return jsonify({"erro": "sem foto"}), 404
    return send_file(caminho, mimetype=TIPOS_IMAGEM[caminho.suffix], max_age=0)


@app.route("/api/cadastro", methods=["POST"])
def cadastro():
    """Qualquer um da rede de casa pode pedir uma conta; ela só funciona depois que o administrador aprovar."""
    ip = ip_cliente()
    agora = time.time()
    recentes = [t for t in cadastros_por_ip.get(ip, []) if agora - t < 3600]
    if len(recentes) >= 3:
        return jsonify({"erro": "Muitos cadastros feitos deste aparelho. Tente de novo mais tarde."}), 429
    dados = request.get_json(silent=True) or {}
    usuario = str(dados.get("usuario", "")).strip().lower()
    nome = limpar_nome_exibicao(dados.get("nome"))
    senha = str(dados.get("senha", ""))
    if not NOME_USUARIO_RE.match(usuario):
        return jsonify({"erro": "Usuário inválido: 3 a 20 letras minúsculas, números, . _ - (sem espaço e sem acento)."}), 400
    if not nome:
        return jsonify({"erro": "Coloque como você quer ser chamado (até 40 letras)."}), 400
    if len(senha) < 8:
        return jsonify({"erro": "A senha precisa ter pelo menos 8 caracteres."}), 400
    contato, erro = limpar_contato({"email": dados.get("email", "")})
    if erro:
        return jsonify({"erro": erro}), 400
    if not contato.get("email"):
        return jsonify({"erro": "Coloque seu e-mail (serve para recuperar a senha)."}), 400
    with trava_arquivos:
        usuarios = ler_usuarios()
        if usuario in usuarios:
            return jsonify({"erro": "Esse usuário já existe. Escolha outro (ex: " + usuario[:17] + "2)."}), 409
        if sum(1 for i in usuarios.values() if i.get("pendente")) >= MAX_PENDENTES:
            return jsonify({"erro": "Muitas contas esperando aprovação. Fale com o administrador."}), 429
        usuarios[usuario] = {"hash": generate_password_hash(senha), "papel": "usuario", "nome": nome,
                             "email": contato["email"], "pendente": True}
        salvar_usuarios(usuarios)
    cadastros_por_ip.setdefault(ip, recentes).append(agora)
    registrar("site", usuario, f"Pediu uma conta ({nome})", True)
    notificar(f"{nome} (@{usuario}) pediu uma conta. Toque para aprovar.", "conta", "admin", "usuarios")
    return jsonify({"ok": True}), 201


# ---------- Notificações (o sininho do site) ----------
MAX_NOTIFICACOES = 150


def notificar(texto, tipo="info", para="admin", link=""):
    """Cria um aviso. para: "admin" (todos os administradores), "todos" ou o nome de um usuário."""
    try:
        with trava_arquivos:
            lista = [n for n in ler_json(ARQ_NOTIFICACOES, []) if isinstance(n, dict)]
            lista.append({"id": secrets.token_hex(5), "t": time.time(), "tipo": tipo, "texto": str(texto)[:220],
                          "para": para, "link": link, "lidos": []})
            salvar_json(ARQ_NOTIFICACOES, lista[-MAX_NOTIFICACOES:])
        threading.Thread(target=avisar_celulares, args=(str(texto)[:220], para, link, tipo), daemon=True).start()
        threading.Thread(target=avisar_telegram, args=(str(texto)[:220], para, tipo), daemon=True).start()
    except Exception as erro:  # aviso nunca derruba nada
        print("Não consegui criar a notificação:", erro)


def notificacao_visivel(n, usuario, papel):
    para = n.get("para", "admin")
    return para == "todos" or para == usuario or (para == "admin" and papel == "admin")


@app.route("/api/notificacoes")
@exige_login
def listar_notificacoes():
    itens = [n for n in ler_json(ARQ_NOTIFICACOES, []) if isinstance(n, dict)
             and notificacao_visivel(n, request.usuario, request.papel)]
    itens.sort(key=lambda n: n.get("t", 0), reverse=True)
    saida = [{"id": n["id"], "t": n.get("t", 0), "tipo": n.get("tipo", "info"), "texto": n.get("texto", ""),
              "link": n.get("link", ""), "lida": request.usuario in n.get("lidos", [])} for n in itens[:60]]
    return jsonify({"itens": saida, "nao_lidas": sum(1 for n in saida if not n["lida"])})


@app.route("/api/notificacoes/lidas", methods=["POST"])
@exige_login
def marcar_notificacoes():
    ids = (request.get_json(silent=True) or {}).get("ids")
    with trava_arquivos:
        lista = [n for n in ler_json(ARQ_NOTIFICACOES, []) if isinstance(n, dict)]
        mudou = False
        for n in lista:
            if (ids == "todas" or (isinstance(ids, list) and n.get("id") in ids)) \
                    and notificacao_visivel(n, request.usuario, request.papel) \
                    and request.usuario not in n.get("lidos", []):
                n["lidos"] = list(n.get("lidos", [])) + [request.usuario]
                mudou = True
        if mudou:
            salvar_json(ARQ_NOTIFICACOES, lista)
    return jsonify({"ok": True})


# ---------- Enviar arquivos pra alguém (tipo LocalSend) ----------
@app.route("/api/usuarios/nomes")
@exige_login
def nomes_dos_usuarios():
    """Lista simples pra escolher pra quem mandar (qualquer usuário logado vê)."""
    return jsonify({"usuarios": [
        {"usuario": u, "nome": i.get("nome") or u, "foto_v": i.get("foto_v", 0)}
        for u, i in sorted(ler_usuarios().items()) if not i.get("pendente")
    ]})


def pasta_de_recebidos(para):
    """'' = pasta da casa; senão Recebidos/<usuario>. Cria se não existir. Devolve o caminho relativo."""
    if not para:
        return ""
    if para not in ler_usuarios():
        return None
    relativo = f"Recebidos/{para}"
    alvo = caminho_seguro(relativo)
    if alvo is None:
        return None
    alvo.mkdir(parents=True, exist_ok=True)
    return relativo


@app.route("/api/enviar/preparar", methods=["POST"])
@exige_login
def preparar_envio():
    para = str((request.get_json(silent=True) or {}).get("para", "")).strip().lower()
    caminho = pasta_de_recebidos(para)
    if caminho is None:
        return jsonify({"erro": "Usuário não encontrado."}), 404
    return jsonify({"caminho": caminho})


@app.route("/api/enviar/aviso", methods=["POST"])
@exige_login
def aviso_de_envio():
    dados = request.get_json(silent=True) or {}
    para = str(dados.get("para", "")).strip().lower()
    nomes = [str(n)[:60] for n in (dados.get("nomes") or [])][:50]
    if not nomes:
        return jsonify({"ok": True})
    usuarios = ler_usuarios()
    quem = usuarios.get(request.usuario, {}).get("nome") or request.usuario
    qtd = len(nomes)
    oque = "1 arquivo" if qtd == 1 else f"{qtd} arquivos"
    lista = ", ".join(nomes[:3]) + ("…" if qtd > 3 else "")
    if para and para in usuarios:
        if para != request.usuario:
            notificar(f"{quem} te mandou {oque}: {lista}", "arquivo", para, f"arquivos:Recebidos/{para}")
        destino = usuarios[para].get("nome") or para
    else:
        notificar(f"{quem} colocou {oque} na pasta da casa: {lista}", "arquivo", "todos", "arquivos:")
        destino = "pasta da casa"
    registrar("site", request.usuario, f"Enviou {oque} para {destino}", True)
    return jsonify({"ok": True})


# ---------- Dispositivos ----------
def ip_valido(texto):
    try:
        ip = ipaddress.ip_address(texto)
    except ValueError:
        return None
    if ip.version != 4 or ip.is_loopback or not e_rede_local(ip):
        return None
    return str(ip)


def listar_dispositivos_salvos():
    with trava_arquivos:
        return ler_json(ARQ_DISPOSITIVOS, [])


def achar_dispositivo(id_disp):
    return next(
        (d for d in listar_dispositivos_salvos() if d.get("id") == id_disp), None
    )


@app.route("/api/dispositivos", methods=["GET"])
@exige_login
def listar_dispositivos():
    lista = listar_dispositivos_salvos()
    return jsonify({"dispositivos": lista, "conflitos": conflitos_de_ip(lista)})


def validar_dados_aparelho(dados):
    """Confere nome, IP, tipo e MAC. Devolve (campos, erro)."""
    nome = str(dados.get("nome", "")).strip()
    tipo = str(dados.get("tipo", "outro"))
    ip = ip_valido(str(dados.get("ip", "")).strip())
    mac = str(dados.get("mac", "")).strip()
    if not nome or len(nome) > 40:
        return None, "Nome inválido (até 40 letras)."
    if ip is None:
        return None, "IP inválido. Use o IP da rede de casa, ex: 192.168.0.20"
    if ip == ip_da_rede():
        return None, f"{ip} é o IP deste PC (o servidor), não da TV. Use o botão Procurar TVs para achar o IP certo."
    if mac and not MAC_RE.match(mac):
        return None, "MAC inválido. Exemplo: AA:BB:CC:DD:EE:FF"
    if tipo not in TIPOS:
        tipo = "outro"
    campos = {"nome": nome, "ip": ip, "tipo": tipo}
    campos["mac"] = mac.upper().replace("-", ":") if mac else ""
    return campos, ""


@app.route("/api/dispositivos", methods=["POST"])
@exige_admin
def adicionar_dispositivo():
    campos, erro = validar_dados_aparelho(request.get_json(silent=True) or {})
    if campos is None:
        return jsonify({"erro": erro}), 400
    novo = {"id": secrets.token_hex(4), "nome": campos["nome"], "ip": campos["ip"], "tipo": campos["tipo"]}
    if campos["mac"]:
        novo["mac"] = campos["mac"]
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        lista.append(novo)
        salvar_json(ARQ_DISPOSITIVOS, lista)
    return jsonify(novo), 201


@app.route("/api/dispositivos/<id_disp>", methods=["PUT"])
@exige_admin
def editar_dispositivo(id_disp):
    campos, erro = validar_dados_aparelho(request.get_json(silent=True) or {})
    if campos is None:
        return jsonify({"erro": erro}), 400
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        alvo = next((d for d in lista if d.get("id") == id_disp), None)
        if alvo is None:
            return jsonify({"erro": "dispositivo não encontrado"}), 404
        ip_antigo = alvo.get("ip")
        alvo.update({"nome": campos["nome"], "ip": campos["ip"], "tipo": campos["tipo"]})
        if campos["mac"]:
            alvo["mac"] = campos["mac"]
        else:
            alvo.pop("mac", None)
        salvar_json(ARQ_DISPOSITIVOS, lista)
    if ip_antigo != campos["ip"]:
        fechar_shell(ip_antigo + ":5555")
        cache_apps.pop(id_disp, None)
    registrar("site", request.usuario, f"Editou o aparelho {campos['nome']}", True)
    return jsonify(alvo)


def apagar_arquivo_capa(aparelho):
    nome = aparelho.get("capa")
    if nome:
        try:
            (PASTA_CAPAS / Path(nome).name).unlink()
        except OSError:
            pass


@app.route("/api/dispositivos/<id_disp>", methods=["DELETE"])
@exige_admin
def remover_dispositivo(id_disp):
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        alvo = next((d for d in lista if d.get("id") == id_disp), None)
        if alvo is None:
            return jsonify({"erro": "dispositivo não encontrado"}), 404
        salvar_json(ARQ_DISPOSITIVOS, [d for d in lista if d.get("id") != id_disp])
    apagar_arquivo_capa(alvo)
    return jsonify({"ok": True})


def tipo_da_imagem(cabeca):
    """Descobre o tipo pelos primeiros bytes (não confia no nome do arquivo)."""
    if cabeca.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if cabeca.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if cabeca[:4] == b"RIFF" and cabeca[8:12] == b"WEBP":
        return ".webp"
    return None


@app.route("/api/dispositivos/<id_disp>/capa", methods=["POST"])
@exige_admin
def enviar_capa(id_disp):
    limitar_corpo(LIMITE_CAPA)
    arquivo = request.files.get("capa")
    if arquivo is None:
        return jsonify({"erro": "Escolha uma imagem."}), 400
    cabeca = arquivo.stream.read(12)
    arquivo.stream.seek(0)
    extensao = tipo_da_imagem(cabeca)
    if extensao is None:
        return jsonify({"erro": "Use uma imagem JPG, PNG ou WEBP."}), 400
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        alvo = next((d for d in lista if d.get("id") == id_disp), None)
        if alvo is None:
            return jsonify({"erro": "dispositivo não encontrado"}), 404
        apagar_arquivo_capa(alvo)
        nome = alvo["id"] + extensao
        arquivo.save(PASTA_CAPAS / nome)
        alvo["capa"] = nome
        alvo["capa_v"] = int(time.time())
        salvar_json(ARQ_DISPOSITIVOS, lista)
    return jsonify(alvo)


@app.route("/api/dispositivos/<id_disp>/capa", methods=["DELETE"])
@exige_admin
def remover_capa(id_disp):
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        alvo = next((d for d in lista if d.get("id") == id_disp), None)
        if alvo is None:
            return jsonify({"erro": "dispositivo não encontrado"}), 404
        apagar_arquivo_capa(alvo)
        alvo.pop("capa", None)
        alvo.pop("capa_v", None)
        salvar_json(ARQ_DISPOSITIVOS, lista)
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/capa")
@exige_login
def ver_capa(id_disp):
    aparelho = achar_dispositivo(id_disp)
    if not aparelho or not aparelho.get("capa"):
        return jsonify({"erro": "sem capa"}), 404
    caminho = PASTA_CAPAS / Path(aparelho["capa"]).name
    if not caminho.is_file() or caminho.suffix not in TIPOS_IMAGEM:
        return jsonify({"erro": "sem capa"}), 404
    return send_file(caminho, mimetype=TIPOS_IMAGEM[caminho.suffix], max_age=0)


def ip_da_rede():
    """Só para mostrar no terminal o endereço para abrir em outros aparelhos."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def porta_aberta(ip, porta, limite=0.7):
    try:
        with socket.create_connection((ip, porta), timeout=limite):
            return True
    except Exception:  # noqa: BLE001  (OSError e, no Windows 7, LookupError)
        return False


def aparelho_respondendo(d):
    if d.get("agente") and d["id"] in globals().get("agentes_vivos", {}):
        return True
    portas = PORTAS_STATUS.get(d.get("tipo"), PORTAS_STATUS["outro"])
    return any(porta_aberta(d["ip"], p) for p in portas)


@app.route("/api/dispositivos/status")
@exige_login
def status_dispositivos():
    lista = listar_dispositivos_salvos()
    if not lista:
        return jsonify({"status": {}})
    with ThreadPoolExecutor(max_workers=8) as pool:
        resultados = list(pool.map(aparelho_respondendo, lista))
    apps = {}
    for d in lista:
        info = estado_uso_tv["agora"].get(d["id"]) or {}
        if info.get("ligada") and time.time() - info.get("quando", 0) < 400:
            apps[d["id"]] = nome_app_bonito(info.get("app", "")) or "Ligada"
        elif info.get("ligada") is False and time.time() - info.get("quando", 0) < 400:
            apps[d["id"]] = "Tela desligada"
    return jsonify({"status": {d["id"]: r for d, r in zip(lista, resultados)}, "apps": apps, "ips": {d["id"]: d["ip"] for d in lista}})


# ---------- ADB (teclas, apps, texto) ----------
def conectar(alvo):
    resultado = subprocess.run(
        [ADB, "connect", alvo], timeout=5, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SEM_JANELA
    )
    mensagem = (resultado.stdout + resultado.stderr).strip()
    if resultado.returncode != 0 or "connected to" not in mensagem.lower():
        return False, mensagem or "Não foi possível conectar ao aparelho"
    conexoes.add(alvo)
    if alvo not in identificados:
        identificados.add(alvo)
        threading.Thread(target=identificar_aparelho, args=(alvo,), daemon=True).start()
    return True, mensagem


COMANDO_IDENTIFICAR = (
    "getprop ro.serialno; getprop ro.product.model; "
    "for i in eth0 wlan0; do echo \"$i $(cat /sys/class/net/$i/operstate 2>/dev/null) "
    "$(cat /sys/class/net/$i/address 2>/dev/null)\"; done"
)


def ler_identidade(alvo):
    """Pergunta à TV o número de série, o modelo e o MAC da placa de rede em uso."""
    try:
        r = subprocess.run(
            [ADB, "-s", alvo, "shell", COMANDO_IDENTIFICAR],
            timeout=6, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SEM_JANELA,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    linhas = [l.strip() for l in r.stdout.splitlines()]
    if len(linhas) < 2:
        return None
    info = {"serial": linhas[0][:64], "modelo": linhas[1][:60], "mac": ""}
    reserva = ""
    for linha in linhas[2:]:
        partes = linha.split()
        if len(partes) == 3 and MAC_RE.match(partes[2]) and partes[2].lower() != MAC_FALSO:
            if partes[1] == "up":
                info["mac"] = partes[2].upper()
            reserva = reserva or partes[2].upper()
    info["mac"] = info["mac"] or reserva
    return info


# O "RG" de cada TV: número de série e modelo. Fica separado do cadastro e só muda quando a pessoa diz qual TV é:
# assim uma sincronização ou busca errada nunca mais troca uma TV pela outra.
ARQ_RG_TVS = PASTA_DADOS / "tvs_rg.json"  # [{"id": aparelho, "serial", "modelo"}]
trava_procura = threading.Lock()


def ler_rg_tvs(lista):
    """{id: {serial, modelo}}. TV que ainda não tem RG ganha o do cadastro, se ninguém mais tiver o mesmo número."""
    rgs = {r["id"]: r for r in ler_json(ARQ_RG_TVS, []) if isinstance(r, dict) and r.get("id")}
    usados, mudou = {r.get("serial") for r in rgs.values()}, False
    for d in lista:
        serial = d.get("serial")
        if d.get("tipo") == "tv" and serial and d["id"] not in rgs and serial not in usados \
                and sum(1 for x in lista if x.get("serial") == serial) == 1:
            rgs[d["id"]] = {"id": d["id"], "serial": serial, "modelo": d.get("modelo", ""), "atualizado": 1}  # 1 = perde pra escolha da pessoa
            usados.add(serial)
            mudou = True
    if mudou:
        salvar_json(ARQ_RG_TVS, list(rgs.values()), carimbar=False)
    return rgs


def guardar_rg_tv(id_disp, achado):
    """A pessoa disse qual TV é: vale mais que tudo."""
    if achado.get("serial"):
        rgs = [r for r in ler_json(ARQ_RG_TVS, []) if isinstance(r, dict) and r.get("id") != id_disp and r.get("serial") != achado["serial"]]
        salvar_json(ARQ_RG_TVS, rgs + [{"id": id_disp, "serial": achado["serial"], "modelo": achado.get("modelo", "")}])


def de_quem_e_a_tv(e, lista, rgs, achados=()):
    """Qual aparelho cadastrado é a TV achada. Devolve (aparelho ou None, como reconheceu)."""
    por_id = {d["id"]: d for d in lista}
    if e.get("serial"):
        dono = next((por_id[i] for i, r in rgs.items() if r.get("serial") == e["serial"] and i in por_id), None) \
            or next((d for d in lista if d.get("serial") == e["serial"] and d["id"] not in rgs), None)
        if dono:
            return dono, "serial"
    if e.get("mac"):
        dono = next((d for d in lista if str(d.get("mac", "")).upper() == e["mac"]), None)
        if dono and not (e.get("serial") and rgs.get(dono["id"], {}).get("serial")):
            return dono, "mac"
    if e.get("modelo") and sum(1 for x in achados if x.get("modelo") == e["modelo"]) <= 1:
        # "Smart TV Pro" só tem uma na casa: é ela, a não ser que aquela já tenha outro número certo
        iguais = [d for d in lista if d.get("tipo") == "tv" and (rgs.get(d["id"], {}).get("modelo") or d.get("modelo")) == e["modelo"]]
        if len(iguais) == 1 and not (e.get("serial") and rgs.get(iguais[0]["id"], {}).get("serial")):
            return iguais[0], "modelo"
    dono = next((d for d in lista if d.get("ip") == e["ip"] and d.get("tipo") not in ("servidor", "notebook")  # um PC nunca vira TV
                 and not (e.get("serial") and (rgs.get(d["id"], {}).get("serial") or d.get("serial")))), None)
    return (dono, "ip") if dono else (None, "")


def arrumar_cadastro_da_tv(dono, e, lista, como):
    """Põe no cadastro o IP de agora e os dados lidos da TV. Devolve "Nome: IP velho → IP novo" se mudou."""
    velho = dono.get("ip")
    if e.get("serial"):
        for d in lista:
            if d is not dono and d.get("serial") == e["serial"]:  # o número é de uma TV só
                d.pop("serial", None)
                d.pop("modelo", None)
        dono["serial"] = e["serial"]
    if e.get("modelo"):
        dono["modelo"] = e["modelo"]
    if e.get("mac") and (como == "serial" or not dono.get("mac")):
        dono["mac"] = e["mac"]
    if velho == e["ip"]:
        return ""
    dono["ip"] = e["ip"]
    fechar_shell(f"{velho}:5555")
    cache_apps.pop(dono["id"], None)
    return f"{dono['nome']}: {velho} → {e['ip']}"


def identificar_aparelho(alvo):
    """Quando conecta numa TV: confere quem ela é e corrige o cadastro se ela mudou de IP."""
    info = ler_identidade(alvo)
    if not info:
        identificados.discard(alvo)  # tenta de novo na próxima conexão
        return
    e = dict(info, ip=alvo.split(":")[0])
    e["mac"] = e["mac"] or tabela_arp().get(e["ip"], "")
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        antes = json.dumps(lista)
        dono, como = de_quem_e_a_tv(e, lista, ler_rg_tvs(lista))
        mudou = arrumar_cadastro_da_tv(dono, e, lista, como) if dono else ""
        if json.dumps(lista) != antes:
            salvar_json(ARQ_DISPOSITIVOS, lista)
    if mudou:
        registrar("servidor", "servidor", f"IP atualizado: {mudou}", True)


def ips_com_adb():
    base = ip_da_rede().rsplit(".", 1)[0]
    ips = [f"{base}.{n}" for n in range(1, 255)]
    with ThreadPoolExecutor(max_workers=64) as pool:
        return [ip for ip, ok in zip(ips, pool.map(lambda i: porta_aberta(i, 5555, 0.6), ips)) if ok]


def procurar_tvs(abertos=None):
    """Varre a rede de casa atrás de aparelhos com ADB aberto (porta 5555).
    Devolve a lista encontrada e atualiza o IP das TVs cadastradas que mudaram de endereço."""
    with trava_procura:
        return _procurar_tvs(ips_com_adb() if abertos is None else abertos)


def _procurar_tvs(abertos):
    macs = tabela_arp() if abertos else {}  # o Android novo esconde o MAC, mas a rede sabe
    encontrados = []
    for ip in abertos:
        alvo = ip + ":5555"
        info = None
        try:
            with trava_do_aparelho(alvo):
                if alvo in conexoes or conectar(alvo)[0]:
                    info = ler_identidade(alvo)
                    if info is None:  # a conexão guardada era do aparelho que tinha este IP antes
                        conexoes.discard(alvo)
                        subprocess.run([ADB, "disconnect", alvo], timeout=5, capture_output=True, creationflags=SEM_JANELA)
                        if conectar(alvo)[0]:
                            info = ler_identidade(alvo)
        except (OSError, subprocess.TimeoutExpired):
            pass
        encontrados.append({
            "ip": ip,
            "serial": (info or {}).get("serial", ""),
            "modelo": (info or {}).get("modelo", ""),
            "mac": (info or {}).get("mac", "") or macs.get(ip, ""),
            "autorizado": info is not None,
        })

    atualizados = []
    ultima_busca.clear()
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        antes, rgs = json.dumps(lista), ler_rg_tvs(lista)
        for e in encontrados:
            dono, e["como"] = de_quem_e_a_tv(e, lista, rgs, encontrados)
            ultima_busca[e["ip"]] = dict(e)
            e["cadastrado"] = dono["id"] if dono else None
            if dono:
                e["nome"] = dono["nome"]
                mudou = arrumar_cadastro_da_tv(dono, e, lista, e["como"])
                if mudou:
                    atualizados.append(mudou)
        if json.dumps(lista) != antes:
            salvar_json(ARQ_DISPOSITIVOS, lista)
        achados = {e["cadastrado"] for e in encontrados if e.get("cadastrado")}
        sem_par = [{"id": d["id"], "nome": d["nome"], "ip": d.get("ip", "")}
                   for d in lista if d.get("tipo") == "tv" and d["id"] not in achados]
    return encontrados, atualizados, sem_par


_ja_vistos = {}  # IP com ADB que não é de ninguém -> quando olhei (pra não ficar perguntando toda hora)


def achar_tvs_perdidas():
    """Se uma TV cadastrada não responde no IP dela, vê se ela ligou em outro. Devolve o que mudou."""
    tvs = [d for d in listar_dispositivos_salvos() if d.get("tipo") == "tv"]
    if not tvs:
        return []
    fora = [d for d in tvs if not porta_aberta(d["ip"], 5555)]
    repetidos = len({d["ip"] for d in tvs}) < len(tvs)
    if not fora and not repetidos:
        return []
    abertos = ips_com_adb()
    certos = {d["ip"] for d in tvs if d not in fora} if not repetidos else set()
    agora = time.time()
    novos = [ip for ip in abertos if ip not in certos and agora - _ja_vistos.get(ip, 0) > 300]
    for ip in list(_ja_vistos):
        if ip not in abertos:
            _ja_vistos.pop(ip)  # saiu da rede: quando voltar, olha na hora
    if not novos:
        return []
    encontrados, atualizados, _sem_par = procurar_tvs(novos)
    for e in encontrados:
        if not e["cadastrado"] or repetidos:
            _ja_vistos[e["ip"]] = agora
    for a in atualizados:
        registrar("rede", "automático", f"TV ligou em outro IP e já arrumei: {a}", True)
    return atualizados


def laco_tvs():
    """De 20 em 20 segundos: TV que ligou com outro IP é achada sozinha, sem ninguém clicar em Procurar."""
    time.sleep(12)
    while True:
        try:
            if not principal_cuida_dos_horarios():
                achar_tvs_perdidas()
        except Exception as erro:  # nunca derruba o servidor
            print("Achar TVs:", erro)
        time.sleep(20)


def vincular_tv(ip, id_disp):
    """Diz que a TV achada no IP é o aparelho id_disp: grava IP, serial, MAC e modelo nele."""
    achado = ultima_busca.get(ip)
    if not achado:
        return None, "Esse IP não apareceu na última busca. Procure de novo."
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        dono = next((d for d in lista if d.get("id") == id_disp), None)
        if dono is None:
            return None, "Aparelho não encontrado"
        ip_antigo = dono.get("ip")
        for d in lista:  # o serial agora é só deste aparelho
            if d is not dono and achado["serial"] and d.get("serial") == achado["serial"]:
                d.pop("serial", None)
        if ip_antigo and ip_antigo != ip:
            fechar_shell(ip_antigo + ":5555")
            cache_apps.pop(dono["id"], None)
        dono["ip"] = ip
        for chave in ("serial", "mac", "modelo"):
            if achado.get(chave):
                dono[chave] = achado[chave]
        guardar_rg_tv(dono["id"], achado)
        salvar_json(ARQ_DISPOSITIVOS, lista)
    return f"{dono['nome']}: {ip_antigo} → {ip}", ""


def trava_do_aparelho(alvo):
    with trava_mapa_adb:
        return travas_adb.setdefault(alvo, threading.Lock())


SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no Windows, não abre janelinha preta


def fechar_shell(alvo):
    processo = shells_adb.pop(alvo, None)
    if processo is not None:
        try:
            processo.kill()
        except OSError:
            pass


def enviar_tecla_rapida(aparelho, codigo):
    """Manda a tecla por uma sessão 'adb shell' que fica aberta.
    Bem mais rápido que abrir o adb a cada clique."""
    alvo = aparelho["ip"] + ":5555"
    try:
        with trava_do_aparelho(alvo):
            for _tentativa in range(2):
                processo = shells_adb.get(alvo)
                if processo is None or processo.poll() is not None:
                    if alvo not in conexoes:
                        ok, mensagem = conectar(alvo)
                        if not ok:
                            return False, mensagem, 502
                    processo = subprocess.Popen(
                        [ADB, "-s", alvo, "shell"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=SEM_JANELA,
                    )
                    time.sleep(0.25)  # se a TV estiver fora, o adb fecha logo
                    if processo.poll() is not None:
                        conexoes.discard(alvo)
                        continue
                    shells_adb[alvo] = processo
                if codigo is None:  # só deixa a sessão aberta, pronta para o primeiro clique
                    return True, "", 200
                try:
                    processo.stdin.write(f"input keyevent {codigo}\n".encode())
                    processo.stdin.flush()
                    return True, "", 200
                except (OSError, ValueError):
                    fechar_shell(alvo)
                    conexoes.discard(alvo)
            return False, "Não consegui falar com o aparelho. Ele está ligado e com a depuração ativa?", 502
    except FileNotFoundError:
        return False, "adb não encontrado, confira o caminho", 500
    except subprocess.TimeoutExpired:
        return False, "O aparelho demorou para responder", 504


def adb_executar(aparelho, argumentos, limite=8):
    """Roda 'adb -s alvo ...' garantindo a conexão. Devolve (ok, saida_ou_erro, status)."""
    alvo = aparelho["ip"] + ":5555"
    try:
        with trava_do_aparelho(alvo):
            if alvo not in conexoes:
                ok, mensagem = conectar(alvo)
                if not ok:
                    reprocurar_em_fundo(aparelho)
                    return False, mensagem, 502

            comando = [ADB, "-s", alvo] + argumentos
            resultado = subprocess.run(
                comando, timeout=limite, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SEM_JANELA
            )

            # Se o aparelho perdeu a conexão, tenta recuperar uma vez
            if resultado.returncode != 0:
                conexoes.discard(alvo)
                ok, mensagem = conectar(alvo)
                if not ok:
                    return False, mensagem, 502
                resultado = subprocess.run(
                    comando, timeout=limite, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=SEM_JANELA
                )

            if resultado.returncode != 0:
                return False, resultado.stderr or "Falha ao executar comando", 502
        return True, resultado.stdout, 200

    except FileNotFoundError:
        return False, "adb não encontrado, confira o caminho", 500
    except subprocess.TimeoutExpired:
        reprocurar_em_fundo(aparelho)
        return False, "O aparelho demorou para responder", 504


def rodar_comando(aparelho, nome_comando):
    tecla = TECLAS.get(nome_comando)
    if tecla is None:
        return False, "comando desconhecido", 400
    return enviar_tecla_rapida(aparelho, tecla)


def rotulo_app(pacote):
    return APPS_CONHECIDOS.get(pacote, pacote)


def listar_apps(aparelho):
    """Apps instalados: os de terceiros + os conhecidos (YouTube/Netflix costumam vir de fábrica)."""
    guardado = cache_apps.get(aparelho["id"])
    if guardado and time.time() - guardado[0] < 3600:  # lista de apps quase não muda: guarda 1 hora
        return True, guardado[1], 200

    ok, saida, status_http = adb_executar(aparelho, ["shell", "pm", "list", "packages", "-3"])
    if not ok:
        return False, saida, status_http
    ok2, todos, _ = adb_executar(aparelho, ["shell", "pm", "list", "packages"], limite=12)

    pacotes = {l.strip()[8:] for l in saida.splitlines() if l.strip().startswith("package:")}
    if ok2:
        instalados = {l.strip()[8:] for l in todos.splitlines() if l.strip().startswith("package:")}
        pacotes |= {p for p in APPS_CONHECIDOS if p in instalados}
    pacotes = {p for p in pacotes if PACOTE_RE.match(p)}
    bloqueados = set()
    if aparelho.get("tipo") == "celular":
        ok3, desativados, _ = adb_executar(aparelho, ["shell", "pm", "list", "packages", "-3", "-d"])
        if ok3:
            bloqueados = {l.strip()[8:] for l in desativados.splitlines() if l.strip().startswith("package:")}
            pacotes |= {p for p in bloqueados if PACOTE_RE.match(p)}
    apps = sorted(
        ({"pacote": p, "nome": rotulo_app(p), "bloqueado": p in bloqueados} for p in pacotes),
        key=lambda a: (a["pacote"] not in APPS_CONHECIDOS, a["nome"].lower()),
    )
    cache_apps[aparelho["id"]] = (time.time(), apps)
    return True, apps, 200


def abrir_app(aparelho, pacote):
    if not isinstance(pacote, str) or not PACOTE_RE.match(pacote) or len(pacote) > 100:
        return False, "nome de app inválido", 400
    for categoria in ("android.intent.category.LAUNCHER", "android.intent.category.LEANBACK_LAUNCHER"):
        ok, saida, status_http = adb_executar(
            aparelho, ["shell", "monkey", "-p", pacote, "-c", categoria, "1"]
        )
        if not ok:
            return False, saida, status_http
        if "No activities found" not in saida and "aborted" not in saida.lower():
            return True, "", 200
    return False, "Esse app não abriu (está instalado nesse aparelho?)", 404


def texto_seguro(texto):
    """Só letras, números e pontuação simples: o ADB repassa o texto a um shell do aparelho."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9 .,@_\-]", "", t).strip()[:100]
    return t.replace(" ", "%s")


def digitar_texto(aparelho, texto):
    seguro = texto_seguro(texto)
    if not seguro:
        return False, "Texto vazio (só letras, números e . , @ _ - são aceitos)", 400
    ok, saida, status_http = adb_executar(aparelho, ["shell", "input", "text", seguro])
    return ok, ("" if ok else saida), status_http


def texto_mensagem(texto):
    """Mensagem para aparecer na TV: tira aspas e símbolos que o shell da TV interpretaria."""
    t = re.sub(r"[\x00-\x1f'\"`$\\]", "", str(texto)).strip()
    return t[:150]


def mostrar_mensagem(aparelho, texto):
    t = texto_mensagem(texto)
    if not t:
        return False, "Mensagem vazia", 400
    if aparelho.get("tipo") == "tv":
        # 1º: app "Notifications for Android TV" (aviso por cima do vídeo, sem atrapalhar)
        ok, erro = mensagem_por_app_tv(aparelho["ip"], t)
        if not ok and "Connection refused" in erro or (not ok and "10061" in erro):  # app instalado mas parado
            okp, saida, _ = adb_executar(aparelho, ["shell", f"pm list packages {PACOTE_AVISOS_TV}"])
            if okp and PACOTE_AVISOS_TV in (saida or ""):
                adb_executar(aparelho, ["shell", f"am start -n {PACOTE_AVISOS_TV}/.Inicio --es token {token_avisos_tv()}"])
                time.sleep(2)
                ok, erro = mensagem_por_app_tv(aparelho["ip"], t)
        if ok:
            return True, "", 200
        # 2º: tela cheia pelo Chromecast da TV, pausando antes e voltando pro app depois
        app_antes = app_em_primeiro_plano(aparelho)
        if app_antes:
            adb_executar(aparelho, ["shell", "input keyevent 127"])  # pausa o vídeo
        ok, erro = mensagem_por_cast(aparelho["ip"], t, voltar_para=app_antes)
        if ok:
            return True, "", 200
        print("Mensagem por Chromecast falhou, tentando notificação:", erro)
    comando = f"cmd notification post -S bigtext -t 'Casa Conectada' casa_conectada '{t}'"
    ok, saida, status_http = adb_executar(aparelho, ["shell", comando])
    return ok, ("" if ok else saida), status_http


def montar_pacote_wol(mac):
    """'Pacote mágico': 6 bytes FF seguidos do MAC repetido 16 vezes."""
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16


def enviar_wol(aparelho):
    mac = aparelho.get("mac", "")
    if not MAC_RE.match(mac):
        return False, "Esse aparelho não tem MAC cadastrado", 400
    pacote = montar_pacote_wol(mac)
    destinos = ["255.255.255.255", aparelho["ip"].rsplit(".", 1)[0] + ".255"]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for destino in destinos:
                s.sendto(pacote, (destino, 9))
    except OSError as erro:
        return False, f"Não consegui enviar o sinal: {erro}", 502
    return True, "", 200


def ligar_aparelho(aparelho):
    """Liga a TV: manda o sinal pela rede (se souber o MAC) e o comando 'acordar' pelo ADB.
    O ADB funciona com a TV em espera se a opção de rede em espera estiver ligada nela."""
    enviou = MAC_RE.match(aparelho.get("mac", "")) and enviar_wol(aparelho)[0]
    fim = time.time() + (15 if enviou else 5)
    while True:
        ok, _erro, _codigo = enviar_tecla_rapida(aparelho, TECLAS["WAKEUP"])
        if ok:
            return True, "", 200
        if time.time() > fim:
            break
        if enviou:
            enviar_wol(aparelho)
        time.sleep(1.5)
    if enviou:
        return True, "", 200  # o sinal foi; algumas TVs demoram para responder
    return False, ("A TV não respondeu. Ative nela a opção de ligar pela rede "
                   "(Wake on LAN / Rede em espera / Início rápido)."), 502


# ---------- Passos (usados por botões, cenas, horários e IA) ----------
def descrever_passo(passo, aparelho):
    nome = aparelho["nome"] if aparelho else "?"
    tipo = passo.get("tipo")
    if tipo == "comando":
        vezes = passo.get("repetir", 1)
        return f"{passo.get('comando')}" + (f" × {vezes}" if vezes > 1 else "") + f" em {nome}"
    if tipo == "app":
        return f"Abrir {rotulo_app(passo.get('pacote', ''))} em {nome}"
    if tipo == "texto":
        return f"Digitar \"{passo.get('texto', '')[:30]}\" em {nome}"
    if tipo == "mensagem":
        return f"Mensagem \"{passo.get('texto', '')[:30]}\" em {nome}"
    if tipo == "acordar":
        return f"Ligar {nome}"
    if tipo == "pc":
        return f"{ACOES_PASSO_PC.get(passo.get('acao'), passo.get('acao'))} {nome}"
    if tipo == "esperar":
        return f"Esperar {passo.get('segundos')} s"
    return "passo desconhecido"


def executar_passo(passo, dispositivos, origem, usuario):
    """Executa um passo e registra no histórico. Devolve (ok, descricao, erro, status)."""
    tipo = passo.get("tipo")
    if tipo == "esperar":
        time.sleep(passo["segundos"])
        return True, descrever_passo(passo, None), "", 200

    aparelho = next((d for d in dispositivos if d["id"] == passo.get("dispositivo_id")), None)
    if aparelho is None:
        return False, "aparelho", "dispositivo não cadastrado", 404
    descricao = descrever_passo(passo, aparelho)

    if tipo == "comando":
        ok, erro, codigo = True, "", 200
        for _ in range(passo.get("repetir", 1)):
            ok, erro, codigo = rodar_comando(aparelho, passo.get("comando"))
            if not ok:
                break
            time.sleep(0.2)
    elif tipo == "app":
        ok, erro, codigo = abrir_app(aparelho, passo.get("pacote"))
    elif tipo == "texto":
        ok, erro, codigo = digitar_texto(aparelho, passo.get("texto", ""))
    elif tipo == "mensagem":
        ok, erro, codigo = mostrar_mensagem(aparelho, passo.get("texto", ""))
    elif tipo == "acordar":
        ok, erro, codigo = ligar_aparelho(aparelho)
    elif tipo == "pc":
        ok, resultado = pedir_acao_pc(aparelho, passo.get("acao"), "", usuario)
        erro, codigo = ("" if ok else ("O computador não respondeu (ele precisa ter o Casa Conectada aberto)."
                                       if resultado == "sem_agente" else str(resultado))), (200 if ok else 502)
    else:
        return False, "passo", "tipo de passo desconhecido", 400

    registrar(origem, usuario, descricao, ok, erro)
    return ok, descricao, erro, codigo


def validar_passos(passos, dispositivos):
    """Confere e limpa uma lista de passos vinda do site. Devolve (lista, erro)."""
    if not isinstance(passos, list) or not 1 <= len(passos) <= 20:
        return None, "Uma cena precisa ter de 1 a 20 passos."
    limpos = []
    espera_total = 0
    for p in passos:
        if not isinstance(p, dict) or p.get("tipo") not in TIPOS_PASSO:
            return None, "Passo inválido."
        tipo = p["tipo"]
        if tipo == "esperar":
            try:
                seg = int(p.get("segundos"))
            except (TypeError, ValueError):
                return None, "Espera inválida."
            if not 1 <= seg <= 30:
                return None, "A espera vai de 1 a 30 segundos."
            espera_total += seg
            limpos.append({"tipo": "esperar", "segundos": seg})
            continue

        aparelho = next((d for d in dispositivos if d["id"] == p.get("dispositivo_id")), None)
        if aparelho is None:
            return None, "Um dos passos usa um aparelho que não existe mais."
        passo = {"tipo": tipo, "dispositivo_id": aparelho["id"]}
        if tipo == "comando":
            if p.get("comando") not in TECLAS:
                return None, "Comando inválido."
            try:
                passo["repetir"] = max(1, min(10, int(p.get("repetir", 1))))
            except (TypeError, ValueError):
                passo["repetir"] = 1
            passo["comando"] = p["comando"]
        elif tipo == "app":
            pacote = p.get("pacote")
            if not isinstance(pacote, str) or not PACOTE_RE.match(pacote) or len(pacote) > 100:
                return None, "Nome de app inválido."
            passo["pacote"] = pacote
        elif tipo == "texto":
            texto = str(p.get("texto", "")).strip()[:100]
            if not texto_seguro(texto):
                return None, "Texto inválido (use letras, números e . , @ _ -)."
            passo["texto"] = texto
        elif tipo == "mensagem":
            texto = texto_mensagem(p.get("texto", ""))
            if not texto:
                return None, "Escreva a mensagem."
            passo["texto"] = texto
        elif tipo == "pc":
            if p.get("acao") not in ACOES_PASSO_PC:
                return None, "Ação de computador inválida."
            passo["acao"] = p["acao"]
        limpos.append(passo)
    if espera_total > 120:
        return None, "Esperas demais: no máximo 120 segundos no total."
    return limpos, ""


@app.route("/api/comando", methods=["POST"])
@exige_login
def comando():
    dados = request.get_json(silent=True) or {}
    nome = dados.get("comando")
    if nome not in TECLAS:
        return jsonify({"erro": "comando desconhecido"}), 400
    passo = {"tipo": "comando", "dispositivo_id": dados.get("id"), "comando": nome, "repetir": 1}
    ok, _desc, erro, codigo = executar_passo(passo, listar_dispositivos_salvos(), "site", request.usuario)
    if not ok:
        return jsonify({"erro": erro}), codigo
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/apps")
@exige_login
def apps_do_aparelho(id_disp):
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    ok, resultado, codigo = listar_apps(aparelho)
    if not ok:
        return jsonify({"erro": resultado}), codigo
    return jsonify({"apps": resultado})


def _acao_simples(passo_extra):
    dados = request.get_json(silent=True) or {}
    passo = dict(passo_extra, dispositivo_id=dados.get("id"))
    for chave in ("pacote", "texto"):
        if chave in passo_extra:
            passo[chave] = dados.get(chave) or ""
    ok, _desc, erro, codigo = executar_passo(passo, listar_dispositivos_salvos(), "site", request.usuario)
    if not ok:
        return jsonify({"erro": erro}), codigo
    return jsonify({"ok": True})


@app.route("/api/app", methods=["POST"])
@exige_login
def rota_abrir_app():
    return _acao_simples({"tipo": "app", "pacote": None})


@app.route("/api/texto", methods=["POST"])
@exige_login
def rota_digitar():
    return _acao_simples({"tipo": "texto", "texto": None})


@app.route("/api/comando/preparar", methods=["POST"])
@exige_login
def preparar_controle():
    """Chamado ao abrir o controle: já conecta na TV em segundo plano."""
    aparelho = achar_dispositivo((request.get_json(silent=True) or {}).get("id"))
    if aparelho is None:
        return jsonify({"erro": "dispositivo não encontrado"}), 404
    threading.Thread(target=enviar_tecla_rapida, args=(aparelho, None), daemon=True).start()
    return jsonify({"ok": True}), 202


@app.route("/api/mensagem", methods=["POST"])
@exige_login
def rota_mensagem():
    return _acao_simples({"tipo": "mensagem", "texto": None})


@app.route("/api/procurar", methods=["POST"])
@exige_admin
def rota_procurar():
    encontrados, atualizados, sem_par = procurar_tvs()
    for a in atualizados:
        registrar("site", request.usuario, f"IP atualizado: {a}", True)
    return jsonify({"encontrados": encontrados, "atualizados": atualizados, "sem_par": sem_par})


@app.route("/api/procurar/identificar", methods=["POST"])
@exige_admin
def rota_identificar_tv():
    """Faz a TV daquele IP se mostrar (barra de volume + aviso), pra saber qual é."""
    ip = str((request.get_json(silent=True) or {}).get("ip", ""))
    if ip not in ultima_busca:
        return jsonify({"erro": "Esse IP não apareceu na última busca. Procure de novo."}), 400
    # sobe e desce o volume 3 vezes (a barra de volume aparece bem na tela) e mostra o aviso
    ok, saida, codigo = adb_executar({"ip": ip}, ["shell", "for i in 1 2 3; do input keyevent 24; sleep 0.4; input keyevent 25; sleep 0.4; done"])
    if not ok:
        return jsonify({"erro": saida or "A TV não respondeu"}), codigo
    mostrar_mensagem({"ip": ip}, f"Sou eu! Esta TV está no IP {ip}")
    return jsonify({"ok": True})


@app.route("/api/procurar/vincular", methods=["POST"])
@exige_admin
def rota_vincular_tv():
    dados = request.get_json(silent=True) or {}
    feito, erro = vincular_tv(str(dados.get("ip", "")), str(dados.get("id", "")))
    if erro:
        return jsonify({"erro": erro}), 400
    registrar("site", request.usuario, f"TV reconhecida: {feito}", True)
    return jsonify({"ok": True, "feito": feito})


@app.route("/api/acordar", methods=["POST"])
@exige_login
def rota_acordar():
    return _acao_simples({"tipo": "acordar"})


# ---------- Cenas ----------
def listar_cenas_salvas():
    with trava_arquivos:
        return ler_json(ARQ_CENAS, [])


def achar_cena(ref):
    """Procura por id ou pelo nome (sem diferenciar maiúsculas)."""
    ref = str(ref or "").strip().lower()
    for c in listar_cenas_salvas():
        if c["id"] == ref or c["nome"].lower() == ref:
            return c
    return None


def rodar_cena(cena, origem, usuario):
    try:
        for passo in cena["passos"]:
            ok, _desc, _erro, _codigo = executar_passo(
                passo, listar_dispositivos_salvos(), origem, usuario
            )
            if not ok:
                registrar(origem, usuario, f"Cena \"{cena['nome']}\" interrompida", False)
                return
        registrar(origem, usuario, f"Cena \"{cena['nome']}\" concluída", True)
    finally:
        cenas_rodando.discard(cena["id"])


def iniciar_cena(cena, origem, usuario):
    """Roda em segundo plano. Devolve False se essa cena já está rodando."""
    if cena["id"] in cenas_rodando:
        return False
    cenas_rodando.add(cena["id"])
    threading.Thread(target=rodar_cena, args=(cena, origem, usuario), daemon=True).start()
    return True


@app.route("/api/cenas", methods=["GET"])
@exige_login
def listar_cenas():
    dispositivos = {d["id"]: d for d in listar_dispositivos_salvos()}
    cenas = []
    for c in listar_cenas_salvas():
        resumo = [descrever_passo(p, dispositivos.get(p.get("dispositivo_id"))) for p in c["passos"]]
        cenas.append(dict(c, resumo=resumo))
    return jsonify({"cenas": cenas})


@app.route("/api/cenas", methods=["POST"])
@exige_admin
def criar_cena():
    dados = request.get_json(silent=True) or {}
    nome = str(dados.get("nome", "")).strip()
    if not nome or len(nome) > 40:
        return jsonify({"erro": "Nome da cena inválido (até 40 letras)."}), 400
    passos, erro = validar_passos(dados.get("passos"), listar_dispositivos_salvos())
    if passos is None:
        return jsonify({"erro": erro}), 400
    with trava_arquivos:
        cenas = ler_json(ARQ_CENAS, [])
        if len(cenas) >= 30:
            return jsonify({"erro": "Limite de 30 cenas."}), 400
        if any(c["nome"].lower() == nome.lower() for c in cenas):
            return jsonify({"erro": "Já existe uma cena com esse nome."}), 409
        nova = {"id": secrets.token_hex(4), "nome": nome, "passos": passos}
        cenas.append(nova)
        salvar_json(ARQ_CENAS, cenas)
    return jsonify(nova), 201


@app.route("/api/cenas/<id_cena>", methods=["DELETE"])
@exige_admin
def apagar_cena(id_cena):
    with trava_arquivos:
        cenas = ler_json(ARQ_CENAS, [])
        nova = [c for c in cenas if c["id"] != id_cena]
        if len(nova) == len(cenas):
            return jsonify({"erro": "cena não encontrada"}), 404
        salvar_json(ARQ_CENAS, nova)
        agendas = [a for a in ler_json(ARQ_AGENDAS, []) if a.get("cena_id") != id_cena]
        salvar_json(ARQ_AGENDAS, agendas)  # horários dessa cena somem junto
    return jsonify({"ok": True})


@app.route("/api/cenas/<id_cena>/executar", methods=["POST"])
@exige_login
def executar_cena_rota(id_cena):
    cena = achar_cena(id_cena)
    if cena is None:
        return jsonify({"erro": "cena não encontrada"}), 404
    if not iniciar_cena(cena, "site", request.usuario):
        return jsonify({"erro": "Essa cena já está rodando."}), 409
    return jsonify({"ok": True, "iniciada": True}), 202


# ---------- Horários ----------
@app.route("/api/agendas", methods=["GET"])
@exige_login
def listar_agendas():
    cenas = {c["id"]: c["nome"] for c in listar_cenas_salvas()}
    with trava_arquivos:
        agendas = ler_json(ARQ_AGENDAS, [])
    return jsonify(
        {"agendas": [dict(a, cena_nome=cenas.get(a["cena_id"], "?")) for a in agendas]}
    )


@app.route("/api/agendas", methods=["POST"])
@exige_admin
def criar_agenda():
    dados = request.get_json(silent=True) or {}
    hora = str(dados.get("hora", ""))
    dias = dados.get("dias")
    if achar_cena(dados.get("cena_id")) is None:
        return jsonify({"erro": "cena não encontrada"}), 404
    if not HORA_RE.match(hora):
        return jsonify({"erro": "Hora inválida (use HH:MM)."}), 400
    if (
        not isinstance(dias, list)
        or not dias
        or not all(isinstance(d, int) and 0 <= d <= 6 for d in dias)
    ):
        return jsonify({"erro": "Escolha pelo menos um dia da semana."}), 400
    cena = achar_cena(dados.get("cena_id"))
    with trava_arquivos:
        agendas = ler_json(ARQ_AGENDAS, [])
        if len(agendas) >= 50:
            return jsonify({"erro": "Limite de 50 horários."}), 400
        nova = {
            "id": secrets.token_hex(4),
            "cena_id": cena["id"],
            "hora": hora,
            "dias": sorted(set(dias)),
            "ativo": True,
            "ultima": "",
        }
        agendas.append(nova)
        salvar_json(ARQ_AGENDAS, agendas)
    return jsonify(nova), 201


@app.route("/api/agendas/<id_agenda>", methods=["DELETE"])
@exige_admin
def apagar_agenda(id_agenda):
    with trava_arquivos:
        agendas = ler_json(ARQ_AGENDAS, [])
        nova = [a for a in agendas if a["id"] != id_agenda]
        if len(nova) == len(agendas):
            return jsonify({"erro": "horário não encontrado"}), 404
        salvar_json(ARQ_AGENDAS, nova)
    return jsonify({"ok": True})


@app.route("/api/agendas/<id_agenda>/ativo", methods=["POST"])
@exige_admin
def ativar_agenda(id_agenda):
    ativo = bool((request.get_json(silent=True) or {}).get("ativo"))
    with trava_arquivos:
        agendas = ler_json(ARQ_AGENDAS, [])
        alvo = next((a for a in agendas if a["id"] == id_agenda), None)
        if alvo is None:
            return jsonify({"erro": "horário não encontrado"}), 404
        alvo["ativo"] = ativo
        salvar_json(ARQ_AGENDAS, agendas)
    return jsonify({"ok": True})


def verificar_agendas(agora=None):
    """Dispara as cenas cujo horário chegou (hora do relógio do PC)."""
    agora = agora or datetime.now()
    if principal_cuida_dos_horarios():
        return
    chave = agora.strftime("%Y-%m-%d %H:%M")
    hora = agora.strftime("%H:%M")
    with trava_arquivos:
        agendas = ler_json(ARQ_AGENDAS, [])
        mudou = False
        for a in agendas:
            if (
                not a.get("ativo", True)
                or a.get("hora") != hora
                or agora.weekday() not in a.get("dias", [])
                or a.get("ultima") == chave
            ):
                continue
            a["ultima"] = chave
            mudou = True
            cena = achar_cena(a.get("cena_id"))
            if cena is None:
                registrar("agenda", "agenda", "Horário de uma cena que não existe mais", False)
                notificar(f"Um horário das {hora} tentou rodar uma cena que não existe mais.", "falha", "admin", "cenas")
            elif not iniciar_cena(cena, "agenda", "agenda"):
                registrar("agenda", "agenda", f"Cena \"{cena['nome']}\" já estava rodando", False)
                notificar(f"O horário das {hora} não rodou \"{cena['nome']}\": ela já estava rodando.", "falha", "admin", "cenas")
        if mudou:
            salvar_json(ARQ_AGENDAS, agendas)


def laco_agendador():
    while True:
        try:
            verificar_agendas()
        except Exception as erro:  # o agendador nunca pode morrer
            print("Erro no agendador:", erro)
        time.sleep(15)


# ---------- Arquivos compartilhados ----------
def caminho_seguro(relativo):
    """Devolve o caminho dentro da pasta compartilhada, ou None se tentar sair dela."""
    relativo = str(relativo or "")
    if "\x00" in relativo:
        return None
    base = PASTA_COMPARTILHADA.resolve()
    try:
        alvo = (base / relativo).resolve()
    except (OSError, ValueError):
        return None
    if alvo != base and base not in alvo.parents:
        return None
    return alvo


def relativo_a_base(caminho):
    texto = str(caminho.relative_to(PASTA_COMPARTILHADA.resolve())).replace("\\", "/")
    return "" if texto == "." else texto


@app.route("/api/arquivos")
@exige_login
def listar_arquivos():
    pasta = caminho_seguro(request.args.get("caminho", ""))
    if pasta is None or not pasta.is_dir():
        return jsonify({"erro": "pasta não encontrada"}), 404
    itens = []
    for p in sorted(pasta.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        try:
            info = p.stat()
        except OSError:
            continue
        item = {
            "nome": p.name,
            "pasta": p.is_dir(),
            "tamanho": 0 if p.is_dir() else info.st_size,
            "modificado": int(info.st_mtime),
        }
        midia = TIPOS_MIDIA.get(p.suffix.lower()) if not p.is_dir() else None
        if midia:  # link pra ver no site (galeria), vale 12 horas
            item["midia"] = midia
            item["ver"] = "/ver/" + serializador_ver.dumps({"c": relativo_a_base(p)})
        itens.append(item)
    return jsonify({"caminho": relativo_a_base(pasta), "itens": itens})


@app.route("/ver/<token>")
def ver_arquivo(token):
    """Mostra foto/vídeo/áudio no site (aceita pular pro meio do vídeo)."""
    try:
        dados = serializador_ver.loads(token, max_age=12 * 3600)
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado, abra a pasta de novo"}), 403
    arquivo = caminho_seguro(dados.get("c", ""))
    if arquivo is None or not arquivo.is_file() or arquivo.suffix.lower() not in TIPOS_MIDIA:
        return jsonify({"erro": "arquivo não encontrado"}), 404
    resposta = send_file(arquivo, as_attachment=False, conditional=True, max_age=3600)
    resposta.headers["Cache-Control"] = "private, max-age=3600"
    return resposta


@app.route("/api/arquivos/link")
@exige_login
def link_download():
    arquivo = caminho_seguro(request.args.get("caminho", ""))
    if arquivo is None or not arquivo.is_file():
        return jsonify({"erro": "arquivo não encontrado"}), 404
    token = serializador_download.dumps({"c": relativo_a_base(arquivo)})
    return jsonify({"url": "/baixar/" + token})


@app.route("/baixar/<token>")
def baixar(token):
    """Link temporário (60 segundos) para baixar sem carregar o arquivo na memória."""
    try:
        dados = serializador_download.loads(token, max_age=60)
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    arquivo = caminho_seguro(dados.get("c", ""))
    if arquivo is None or not arquivo.is_file():
        return jsonify({"erro": "arquivo não encontrado"}), 404
    return send_file(arquivo, as_attachment=True, download_name=arquivo.name)


@app.route("/api/arquivos/enviar", methods=["POST"])
@exige_login
def enviar_arquivo():
    limitar_corpo(LIMITE_UPLOAD)  # só aqui o limite é maior
    pasta = caminho_seguro(request.form.get("caminho", ""))
    if pasta is None or not pasta.is_dir():
        return jsonify({"erro": "pasta não encontrada"}), 404
    arquivo = request.files.get("arquivo")
    nome = secure_filename((arquivo.filename if arquivo else "") or "")
    if not nome:
        return jsonify({"erro": "nome de arquivo inválido"}), 400

    destino = pasta / nome
    contador = 1
    while destino.exists():  # nunca sobrescreve: cria "nome (1).ext"
        destino = pasta / f"{Path(nome).stem} ({contador}){Path(nome).suffix}"
        contador += 1
    arquivo.save(destino)
    return jsonify({"ok": True, "nome": destino.name}), 201


@app.route("/api/arquivos/pasta", methods=["POST"])
@exige_login
def criar_pasta():
    dados = request.get_json(silent=True) or {}
    pai = caminho_seguro(dados.get("caminho", ""))
    nome = secure_filename(str(dados.get("nome", "")))
    if pai is None or not pai.is_dir():
        return jsonify({"erro": "pasta não encontrada"}), 404
    if not nome:
        return jsonify({"erro": "nome de pasta inválido"}), 400
    nova = pai / nome
    if nova.exists():
        return jsonify({"erro": "já existe algo com esse nome"}), 409
    nova.mkdir()
    return jsonify({"ok": True, "nome": nome}), 201


@app.route("/api/arquivos", methods=["DELETE"])
@exige_admin
def apagar_arquivo():
    alvo = caminho_seguro(request.args.get("caminho", ""))
    if alvo is None or alvo == PASTA_COMPARTILHADA.resolve() or not alvo.exists():
        return jsonify({"erro": "não encontrado"}), 404
    try:
        if alvo.is_dir():
            alvo.rmdir()  # só apaga pasta vazia
        else:
            alvo.unlink()
    except OSError:
        return jsonify({"erro": "não consegui apagar (a pasta está vazia?)"}), 409
    return jsonify({"ok": True})


# ---------- Assistente de IA ----------
FERRAMENTAS = [
    {
        "name": "enviar_comando",
        "description": (
            "Aperta uma tecla do controle remoto em um aparelho cadastrado. "
            "POWER liga/desliga (alterna). Use 'repetir' para apertar várias vezes "
            "(ex: aumentar o volume 5 vezes)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dispositivo_id": {"type": "string"},
                "comando": {"type": "string", "enum": list(TECLAS)},
                "repetir": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["dispositivo_id", "comando"],
        },
    },
    {
        "name": "listar_apps",
        "description": "Lista os apps instalados em um aparelho (nome e pacote). Use antes de abrir um app.",
        "input_schema": {
            "type": "object",
            "properties": {"dispositivo_id": {"type": "string"}},
            "required": ["dispositivo_id"],
        },
    },
    {
        "name": "abrir_app",
        "description": "Abre um app em um aparelho, pelo nome do pacote (veja listar_apps).",
        "input_schema": {
            "type": "object",
            "properties": {
                "dispositivo_id": {"type": "string"},
                "pacote": {"type": "string"},
            },
            "required": ["dispositivo_id", "pacote"],
        },
    },
    {
        "name": "digitar_texto",
        "description": "Digita um texto no aparelho (só letras sem acento, números e . , @ _ -).",
        "input_schema": {
            "type": "object",
            "properties": {
                "dispositivo_id": {"type": "string"},
                "texto": {"type": "string"},
            },
            "required": ["dispositivo_id", "texto"],
        },
    },
    {
        "name": "mostrar_mensagem",
        "description": "Mostra uma mensagem/aviso na tela de uma TV (aparece como notificação).",
        "input_schema": {
            "type": "object",
            "properties": {
                "dispositivo_id": {"type": "string"},
                "texto": {"type": "string"},
            },
            "required": ["dispositivo_id", "texto"],
        },
    },
    {
        "name": "executar_cena",
        "description": "Executa uma cena já cadastrada (vários passos de uma vez), pelo nome ou id.",
        "input_schema": {
            "type": "object",
            "properties": {"cena": {"type": "string"}},
            "required": ["cena"],
        },
    },
    {
        "name": "acordar_dispositivo",
        "description": "Liga pela rede (Wake-on-LAN) um aparelho que tenha MAC cadastrado.",
        "input_schema": {
            "type": "object",
            "properties": {"dispositivo_id": {"type": "string"}},
            "required": ["dispositivo_id"],
        },
    },
]
FERRAMENTAS += [
    {
        "name": "ver_casa",
        "description": (
            "Mostra como está a casa agora: o servidor (CPU, memória, temperaturas, disco, bateria, há quanto "
            "tempo está ligado), a internet (última velocidade, quedas hoje, se está fora), quem está em casa e "
            "quais aparelhos estão respondendo na rede. Use para perguntas como 'o servidor está quente?', "
            "'a internet caiu?', 'quem está em casa?'."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "ver_aparelho",
        "description": (
            "Olha por dentro de uma TV ou celular Android (pelo ADB): se a tela está ligada, qual app está aberto, "
            "temperaturas dos sensores, bateria, memória, espaço livre e há quanto tempo está ligado. "
            "Use para 'a TV está esquentando?', 'o que está passando na sala?', 'quanto espaço tem na TV?'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"dispositivo_id": {"type": "string"}},
            "required": ["dispositivo_id"],
        },
    },
]
FERRAMENTAS += [
    {
        "name": "criar_lembrete",
        "description": ("Cria um lembrete pra quem está falando. Na hora, chega no celular dele (Telegram) ou aparece e é "
                        "falado numa TV. Calcule a data/hora a partir de 'agora' (no prompt)."),
        "input_schema": {"type": "object", "properties": {
            "texto": {"type": "string", "description": "o que lembrar, curto"},
            "quando": {"type": "string", "description": "AAAA-MM-DD HH:MM, horário de Brasília"},
            "onde": {"type": "string", "description": "'celular', 'casa' (todas as telas) ou o id de uma TV ou computador"},
            "repetir": {"type": "string", "enum": ["nao", "diario", "uteis", "semanal", "mensal", "anual"]},
            "antes": {"type": "integer", "description": "avisar também antes, em minutos: 0, 10, 60 ou 1440 (1 dia; bom pra prova e conta)"},
            "todos": {"type": "boolean", "description": "true = avisa todo mundo da casa"},
        }, "required": ["texto", "quando", "onde"]},
    },
    {"name": "listar_lembretes", "description": "Lista os lembretes de quem está falando.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "apagar_lembrete", "description": "Apaga um lembrete pelo id (veja listar_lembretes).",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "modo_cinema", "description": "Liga o modo cinema numa TV: abaixa as outras TVs, mostra o aviso e abre o Jellyfin se tiver.",
     "input_schema": {"type": "object", "properties": {"dispositivo_id": {"type": "string"}}, "required": ["dispositivo_id"]}},
    {"name": "passar_arquivo_na_tv",
     "description": "Procura um filme/vídeo/música/foto na pasta de arquivos da casa pelo nome e passa na TV (Chromecast).",
     "input_schema": {"type": "object", "properties": {"dispositivo_id": {"type": "string"},
                                                       "busca": {"type": "string", "description": "parte do nome do arquivo"}},
                      "required": ["dispositivo_id", "busca"]}},
    {"name": "falar_na_tv", "description": "Fala uma frase em voz alta pela caixa de som de uma TV.",
     "input_schema": {"type": "object", "properties": {"dispositivo_id": {"type": "string"}, "texto": {"type": "string"}},
                      "required": ["dispositivo_id", "texto"]}},
]
MAX_COMANDOS_POR_PEDIDO = 30
MAX_ACOES_POR_PEDIDO = 12


class ErroIA(Exception):
    def __init__(self, mensagem, status=502):
        super().__init__(mensagem)
        self.status = status


def chamar_claude(mensagens, sistema):
    """Chamada simples à API da Anthropic (sem instalar nada além do que já existe)."""
    corpo = json.dumps(
        {
            "model": MODELO_IA,
            "max_tokens": 600,
            "system": sistema,
            "tools": FERRAMENTAS,
            "messages": mensagens,
        }
    ).encode("utf-8")
    pedido = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=corpo,
        headers={
            "content-type": "application/json",
            "x-api-key": ler_chave_ia(),
            "anthropic-version": "2023-06-01",
        },
    )
    try:
        with urllib.request.urlopen(pedido, timeout=60) as resposta:
            return json.load(resposta)
    except urllib.error.HTTPError as erro:
        if erro.code == 401:
            raise ErroIA("A chave da IA foi recusada. Confira o arquivo chave_anthropic.txt.")
        if erro.code == 429:
            raise ErroIA("A IA está com limite de uso no momento. Tente de novo daqui a pouco.", 429)
        raise ErroIA(
            f"A IA respondeu com erro {erro.code}. Se for falta de saldo, "
            "confira os créditos em console.anthropic.com."
        )
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ErroIA("Não consegui falar com a IA. O PC está com internet?")


def _esquema_gemini(esquema):
    """O Gemini aceita só parte do JSON Schema: tira o que ele não entende."""
    if isinstance(esquema, dict):
        return {k: _esquema_gemini(v) for k, v in esquema.items() if k not in ("minimum", "maximum")}
    if isinstance(esquema, list):
        return [_esquema_gemini(x) for x in esquema]
    return esquema


def _pedido_gemini(modelo, corpo, limite=25):
    pedido = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
        data=corpo, headers={"content-type": "application/json", "x-goog-api-key": ler_chave_gemini()})
    with urllib.request.urlopen(pedido, timeout=limite) as resposta:
        return json.load(resposta)


def chamar_gemini(conteudos, sistema, modelo_fixo=None):
    """Chamada ao Gemini. A conta grátis às vezes demora (fila do Google): manda o mesmo pedido 2 vezes ao mesmo
    tempo e fica com o que voltar primeiro. Devolve (resposta, modelo usado)."""
    corpo = json.dumps(
        {
            "systemInstruction": {"parts": [{"text": sistema}]},
            "contents": conteudos,
            "tools": [{"functionDeclarations": [
                dict({"name": f["name"], "description": f["description"]},
                     **({"parameters": _esquema_gemini(f["input_schema"])} if f["input_schema"].get("properties") else {}))
                for f in FERRAMENTAS]}],
            "generationConfig": {"maxOutputTokens": 2048, "thinkingConfig": {"thinkingLevel": "minimal"}},
        }
    ).encode("utf-8")
    ultimo_erro = ErroIA("Não consegui falar com o Gemini.")
    modelos = [modelo_fixo] if modelo_fixo else MODELOS_GEMINI
    for modelo in modelos:
        t0 = time.time()
        pool = ThreadPoolExecutor(max_workers=2)
        tarefas = [pool.submit(_pedido_gemini, modelo, corpo), pool.submit(_pedido_gemini, modelo, corpo)]
        erros = []
        try:
            for tarefa in as_completed(tarefas):
                try:
                    d = tarefa.result()
                    tempos_ia.append(f"{modelo} {time.time() - t0:.1f}s")
                    return d, modelo
                except Exception as erro:  # o outro pedido ainda pode dar certo
                    erros.append(erro)
        finally:
            pool.shutdown(wait=False)
        erro = next((e for e in erros if isinstance(e, urllib.error.HTTPError)), erros[0] if erros else None)
        if isinstance(erro, urllib.error.HTTPError):
            if erro.code in (401, 403):
                raise ErroIA("A chave do Gemini foi recusada. Confira o arquivo chave_gemini.txt.")
            if erro.code == 429:
                ultimo_erro = ErroIA("A IA grátis chegou no limite de pedidos de hoje (o Google limita a conta grátis). "
                                     "Ela volta sozinha mais tarde.", 429)
            else:
                ultimo_erro = ErroIA(f"O Gemini respondeu com erro {erro.code}.")
        else:
            ultimo_erro = ErroIA("Não consegui falar com o Gemini. O PC está com internet?")
    raise ultimo_erro


def transcrever_audio(dados, tipo="audio/ogg"):
    """Transforma um áudio em texto com o Gemini (o Claude da API não ouve áudio)."""
    if not ler_chave_gemini():
        raise ErroIA("Pra entender áudio precisa da chave do Gemini (chave_gemini.txt).")
    corpo = json.dumps({
        "contents": [{"role": "user", "parts": [
            {"inline_data": {"mime_type": tipo, "data": base64.b64encode(dados).decode("ascii")}},
            {"text": "Transcreva exatamente o que a pessoa fala neste áudio, em português do Brasil. "
                     "Responda só com a transcrição, sem comentários. Se não tiver fala nenhuma, responda só: -"},
        ]}],
        "generationConfig": {"maxOutputTokens": 1024, "thinkingConfig": {"thinkingLevel": "minimal"}},
    }).encode("utf-8")
    ultimo_erro = ErroIA("Não consegui entender o áudio.")
    for modelo in MODELOS_GEMINI:
        pedido = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
            data=corpo, headers={"content-type": "application/json", "x-goog-api-key": ler_chave_gemini()})
        try:
            with urllib.request.urlopen(pedido, timeout=40) as resposta:
                r = json.load(resposta)
            partes = ((r.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            texto = "".join(p.get("text", "") for p in partes if not p.get("thought")).strip()
            return "" if texto.strip(" .-\"'").lower() in ("", "vazio") else texto
        except urllib.error.HTTPError as erro:
            if erro.code in (401, 403):
                raise ErroIA("A chave do Gemini foi recusada.")
            ultimo_erro = ErroIA(f"O Gemini respondeu com erro {erro.code} ao ouvir o áudio.")
        except (urllib.error.URLError, TimeoutError, OSError):
            ultimo_erro = ErroIA("Não consegui falar com o Gemini.")
    raise ultimo_erro


def conversar_claude(mensagens, sistema, executar):
    for _ in range(8):
        resposta = chamar_claude(mensagens, sistema)
        blocos = limpar_blocos(resposta.get("content", []))
        usos = [b for b in blocos if b["type"] == "tool_use"]
        if resposta.get("stop_reason") != "tool_use" or not usos:
            return "".join(b["text"] for b in blocos if b["type"] == "text").strip() or "Pronto."
        mensagens.append({"role": "assistant", "content": blocos})
        resultados = []
        for uso in usos:
            texto, ok = executar(uso)
            resultados.append({"type": "tool_result", "tool_use_id": uso["id"], "content": texto, "is_error": not ok})
        mensagens.append({"role": "user", "content": resultados})
    return "Parei por segurança depois de várias tentativas."


def conversar_gemini(mensagens, sistema, executar):
    modelo_da_conversa = None
    conteudos = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                 for m in mensagens]
    for _ in range(8):
        resposta, modelo_da_conversa = chamar_gemini(conteudos, sistema, modelo_da_conversa)  # mesma conversa, mesmo modelo
        candidatos = resposta.get("candidates") or []
        if not candidatos:
            raise ErroIA("O Gemini não respondeu esse pedido. Tente escrever de outro jeito.")
        partes = (candidatos[0].get("content") or {}).get("parts") or []
        chamadas = [p["functionCall"] for p in partes if isinstance(p.get("functionCall"), dict)]
        if not chamadas:
            return "".join(p.get("text", "") for p in partes if not p.get("thought")).strip() or "Pronto."
        conteudos.append({"role": "model", "parts": partes})  # volta igual (com a assinatura do raciocínio)
        respostas = []
        for c in chamadas:
            texto, ok = executar({"name": c.get("name"), "input": c.get("args") or {}})
            retorno = {"name": c.get("name"), "response": {"resultado" if ok else "erro": texto}}
            if c.get("id"):
                retorno["id"] = c["id"]
            respostas.append({"functionResponse": retorno})
        conteudos.append({"role": "user", "parts": respostas})
    return "Parei por segurança depois de várias tentativas."


def conversar_ia(mensagens, usuario):
    """Manda a conversa pra IA (Claude se tiver a chave, senão Gemini). Devolve (resposta, ações)."""
    dispositivos = listar_dispositivos_salvos()
    sistema = montar_sistema(dispositivos, listar_cenas_salvas())
    acoes = []
    contadores = {"comandos": 0, "acoes": 0}

    def executar(uso):
        t0 = time.time()
        r = executar_ferramenta(uso, dispositivos, acoes, contadores, usuario)
        tempos_ia.append(f"{uso.get('name')} {time.time() - t0:.1f}s")
        return r

    inicio = time.time()
    if ler_chave_ia():
        texto = conversar_claude(mensagens, sistema, executar)
    else:
        texto = conversar_gemini(mensagens, sistema, executar)
    demorou = time.time() - inicio
    if demorou > 6:  # anota as respostas lentas (ajuda a descobrir o que está demorando)
        try:
            with open(PASTA_DADOS / "ia_lenta.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "segundos": round(demorou, 1), "pedido": str(mensagens[-1].get("content"))[:120],
                                    "acoes": [a.get("descricao") for a in acoes], "tempos": tempos_ia[-10:]}, ensure_ascii=False) + "\n")
        except (OSError, TypeError):
            pass
    tempos_ia.clear()
    return limpar_resposta_ia(texto), acoes


tempos_ia = []  # quanto cada parte da última conversa levou (modelo, ferramentas)


def limpar_resposta_ia(texto):
    """Alguns modelos pequenos escrevem o 'pensamento' junto da resposta: tira e deixa só o que é pra pessoa."""
    t = str(texto or "").strip()
    if not re.match(r"^(O usu[aá]rio|Usu[aá]rio|The user|Preciso|Vou verificar|Analisando)", t, re.I):
        return t
    frases = [f.strip() for f in re.split(r"(?<=[.!?])\s*(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ])", t) if f.strip()]
    pensamento = re.compile(r"usu[aá]rio|instru[cç][aã]o|ferramenta|\bVou\b|Preciso|cadastrad|\bid\b|`", re.I)
    boas = [f for f in frases if not pensamento.search(f)]
    return " ".join(boas[-2:]) if boas else frases[-1]


def montar_sistema(dispositivos, cenas):
    if dispositivos:
        def apps_de(d):  # se já sabemos os apps, a IA abre direto (sem gastar uma volta chamando listar_apps)
            guardado = cache_apps.get(d["id"])
            if not guardado:
                return ""
            return " apps: " + "; ".join(f'{a["nome"]}={a["pacote"]}' for a in guardado[1][:30])
        lista = "\n".join(
            f'- id="{d["id"]}" nome="{d["nome"]}" tipo={d["tipo"]}'
            + (" (pode ser ligado pela rede)" if d.get("mac") else "") + apps_de(d)
            for d in dispositivos
        )
    else:
        lista = "(nenhum aparelho cadastrado ainda)"
    nomes_cenas = ", ".join(f'"{c["nome"]}"' for c in cenas) or "(nenhuma)"
    return (
        "Você é a assistente da 'Casa Conectada', a casa do João Vitor, em "
        f"{ler_json(ARQ_CLIMA, {}).get('nome') or 'Sousa, PB'}. Responda em português do Brasil, de forma curta, "
        "simpática e natural, como uma amiga que entende de tudo.\n"
        "Você é uma assistente COMPLETA: conversa sobre qualquer assunto, explica, ajuda com estudos, contas, "
        "receitas, dicas, curiosidades, usando o seu conhecimento. Para coisas atuais use as ferramentas: clima "
        "(tempo de qualquer cidade), noticias, cotacao (dólar, euro, bitcoin) e pesquisar_web (resultados de jogo, "
        "preços, horários, fatos recentes). Nunca diga que 'não tem acesso': use a ferramenta certa.\n"
        "Na casa você controla as TVs e celulares pelo controle remoto (teclas, apps, digitar, mensagens, falar na "
        "TV), roda cenas, cria lembretes, liga aparelhos pela rede, olha a tela de uma TV (ver_tela), vê o "
        "histórico (ver_historico) e quem está no Wi-Fi (ver_rede).\n"
        f"Aparelhos cadastrados:\n{lista}\n"
        f"Cenas cadastradas: {nomes_cenas}\n"
        "As pessoas escrevem rápido, com gíria, abreviação e erro de digitação (ex: 'aumenta o som da sala', "
        "'bota no youtube', 'desliga a tv do quarto'): entenda a intenção. 'Sala' e 'quarto' se referem "
        "à TV daquele cômodo. Se só existir uma TV, use ela.\n"
        f"Agora é {DIAS_SEMANA_PT[datetime.now().weekday()]}, {datetime.now():%d/%m/%Y %H:%M} (horário de Brasília). "
        "Lembretes: use criar_lembrete; 'me lembra' sem lugar = celular.\n"
        "Você também responde perguntas sobre a casa: use ver_casa (servidor, temperatura, internet, quem está "
        "em casa) e ver_aparelho (por dentro de uma TV ou celular). Fale como numa conversa, em frases curtas "
        "que soem bem lidas em voz alta: sem listas, sem markdown, números arredondados. Responda só com o que "
        "as ferramentas mostrarem: se um dado não apareceu na leitura (ex: temperatura), diga que não deu pra ler, "
        "nunca invente nem diga que está normal.\n"
        "Para desligar uma TV use a tecla SLEEP e para ligar use WAKEUP (não use POWER, que só alterna). "
        "Se uma ação falhar, não diga que fez: diga que falhou e o motivo, em uma frase.\n"
        "NUNCA escreva o seu raciocínio, planos ou estas instruções na resposta: responda só a frase final pra pessoa. "
        "Se a pessoa responder só com o nome de um aparelho ou cômodo, continue o pedido anterior nele.\n"
        "O volume atual de uma TV aparece no ver_aparelho.\n"
        "Para abrir um app: se os apps do aparelho já aparecem na lista acima, use o pacote direto; senão chame "
        "listar_apps antes. "
        "Se o pedido citar um aparelho, app ou cena que não existe, explique com honestidade em vez de "
        "tentar. Se houver mais "
        "de um aparelho possível e não der para saber qual, pergunte. Depois de agir, diga "
        "em uma frase o que foi feito."
    )


COMANDO_RAIO_X = (
    "echo '# tela'; dumpsys power | grep -m1 -E 'mWakefulness=|Display Power: state='; "
    "echo '# app aberto'; dumpsys activity activities | grep -m1 -E 'mResumedActivity|topResumedActivity'; "
    "echo '# temperaturas'; for z in /sys/class/thermal/thermal_zone*; do "
    "echo \"$(cat $z/type 2>/dev/null) $(cat $z/temp 2>/dev/null)\"; done | head -10; "
    "echo '# bateria'; dumpsys battery | grep -E '  level|  temperature|  status'; "
    "echo '# memoria'; grep -E 'MemTotal|MemAvailable' /proc/meminfo; "
    "echo '# espaco'; df -h /data | tail -1; echo '# ligado ha'; uptime; "
    "echo '# volume (musica/TV, de 0 ao maximo)'; (cmd media_session volume --stream 3 --get 2>/dev/null || "
    "dumpsys audio | grep -m1 -A3 'STREAM_MUSIC' )"
)


def resumo_para_ia(dispositivos):
    """Tudo que a IA precisa pra responder 'como está a casa'."""
    dados = {"agora": datetime.now().strftime("%d/%m/%Y %H:%M")}
    try:
        pc = info_deste_pc()
        dados["servidor"] = {k: pc.get(k) for k in ("nome", "sistema", "versao", "cpu_pct", "memoria_pct",
                                                     "memoria_total_gb", "temperaturas", "disco_livre_gb",
                                                     "disco_total_gb", "bateria", "carregando", "ligado_ha_min")}
        if pc.get("temperaturas") is None:
            dados["servidor"]["temperaturas"] = "o Windows não informou a temperatura (pode precisar abrir como administrador)"
    except Exception as erro:  # nunca derruba a conversa
        dados["servidor"] = f"não consegui ler: {erro}"
    try:
        testes = [i for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict)]
        ultimo = max(testes, key=lambda i: i.get("t", 0)) if testes else None
        hoje = datetime.now().date()
        quedas = [q for q in ler_json(ARQ_QUEDAS, []) if isinstance(q, dict)
                  and datetime.fromtimestamp(q.get("de", 0)).date() == hoje]
        dados["internet"] = {
            "fora_agora": bool(estado_conexao["offline_desde"]),
            "quedas_hoje": len(quedas),
            "ultimo_teste": ({"baixa_mbps": ultimo.get("baixa"), "sobe_mbps": ultimo.get("sobe"),
                              "ping_ms": ultimo.get("ping"),
                              "quando": datetime.fromtimestamp(ultimo.get("t", 0)).strftime("%d/%m %H:%M")}
                             if ultimo else None),
        }
    except Exception as erro:
        dados["internet"] = f"não consegui ler: {erro}"
    try:
        uso = ler_uso_tv()
        hoje = uso["dias"].get(datetime.now().strftime("%Y-%m-%d"), {})
        nomes = {d["id"]: d["nome"] for d in dispositivos}
        dados["tvs_hoje"] = {nomes.get(i, i): {"minutos_ligada_hoje": m,
                                                "app_agora": nome_app_bonito((estado_uso_tv["agora"].get(i) or {}).get("app", "")),
                                                "limite_min": uso["limites"].get(i)} for i, m in hoje.items()}
    except Exception:
        pass
    try:
        if ler_json(ARQ_PRESENCA, []):
            dados["pessoas"] = {nome: ("em casa" if p.get("em_casa") else "fora")
                                for nome, p in pessoas_em_casa().items()}
    except Exception:
        pass
    try:
        achar_tvs_perdidas()  # antes de dizer que a TV está desligada, vê se ela não mudou de IP
        dispositivos = listar_dispositivos_salvos()
        with ThreadPoolExecutor(max_workers=8) as pool:
            respondendo = list(pool.map(aparelho_respondendo, dispositivos))
        dados["aparelhos"] = [{"nome": d["nome"], "tipo": d.get("tipo"), "respondendo": r}
                              for d, r in zip(dispositivos, respondendo)]
    except Exception:
        pass
    return dados


def executar_ferramenta(uso, dispositivos, acoes, contadores, usuario):
    """Roda uma chamada de ferramenta pedida pela IA. Devolve (texto, ok)."""
    nome_ferramenta = uso.get("name")
    entrada = uso.get("input") or {}
    if contadores["acoes"] >= MAX_ACOES_POR_PEDIDO:
        return "Limite de ações por pedido atingido.", False
    contadores["acoes"] += 1

    def registrar_acao(ok, descricao, erro=""):
        acoes.append({"ok": ok, "descricao": descricao if ok else f"{descricao} falhou: {erro}"})

    if nome_ferramenta == "executar_cena":
        cena = achar_cena(entrada.get("cena"))
        if cena is None:
            return "Cena não encontrada.", False
        if not iniciar_cena(cena, "ia", usuario):
            return "Essa cena já está rodando.", False
        acoes.append({"ok": True, "descricao": f"Cena \"{cena['nome']}\" iniciada"})
        return f"Cena \"{cena['nome']}\" iniciada em segundo plano.", True

    extra = executar_ferramenta_extra(nome_ferramenta, entrada, dispositivos, acoes)
    if extra is not None:
        return extra
    if nome_ferramenta == "ver_casa":
        return json.dumps(resumo_para_ia(dispositivos), ensure_ascii=False), True
    if nome_ferramenta == "criar_lembrete":
        ok, r = criar_lembrete(entrada.get("texto", ""), entrada.get("quando", ""), entrada.get("onde", "celular"),
                               entrada.get("repetir", ""), usuario, entrada.get("antes"), entrada.get("todos"))
        if ok:
            acoes.append({"ok": True, "descricao": "Lembrete criado: " + descrever_lembrete(r)})
        return (("Criado: " + descrever_lembrete(r)) if ok else r), ok
    if nome_ferramenta == "listar_lembretes":
        itens = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict) and l.get("usuario") == usuario]
        return ("\n".join(descrever_lembrete(l) for l in sorted(itens, key=lambda l: l["quando"])) or "Nenhum lembrete."), True
    if nome_ferramenta == "apagar_lembrete":
        with trava_arquivos:
            lista = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict)]
            nova = [l for l in lista if not (l.get("id") == entrada.get("id") and l.get("usuario") == usuario)]
            salvar_json(ARQ_LEMBRETES, nova)
        return ("Apagado." if len(nova) < len(lista) else "Não achei esse lembrete."), len(nova) < len(lista)

    aparelho = next((d for d in dispositivos if d["id"] == entrada.get("dispositivo_id")), None)
    if aparelho is None:
        return "Aparelho não encontrado na lista.", False

    if nome_ferramenta == "modo_cinema":
        ok, msg = modo_cinema(aparelho["id"], usuario)
        acoes.append({"ok": ok, "descricao": f"Modo cinema em {aparelho['nome']}"})
        return msg, ok
    if nome_ferramenta == "passar_arquivo_na_tv":
        achados = [a for a in buscar_arquivos(entrada.get("busca", "")) if a["tipo"] in ("video", "audio", "foto")]
        if not achados:
            return "Não achei nenhum arquivo com esse nome na pasta da casa.", False
        ok, erro = tocar_arquivo_na_tv(aparelho, achados[0]["caminho"])
        acoes.append({"ok": ok, "descricao": f"Passando {achados[0]['nome']} na {aparelho['nome']}" + ("" if ok else f": {erro}")})
        return (f"Passando {achados[0]['nome']}." if ok else erro), ok
    if nome_ferramenta == "falar_na_tv":
        ok = falar_na_tv(aparelho, texto_para_falar(entrada.get("texto", "")))
        if not ok:
            ok, erro, _ = mostrar_mensagem(aparelho, str(entrada.get("texto", ""))[:150])
            return ("A TV ainda não tem a voz (reinstale o app de avisos); mostrei escrito." if ok else erro), ok
        return "Falei na TV.", True
    if nome_ferramenta == "ver_aparelho":
        ok, saida, _ = adb_executar(aparelho, ["shell", COMANDO_RAIO_X], limite=20)
        if not ok:
            return f"O aparelho não respondeu: {saida}", False
        return ("Leitura do aparelho (temperaturas de /sys vêm em milésimos de grau: 45000 = 45 °C; "
                "a da bateria em décimos: 310 = 31 °C):\n" + saida[-2500:]), True

    if nome_ferramenta == "listar_apps":
        ok, resultado, _ = listar_apps(aparelho)
        if not ok:
            return f"Não consegui listar os apps: {resultado}", False
        linhas = "; ".join(f"{a['nome']} = {a['pacote']}" for a in resultado[:60])
        return linhas or "Nenhum app encontrado.", True

    if nome_ferramenta == "enviar_comando":
        if entrada.get("comando") not in TECLAS:
            return "Comando não permitido.", False
        try:
            vezes = max(1, min(10, int(entrada.get("repetir", 1))))
        except (TypeError, ValueError):
            vezes = 1
        if contadores["comandos"] + vezes > MAX_COMANDOS_POR_PEDIDO:
            return "Limite de comandos por pedido atingido.", False
        contadores["comandos"] += vezes
        passo = {"tipo": "comando", "dispositivo_id": aparelho["id"],
                 "comando": entrada["comando"], "repetir": vezes}
    elif nome_ferramenta == "abrir_app":
        passo = {"tipo": "app", "dispositivo_id": aparelho["id"], "pacote": entrada.get("pacote")}
    elif nome_ferramenta == "digitar_texto":
        passo = {"tipo": "texto", "dispositivo_id": aparelho["id"],
                 "texto": str(entrada.get("texto", ""))[:100]}
    elif nome_ferramenta == "mostrar_mensagem":
        passo = {"tipo": "mensagem", "dispositivo_id": aparelho["id"],
                 "texto": str(entrada.get("texto", ""))[:150]}
    elif nome_ferramenta == "acordar_dispositivo":
        passo = {"tipo": "acordar", "dispositivo_id": aparelho["id"]}
    else:
        return "Ferramenta desconhecida.", False

    ok, descricao, erro, _codigo = executar_passo(passo, dispositivos, "ia", usuario)
    registrar_acao(ok, descricao, erro)
    return (f"{descricao}: feito." if ok else f"{descricao}: falhou ({erro})."), ok


def limpar_blocos(blocos):
    """Devolve só os campos que a API precisa receber de volta."""
    saida = []
    for b in blocos:
        if b.get("type") == "text":
            saida.append({"type": "text", "text": b.get("text", "")})
        elif b.get("type") == "tool_use":
            saida.append(
                {
                    "type": "tool_use",
                    "id": b.get("id"),
                    "name": b.get("name"),
                    "input": b.get("input") or {},
                }
            )
    return saida


def chat_liberado(usuario):
    agora = time.time()
    recentes = [t for t in uso_chat.get(usuario, []) if agora - t < 60]
    if len(recentes) >= 15:
        uso_chat[usuario] = recentes
        return False
    recentes.append(agora)
    uso_chat[usuario] = recentes
    return True


@app.route("/api/ia/status")
@exige_login
def ia_status():
    return jsonify({"configurada": ia_configurada(), "provedor": "claude" if ler_chave_ia() else ("gemini" if ler_chave_gemini() else "")})


@app.route("/api/chat", methods=["POST"])
@exige_login
def chat():
    if not ia_configurada():
        return jsonify(
            {"erro": "A IA ainda não está configurada: falta a chave no chave_gemini.txt (ou chave_anthropic.txt)."}
        ), 503
    if not chat_liberado(request.usuario):
        return jsonify({"erro": "Calma! Muitas mensagens em 1 minuto."}), 429

    dados = request.get_json(silent=True) or {}
    recebidas = dados.get("mensagens")
    if not isinstance(recebidas, list) or not recebidas:
        return jsonify({"erro": "mensagem vazia"}), 400

    mensagens = []
    for m in recebidas[-20:]:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            return jsonify({"erro": "mensagem inválida"}), 400
        texto = str(m.get("content", "")).strip()[:2000]
        if texto:
            mensagens.append({"role": m["role"], "content": texto})
    while mensagens and mensagens[0]["role"] != "user":
        mensagens.pop(0)
    if not mensagens or mensagens[-1]["role"] != "user":
        return jsonify({"erro": "mensagem inválida"}), 400

    try:
        texto, acoes = conversar_ia(mensagens, request.usuario)
    except ErroIA as erro:
        return jsonify({"erro": str(erro)}), erro.status
    return jsonify({"resposta": texto, "acoes": acoes})


# ---------- Atualizações automáticas ----------
# O PC principal publica um pacote (servidor + site) sempre que o código muda.
# Os outros servidores da casa (ex: notebook antigo) conferem de tempos em tempos,
# baixam, conferem a assinatura (feita com a segredo.key, que os dois têm igual)
# e instalam sozinhos.
import base64  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import io  # noqa: E402
import zipfile  # noqa: E402

PASTA_APP = PASTA.parent  # onde ficam "servidor" e "site-online"
ARQ_VERSAO = PASTA_APP / "versao.txt"
ARQ_SHA_INSTALADO = PASTA_APP / "versao_sha.txt"  # qual pacote do principal está instalado
PASTA_PACOTES = PASTA_DADOS / "atualizacoes"
ARQ_PACOTE = PASTA_PACOTES / "pacote.zip"
ARQ_INFO_PACOTE = PASTA_PACOTES / "info.json"
ARQ_CONFIG_ATUALIZA = PASTA_DADOS / "atualizacao.json"
INTERVALO_ATUALIZA = 10 * 60  # confere a cada 10 minutos
CODIGO_REINICIAR = 3  # o .bat religa o servidor quando ele sai com este código
estado_atualiza = {"ultima_checagem": "", "disponivel": None, "mensagem": "", "instalando": False}
trava_atualiza = threading.Lock()


def versao_local():
    try:
        return int(ARQ_VERSAO.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return 0


def nome_versao(numero):
    return f"1.{numero}"


def config_atualiza():
    """Dois papéis separados:
    - publica: este computador é a FONTE das atualizações (onde o código é mexido);
    - hub: este é o SERVIDOR PRINCIPAL da casa (horários e centro da sincronização).
    O "modo" antigo (principal/receber) vira os dois juntos."""
    cfg = {"modo": "principal", "origem": "", "hub_url": "", "auto": True}
    cfg.update(ler_json(ARQ_CONFIG_ATUALIZA, {}))
    if "publica" not in cfg:
        cfg["publica"] = cfg["modo"] == "principal"
    if "hub" not in cfg:
        cfg["hub"] = cfg["modo"] == "principal"
    cfg["modo"] = "principal" if cfg["publica"] else "receber"  # compatível com versões antigas
    return cfg


def arquivos_do_codigo():
    """Arquivos que vão no pacote: o servidor e o site (sem backups nem dados)."""
    def bom(caminho):
        n = caminho.name.lower()
        return caminho.is_file() and ".antes-" not in n and ".antigo" not in n
    lista = [(f"servidor/{p.name}", p) for p in sorted(PASTA.glob("*.py")) if bom(p)]
    lista += [(f"site-online/{p.name}", p) for p in sorted(PASTA_SITE.iterdir()) if bom(p)]
    return lista


def impressao_do_codigo():
    h = hashlib.sha256()
    for nome, caminho in arquivos_do_codigo():
        h.update(nome.encode() + b"\0" + caminho.read_bytes() + b"\0")
    return h.hexdigest()


def assinar(numero, sha):
    return hmac.new(_segredo.encode(), f"casa-atualizacao:{numero}:{sha}".encode(), hashlib.sha256).hexdigest()


def publicar_versao(notas="Atualização automática"):
    """Monta o pacote com o código atual e aumenta o número da versão."""
    PASTA_PACOTES.mkdir(parents=True, exist_ok=True)
    info = ler_json(ARQ_INFO_PACOTE, {})
    numero = max(info.get("numero", 0), versao_local()) + 1
    ARQ_VERSAO.write_text(str(numero), encoding="utf-8")
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, caminho in arquivos_do_codigo():
            z.write(caminho, nome)
        z.writestr("versao.txt", str(numero))
    dados = memoria.getvalue()
    sha = hashlib.sha256(dados).hexdigest()
    temp = ARQ_PACOTE.with_suffix(".tmp")
    temp.write_bytes(dados)
    os.replace(temp, ARQ_PACOTE)
    info = {
        "numero": numero, "versao": nome_versao(numero), "sha256": sha,
        "assinatura": assinar(numero, sha), "impressao": impressao_do_codigo(),
        "quando": datetime.now().strftime("%d/%m/%Y %H:%M"), "notas": str(notas)[:300],
        "tamanho": len(dados),
    }
    salvar_json(ARQ_INFO_PACOTE, info)
    notificar(f"Versão {info['versao']} publicada. Os outros servidores da casa vão se atualizar sozinhos.",
              "atualizacao", "admin", "atualizacoes")
    return info


def publicar_se_mudou():
    """No PC principal: se o código mudou desde a última versão, publica uma nova."""
    if not config_atualiza()["publica"]:
        return None
    info = ler_json(ARQ_INFO_PACOTE, {})
    if info.get("impressao") == impressao_do_codigo() and ARQ_PACOTE.exists():
        return None
    return publicar_versao()


@app.route("/api/atualizacao/info")
def atualizacao_info():
    """Só o PC principal responde. Não precisa de login: o pacote é conferido pela assinatura."""
    info = ler_json(ARQ_INFO_PACOTE, {})
    cfg = config_atualiza()
    if not cfg["publica"] or not info or not ARQ_PACOTE.exists():
        return jsonify({"principal": False, "hub": cfg["hub"]})
    campos = ("numero", "versao", "sha256", "assinatura", "quando", "notas", "tamanho")
    return jsonify(dict({c: info.get(c) for c in campos}, principal=True, hub=cfg["hub"]))


@app.route("/api/atualizacao/pacote")
def atualizacao_pacote():
    if not config_atualiza()["publica"] or not ARQ_PACOTE.exists():
        return jsonify({"erro": "sem pacote"}), 404
    return send_file(ARQ_PACOTE, mimetype="application/zip", as_attachment=True,
                     download_name="casa-conectada.zip")


SCRIPT_CONSERTAR = r'''
import urllib.request as u, zipfile, io, os, json, hashlib, hmac, sys
O = "@ORIGEM@"
casa = os.environ["USERPROFILE"]
serv = os.path.join(casa, "CasaConectadaApp", "app", "servidor")
if not os.path.isdir(serv):
    sys.exit("Nao achei a Casa Conectada neste computador (" + serv + ")")
print("Baixando os arquivos do PC principal...")
info = json.loads(u.urlopen(O + "/api/atualizacao/info", timeout=20).read().decode("utf-8"))
dados = u.urlopen(O + "/api/atualizacao/pacote", timeout=300).read()
sha = hashlib.sha256(dados).hexdigest()
if sha != info.get("sha256"):
    sys.exit("O arquivo veio corrompido. Tente de novo.")
try:
    seg = open(os.path.join(casa, "CasaConectada", "segredo.key"), encoding="utf-8").read().strip()
    msg = ("casa-atualizacao:%s:%s" % (int(info["numero"]), sha)).encode()
    ok = hmac.compare_digest(hmac.new(seg.encode(), msg, hashlib.sha256).hexdigest(), str(info.get("assinatura", "")))
except (OSError, KeyError, ValueError):
    ok = False
if not ok:
    sys.exit("A assinatura nao confere: a segredo.key deste computador e diferente da do PC principal.")
z = zipfile.ZipFile(io.BytesIO(dados))
n = 0
for nome in z.namelist():
    p = nome.split("/")
    if len(p) == 2 and p[0] == "servidor" and p[1].endswith(".py"):
        alvo = os.path.join(serv, p[1])
        novo = z.read(nome)
        velho = None
        if os.path.exists(alvo):
            with open(alvo, "rb") as f:
                velho = f.read()
        if velho == novo:
            continue
        if velho is not None:  # guarda o antigo do lado
            with open(alvo[:-3] + ".antes-conserto.py", "wb") as f:
                f.write(velho)
        with open(alvo + ".novo", "wb") as f:
            f.write(novo)
        os.replace(alvo + ".novo", alvo)
        print("Arquivo trocado:", p[1])
        n += 1
print("Pronto!" if n else "Os arquivos ja estavam certos.")
'''


@app.route("/consertar")
def consertar_notebook():
    """Só na rede de casa: um .bat que troca os arquivos do servidor de outro computador pelos daqui (Windows 7)."""
    if not config_atualiza()["publica"] or not ARQ_PACOTE.exists():
        return "Este computador não é a fonte das atualizações.", 404
    origem = "http://" + request.host
    codigo = base64.b64encode(SCRIPT_CONSERTAR.replace("@ORIGEM@", origem).encode("utf-8")).decode()
    bat = "\r\n".join([
        "@echo off",
        "title Consertando a Casa Conectada",
        'set "PY=%USERPROFILE%\\CasaConectadaApp\\python\\python.exe"',
        'if not exist "%PY%" (',
        "  echo Nao achei a Casa Conectada neste computador.",
        "  pause",
        "  exit /b 1",
        ")",
        f'"%PY%" -c "import base64;exec(base64.b64decode(\'{codigo}\').decode(\'utf-8\'))"',
        "if errorlevel 1 (",
        "  echo.",
        "  echo Nao deu certo. Tire um print desta janela e mande pro Claude.",
        "  pause",
        "  exit /b 1",
        ")",
        "echo Abrindo o servidor...",
        'start "" "%USERPROFILE%\\CasaConectadaApp\\CASA CONECTADA.bat"',
        "timeout /t 5 >nul",
        "",
    ])
    resposta = app.response_class(bat, mimetype="application/octet-stream")
    resposta.headers["Content-Disposition"] = "attachment; filename=consertar-casa-conectada.bat"
    return resposta


def buscar_json(url, limite=4):
    with urllib.request.urlopen(url, timeout=limite) as r:
        return json.loads(r.read(64 * 1024).decode("utf-8"))


def achar_principal():
    """Procura na rede a FONTE das atualizações."""
    return achar_servidor("principal")


def achar_hub():
    """Procura na rede o SERVIDOR PRINCIPAL da casa (versões antigas: o principal era os dois)."""
    return achar_servidor("hub")


def achar_servidor(papel):
    """Procura na rede de casa quem responde em /api/atualizacao/info com esse papel."""
    eu = ip_da_rede()
    base = eu.rsplit(".", 1)[0]
    ips = [f"{base}.{n}" for n in range(1, 255) if f"{base}.{n}" != eu]
    with ThreadPoolExecutor(max_workers=64) as pool:
        abertos = [ip for ip, ok in zip(ips, pool.map(lambda i: porta_aberta(i, PORTA, 0.5), ips)) if ok]
    for ip in abertos:
        url = f"http://{ip}:{PORTA}"
        try:
            info = buscar_json(url + "/api/atualizacao/info")
            if (info.get("hub", info.get("principal")) if papel == "hub" else info.get("principal")):
                return url
        except (OSError, ValueError):
            continue
    return ""


def checar_atualizacao():
    """Pergunta ao PC principal qual a versão dele. Devolve (info, origem) ou (None, motivo)."""
    cfg = config_atualiza()
    origem = cfg["origem"]
    info = None
    if origem:
        try:
            info = buscar_json(origem + "/api/atualizacao/info")
        except (OSError, ValueError):
            info = None
    if not info or not info.get("principal"):
        origem = achar_principal()  # o IP do principal pode ter mudado
        if not origem:
            return None, "Não achei o PC principal na rede (ele está ligado com o servidor aberto?)"
        info = buscar_json(origem + "/api/atualizacao/info")
        cfg["origem"] = origem
        salvar_json(ARQ_CONFIG_ATUALIZA, cfg)
    return info, origem


def instalar_pacote(dados, info):
    """Confere o pacote e troca os arquivos. Guarda um backup da versão atual antes."""
    sha = hashlib.sha256(dados).hexdigest()
    if sha != info.get("sha256"):
        raise ValueError("O arquivo baixado veio corrompido")
    if not hmac.compare_digest(assinar(int(info["numero"]), sha), str(info.get("assinatura", ""))):
        raise ValueError("Assinatura não confere: a segredo.key deste aparelho é diferente da do PC principal")
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        nomes = z.namelist()
        for nome in nomes:
            partes = nome.split("/")
            if (nome != "versao.txt" and (len(partes) != 2 or partes[0] not in ("servidor", "site-online")
                                          or partes[1] in ("", ".", ".."))):
                raise ValueError(f"Arquivo estranho no pacote: {nome}")
        if "servidor/servidor.py" not in nomes:
            raise ValueError("Pacote sem o servidor")
        compile(z.read("servidor/servidor.py"), "servidor.py", "exec")  # não instala código quebrado
        backup = PASTA_APP / "backups" / f"versao-{nome_versao(versao_local())}"
        backup.mkdir(parents=True, exist_ok=True)
        for _nome, caminho in arquivos_do_codigo():
            destino = backup / caminho.parent.name
            destino.mkdir(exist_ok=True)
            shutil.copy2(caminho, destino / caminho.name)
        for nome in nomes:
            alvo = PASTA_APP / nome
            temp = alvo.with_name(alvo.name + ".novo")
            temp.write_bytes(z.read(nome))
            os.replace(temp, alvo)


def consertar_arquivos_faltando():
    """Se faltar algum arquivo .py do servidor (pacote incompleto, antivírus...), busca de novo no PC principal.
    Confere o pacote pela assinatura e só escreve os arquivos que não existem. Devolve a lista do que voltou."""
    if config_atualiza()["publica"]:
        return []
    try:
        info, origem = checar_atualizacao()
        if info is None:
            print("Não consegui consertar sozinho:", origem)
            return []
        with urllib.request.urlopen(origem + "/api/atualizacao/pacote", timeout=120) as r:
            dados = r.read()
        sha = hashlib.sha256(dados).hexdigest()
        if sha != info.get("sha256") or not hmac.compare_digest(
                assinar(int(info["numero"]), sha), str(info.get("assinatura", ""))):
            print("Não consegui consertar sozinho: o pacote do PC principal não confere.")
            return []
        voltaram = []
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            for nome in z.namelist():
                partes = nome.split("/")
                if len(partes) == 2 and partes[0] == "servidor" and partes[1].endswith(".py") and "/" not in partes[1]:
                    alvo = PASTA / partes[1]
                    if not alvo.exists():
                        alvo.write_bytes(z.read(nome))
                        voltaram.append(partes[1])
        return voltaram
    except Exception as e:  # noqa: BLE001 - é só uma tentativa de conserto
        print("Não consegui consertar sozinho:", e)
        return []


def reiniciar_servidor():
    def sair():
        time.sleep(1.5)
        print("\nReiniciando o servidor...")
        os._exit(CODIGO_REINICIAR)
    threading.Thread(target=sair, daemon=True).start()


def atualizar_agora(usuario="automático"):
    """Confere e, se tiver versão nova no principal, instala e reinicia. Devolve mensagem."""
    if not trava_atualiza.acquire(blocking=False):
        return False, "Já estou atualizando"
    try:
        estado_atualiza["ultima_checagem"] = datetime.now().strftime("%d/%m %H:%M")
        if config_atualiza()["publica"]:
            estado_atualiza["mensagem"] = ("Este computador é a fonte das atualizações: as versões novas saem dele. "
                                           "Desmarque \"fonte das atualizações\" pra ele receber de outro.")
            return False, estado_atualiza["mensagem"]
        info, origem = checar_atualizacao()
        if info is None:
            estado_atualiza["mensagem"] = origem
            return False, origem
        estado_atualiza["disponivel"] = info.get("versao")
        try:
            sha_instalado = ARQ_SHA_INSTALADO.read_text(encoding="utf-8").strip()
        except OSError:
            sha_instalado = ""
        if int(info.get("numero", 0)) <= versao_local() and sha_instalado == info.get("sha256"):
            estado_atualiza["mensagem"] = "Já está na versão mais nova"
            return True, estado_atualiza["mensagem"]
        estado_atualiza["instalando"] = True
        with urllib.request.urlopen(origem + "/api/atualizacao/pacote", timeout=60) as r:
            dados = r.read(50 * 1024 * 1024)
        instalar_pacote(dados, info)
        ARQ_SHA_INSTALADO.write_text(str(info.get("sha256", "")), encoding="utf-8")
        registrar("servidor", usuario, f"Atualizado para a versão {info['versao']}", True)
        notificar(f"O servidor {ip_da_rede()} foi atualizado para a versão {info['versao']}.", "atualizacao",
                  "admin", "atualizacoes")
        estado_atualiza["mensagem"] = f"Versão {info['versao']} instalada. Reiniciando..."
        reiniciar_servidor()
        return True, estado_atualiza["mensagem"]
    except Exception as erro:  # nunca derruba o servidor
        estado_atualiza["mensagem"] = f"Não consegui atualizar: {erro}"
        estado_atualiza["instalando"] = False
        registrar("servidor", usuario, "Atualização", False, str(erro))
        return False, estado_atualiza["mensagem"]
    finally:
        trava_atualiza.release()


def laco_atualizacoes():
    time.sleep(20)
    while True:
        cfg = config_atualiza()
        if not cfg["publica"] and cfg["auto"]:
            ok, msg = atualizar_agora()
            if not ok:
                print("Atualização:", msg)
        elif not cfg["publica"]:
            try:
                info, _origem = checar_atualizacao()
                if info and int(info.get("numero", 0)) > versao_local() and info.get("versao") != estado_atualiza.get("avisada"):
                    estado_atualiza["avisada"] = info.get("versao")
                    notificar(f"Versão {info['versao']} disponível no PC principal. Vá em Atualizações para instalar.",
                              "atualizacao", "admin", "atualizacoes")
            except Exception:  # noqa: BLE001
                pass
        time.sleep(INTERVALO_ATUALIZA)


@app.route("/api/atualizacao/estado")
@exige_admin
def atualizacao_estado():
    cfg = config_atualiza()
    pacote = ler_json(ARQ_INFO_PACOTE, {}) if cfg["publica"] else {}
    return jsonify({
        "versao": nome_versao(versao_local()), "modo": cfg["modo"], "origem": cfg["origem"],
        "publica": cfg["publica"], "hub": cfg["hub"], "hub_url": cfg["hub_url"],
        "auto": cfg["auto"], "publicada": pacote.get("versao"), "quando": pacote.get("quando"),
        "notas": pacote.get("notas"), "estado": estado_atualiza, "sync": estado_sync,
    })


@app.route("/api/atualizacao/config", methods=["POST"])
@exige_admin
def atualizacao_config():
    dados = request.get_json(silent=True) or {}
    cfg = config_atualiza()
    if dados.get("modo") in ("principal", "receber"):  # site antigo
        dados.setdefault("publica", dados["modo"] == "principal")
        dados.setdefault("hub", dados["modo"] == "principal")
    if "publica" in dados:
        quer = bool(dados["publica"])
        if quer and not cfg["publica"]:
            outro = achar_principal()
            if outro:
                return jsonify({"erro": f"Já existe uma fonte das atualizações na rede ({outro.replace('http://', '')}). "
                                        "Só pode haver uma."}), 409
        cfg["publica"] = quer
    if "hub" in dados:
        quer = bool(dados["hub"])
        if quer and not cfg["hub"]:
            outro = achar_hub()
            if outro:
                return jsonify({"erro": f"Já existe um servidor principal da casa na rede ({outro.replace('http://', '')}). "
                                        "Desmarque lá primeiro: só pode haver um."}), 409
        if cfg["hub"] != quer:
            cfg["hub_url"] = ""
        cfg["hub"] = quer
    if "auto" in dados:
        cfg["auto"] = bool(dados["auto"])
    if "origem" in dados:
        origem = str(dados["origem"]).strip().rstrip("/")
        if origem and not origem.startswith("http://"):
            origem = "http://" + origem
        if origem and ":" not in origem[7:]:
            origem += f":{PORTA}"
        cfg["origem"] = origem[:60]
    cfg["modo"] = "principal" if cfg["publica"] else "receber"
    salvar_json(ARQ_CONFIG_ATUALIZA, cfg)
    if cfg["publica"]:
        publicar_se_mudou()
    return jsonify({"ok": True})


@app.route("/api/atualizacao/publicar", methods=["POST"])
@exige_admin
def atualizacao_publicar():
    if not config_atualiza()["publica"]:
        return jsonify({"erro": "Só a fonte das atualizações publica versões"}), 400
    notas = (request.get_json(silent=True) or {}).get("notas") or "Publicada pelo site"
    info = publicar_versao(notas)
    registrar("site", request.usuario, f"Versão {info['versao']} publicada", True)
    return jsonify({"ok": True, "versao": info["versao"]})


@app.route("/api/atualizacao/agora", methods=["POST"])
@exige_admin
def atualizacao_agora():
    ok, msg = atualizar_agora(request.usuario)
    return jsonify({"ok": ok, "mensagem": msg})


# ---------- Sincronizar usuários entre os servidores da casa ----------
# O servidor que "recebe" (ex: Qbex) conversa com o PC principal a cada 20 segundos
# (e na hora, quando algo muda nele). Os dois juntam as listas: vale a alteração
# mais recente de cada usuário. Tudo vai cifrado e assinado com a segredo.key.
INTERVALO_SYNC = 20
estado_sync = {"ultima": "", "mensagem": "", "contatos": {}}
contatos_sync = {}  # (no principal) ip -> {"t": última vez, "perdido": bool}
falhas_sync = {"seguidas": 0, "perdido": False, "ja_falou": False}
aviso_sync = threading.Event()
ultimo_do_principal = {}  # usuários como o principal mandou na última vez
ultimas_listas_principal = {}  # aparelhos/cenas/horários como o principal mandou na última vez
_ultima_busca_principal = [0.0]

_K_CIFRA = hmac.new(_segredo.encode(), b"casa-sync-cifra", hashlib.sha256).digest()
_K_MAC = hmac.new(_segredo.encode(), b"casa-sync-mac", hashlib.sha256).digest()


def _fluxo(nonce, tamanho):
    blocos = (tamanho + 31) // 32
    return b"".join(hmac.new(_K_CIFRA, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                    for i in range(blocos))[:tamanho]


def _xor(a, b):
    if not a:
        return b""
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


def cifrar(dados):
    nonce = secrets.token_bytes(16)
    corpo = f"{int(time.time()):010d}".encode() + nonce + _xor(dados, _fluxo(nonce, len(dados)))
    return hmac.new(_K_MAC, corpo, hashlib.sha256).digest() + corpo


def decifrar(pacote):
    if len(pacote) < 58:
        raise ValueError("pacote curto")
    marca, corpo = pacote[:32], pacote[32:]
    if not hmac.compare_digest(marca, hmac.new(_K_MAC, corpo, hashlib.sha256).digest()):
        raise ValueError("assinatura não confere (a segredo.key é diferente?)")
    if abs(time.time() - int(corpo[:10])) > 1800:
        raise ValueError("o relógio dos dois aparelhos está muito diferente")
    nonce, cifrado = corpo[10:26], corpo[26:]
    return _xor(cifrado, _fluxo(nonce, len(cifrado)))


CAMPOS_SYNC = ("hash", "papel", "email", "telefone", "nome", "foto", "foto_v", "pendente", "atualizado", "ntfy", "silencio", "dois_fatores")


def limpar_registro(nome, info):
    """Só aceita campos conhecidos (dados que vêm de outro aparelho)."""
    if not isinstance(info, dict) or not isinstance(info.get("hash"), str):
        return None
    r = {k: info[k] for k in CAMPOS_SYNC if k in info and info[k] not in (None, "")}
    if r.get("papel") not in PAPEIS:
        r["papel"] = "usuario"
    foto = str(r.get("foto", ""))
    if foto and (Path(foto).name != foto or not foto.startswith(nome + ".") or Path(foto).suffix not in TIPOS_IMAGEM):
        r.pop("foto", None)
        r.pop("foto_v", None)
    try:
        r["atualizado"] = float(r.get("atualizado", 0))
    except (TypeError, ValueError):
        r["atualizado"] = 0.0
    return r


def usuarios_brutos():
    brutos = ler_json(ARQ_USUARIOS, {})
    return {n: ({"hash": v, "papel": "admin"} if isinstance(v, str) else v) for n, v in brutos.items()}


def estado_local():
    with trava_arquivos:
        return {"usuarios": usuarios_brutos(), "apagados": ler_json(ARQ_APAGADOS, {}),
                "email": ler_json(ARQ_EMAIL, {}),
                "listas": {a.stem: ler_json(a, []) for a in LISTAS_SYNC},
                "apagados_listas": ler_json(ARQ_APAGADOS_LISTAS, {})}


def mesclar_estado(remoto, preferir_remoto):
    """Junta o que veio do outro servidor com o daqui. Devolve quem precisa baixar a foto."""
    precisa_foto = []
    with trava_arquivos:
        loc_u, loc_a = usuarios_brutos(), ler_json(ARQ_APAGADOS, {})
        rem_u = remoto.get("usuarios") or {}
        rem_a = remoto.get("apagados") or {}
        novo_u, novo_a, mudou = {}, dict(loc_a), False
        for nome in set(loc_u) | set(rem_u) | set(loc_a) | set(rem_a):
            if not NOME_USUARIO_RE.match(str(nome)):
                if nome in loc_u:  # nome fora do padrão: não sincroniza, mas também nunca apaga daqui
                    novo_u[nome] = loc_u[nome]
                continue
            apagado = max(float(loc_a.get(nome, 0) or 0), float(rem_a.get(nome, 0) or 0))
            l = limpar_registro(nome, loc_u[nome]) if nome in loc_u else None
            r = limpar_registro(nome, rem_u[nome]) if nome in rem_u else None
            lt = l["atualizado"] if l else -1
            rt = r["atualizado"] if r else -1
            de_fora = r is not None and (l is None or rt > lt or (rt == lt and preferir_remoto and r != l))
            vencedor = r if de_fora else l
            if vencedor and (apagado == 0 or vencedor["atualizado"] > apagado):
                novo_u[nome] = vencedor
                novo_a.pop(nome, None)
                if de_fora and vencedor != l:
                    mudou = True
                    if l and l.get("foto") and l.get("foto") != vencedor.get("foto"):
                        apagar_foto(l)
                    if vencedor.get("foto") and (not l or l.get("foto_v") != vencedor.get("foto_v")
                                                 or not (PASTA_FOTOS / vencedor["foto"]).is_file()):
                        precisa_foto.append(nome)
                elif l is not None and loc_u.get(nome) != l:
                    mudou = True
            else:
                if l is not None:
                    apagar_foto(l)
                    mudou = True
                if apagado:
                    novo_a[nome] = apagado
        if novo_a != loc_a:
            salvar_json(ARQ_APAGADOS, novo_a)
        if mudou:
            salvar_json(ARQ_USUARIOS, novo_u)
        # Configuração do Gmail: vale a mais recente
        loc_e, rem_e = ler_json(ARQ_EMAIL, {}), remoto.get("email") or {}
        if isinstance(rem_e, dict) and rem_e.get("gmail") and rem_e != loc_e:
            lt, rt = float(loc_e.get("atualizado", 0) or 0), float(rem_e.get("atualizado", 0) or 0)
            if rt > lt or (rt == lt and preferir_remoto):
                salvar_json(ARQ_EMAIL, {"gmail": str(rem_e["gmail"])[:200], "senha_app": str(rem_e.get("senha_app", ""))[:40],
                                        "atualizado": rt})
    return precisa_foto


ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def principal_cuida_dos_horarios():
    """No servidor que recebe: se falou com o principal há pouco, deixa os horários com ele."""
    cfg = config_atualiza()
    return not cfg["hub"] and time.time() - estado_sync.get("ok_em", 0) < 90


def limpar_item(colecao, item):
    if not isinstance(item, dict) or not ID_RE.match(str(item.get("id", ""))):
        return None
    r = dict(item)
    if colecao == "dispositivos":
        capa = str(r.get("capa", ""))
        if capa and (Path(capa).name != capa or not capa.startswith(r["id"] + ".") or Path(capa).suffix not in TIPOS_IMAGEM):
            r.pop("capa", None)
            r.pop("capa_v", None)
    try:
        r["atualizado"] = float(r.get("atualizado", 0))
    except (TypeError, ValueError):
        r["atualizado"] = 0.0
    return r


def mesclar_listas(remoto, preferir_remoto):
    """Aparelhos, cenas e horários: vale a alteração mais recente de cada item. Devolve capas a baixar."""
    precisa_capa = []
    rem_listas = remoto.get("listas") or {}
    rem_apag = remoto.get("apagados_listas") or {}
    with trava_arquivos:
        todos_apag = ler_json(ARQ_APAGADOS_LISTAS, {})
        novo_apag = {k: dict(v) for k, v in todos_apag.items()}
        for arquivo in LISTAS_SYNC:
            col = arquivo.stem
            if col not in rem_listas:
                continue  # o outro servidor ainda é da versão antiga
            local = [d for d in ler_json(arquivo, []) if isinstance(d, dict)]
            loc = {d.get("id"): d for d in local}
            rem = {}
            for d in rem_listas.get(col) or []:
                item = limpar_item(col, d)
                if item:
                    rem[item["id"]] = item
            la, ra = todos_apag.get(col, {}), rem_apag.get(col) or {}
            ordem = [d.get("id") for d in local] + [i for i in rem if i not in loc]
            ordem += [i for i in set(la) | set(ra) if i not in ordem]
            resultado, mudou = [], False
            for i in ordem:
                apagado = max(float(la.get(i, 0) or 0), float(ra.get(i, 0) or 0))
                l = limpar_item(col, loc[i]) if i in loc else None
                r = rem.get(i)
                if i in loc and l is None:  # item local estranho: mantém como está
                    resultado.append(loc[i])
                    continue
                lt = l["atualizado"] if l else -1
                rt = r["atualizado"] if r else -1
                de_fora = r is not None and (l is None or rt > lt or (rt == lt and preferir_remoto and r != l))
                venc = r if de_fora else l
                if venc and (apagado == 0 or venc["atualizado"] > apagado):
                    resultado.append(venc)
                    novo_apag.get(col, {}).pop(i, None)
                    if de_fora and venc != l:
                        mudou = True
                        if col == "dispositivos":
                            if l and l.get("capa") and l.get("capa") != venc.get("capa"):
                                apagar_arquivo_capa(l)
                            if venc.get("capa") and (not l or l.get("capa_v") != venc.get("capa_v")
                                                     or not (PASTA_CAPAS / venc["capa"]).is_file()):
                                precisa_capa.append(i)
                            if l and l.get("ip") != venc.get("ip"):
                                fechar_shell(str(l.get("ip", "")) + ":5555")
                            cache_apps.pop(i, None)
                else:
                    if l is not None:
                        mudou = True
                        if col == "dispositivos":
                            apagar_arquivo_capa(l)
                    if apagado:
                        novo_apag.setdefault(col, {})[i] = apagado
            if mudou:
                salvar_json(arquivo, resultado, carimbar=False)
        if novo_apag != todos_apag:
            salvar_json(ARQ_APAGADOS_LISTAS, novo_apag, carimbar=False)
    return precisa_capa


def gravar_capa_recebida(id_disp, dados):
    item = next((d for d in ler_json(ARQ_DISPOSITIVOS, []) if isinstance(d, dict) and d.get("id") == id_disp), None)
    capa = (item or {}).get("capa")
    if not capa or not dados or len(dados) > LIMITE_CAPA or tipo_da_imagem(dados[:12]) != Path(capa).suffix:
        return
    PASTA_CAPAS.mkdir(parents=True, exist_ok=True)
    (PASTA_CAPAS / Path(capa).name).write_bytes(dados)


def ler_capa_local(id_disp):
    item = next((d for d in ler_json(ARQ_DISPOSITIVOS, []) if isinstance(d, dict) and d.get("id") == id_disp), None)
    if not item or not item.get("capa"):
        return None
    try:
        caminho = PASTA_CAPAS / Path(item["capa"]).name
        return caminho.read_bytes() if caminho.stat().st_size <= LIMITE_CAPA else None
    except OSError:
        return None


def gravar_foto_recebida(nome, dados):
    info = usuarios_brutos().get(nome) or {}
    foto = info.get("foto")
    if not foto or not dados or len(dados) > LIMITE_FOTO:
        return
    if tipo_da_imagem(dados[:12]) != Path(foto).suffix:
        return
    PASTA_FOTOS.mkdir(parents=True, exist_ok=True)
    (PASTA_FOTOS / Path(foto).name).write_bytes(dados)


def ler_foto_local(nome):
    info = usuarios_brutos().get(nome) or {}
    if not info.get("foto"):
        return None
    caminho = PASTA_FOTOS / Path(info["foto"]).name
    try:
        return caminho.read_bytes() if caminho.stat().st_size <= LIMITE_FOTO else None
    except OSError:
        return None


@app.route("/api/sync/usuarios", methods=["POST"])
def rota_sync_usuarios():
    limitar_corpo(64 * 1024 * 1024)
    try:
        remoto = json.loads(decifrar(request.get_data()).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as erro:
        return jsonify({"erro": f"sincronização recusada: {erro}"}), 403
    mesclar_estado(remoto, preferir_remoto=False)
    mesclar_listas(remoto, preferir_remoto=False)
    for id_disp, b64 in (remoto.get("capas") or {}).items():
        try:
            gravar_capa_recebida(str(id_disp), base64.b64decode(b64))
        except (ValueError, OSError):
            pass
    for nome, b64 in (remoto.get("fotos") or {}).items():
        try:
            gravar_foto_recebida(str(nome), base64.b64decode(b64))
        except (ValueError, OSError):
            pass
    estado_sync["contatos"][request.remote_addr] = datetime.now().strftime("%d/%m %H:%M:%S")
    contato = contatos_sync.setdefault(request.remote_addr, {"t": 0, "perdido": False})
    if contato["perdido"]:
        notificar(f"O servidor {request.remote_addr} voltou a sincronizar.", "servidor", "admin", "atualizacoes")
    contato.update(t=time.time(), perdido=False)
    resposta = json.dumps(estado_local()).encode("utf-8")
    return app.response_class(cifrar(resposta), mimetype="application/octet-stream")


@app.route("/api/sync/foto", methods=["POST"])
def rota_sync_foto():
    try:
        pedido = json.loads(decifrar(request.get_data()).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return jsonify({"erro": "recusado"}), 403
    if pedido.get("capa"):
        dados = ler_capa_local(str(pedido["capa"]))
    else:
        dados = ler_foto_local(str(pedido.get("usuario", "")))
    if dados is None:
        return jsonify({"erro": "sem foto"}), 404
    return app.response_class(cifrar(dados), mimetype="application/octet-stream")


def _postar_cifrado(url, dados, limite=20):
    pedido = urllib.request.Request(url, data=cifrar(dados), method="POST",
                                    headers={"Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(pedido, timeout=limite) as r:
        return decifrar(r.read(80 * 1024 * 1024))


def sincronizar_usuarios():
    """Só no servidor que recebe: manda o que tem e junta o que o principal tem."""
    cfg = config_atualiza()
    if cfg["hub"]:
        return
    origem = cfg["hub_url"]
    if not origem or falhas_sync["seguidas"] >= 3:  # sem endereço, ou o principal mudou de IP
        if time.time() - _ultima_busca_principal[0] < (60 if origem else 300):
            if not origem:
                return
        else:
            _ultima_busca_principal[0] = time.time()
            achado = achar_hub()
            if achado:
                origem = achado
                cfg["hub_url"] = achado
                salvar_json(ARQ_CONFIG_ATUALIZA, cfg)
            elif not origem:
                estado_sync["mensagem"] = "Não achei o servidor principal da casa para sincronizar."
                return
    estado = estado_local()
    fotos = {}
    if ultimo_do_principal:
        for nome, info in estado["usuarios"].items():
            if info.get("foto") and (ultimo_do_principal.get(nome) or {}).get("foto_v") != info.get("foto_v"):
                dados = ler_foto_local(nome)
                if dados:
                    fotos[nome] = base64.b64encode(dados).decode()
    estado["fotos"] = fotos
    capas = {}
    if ultimas_listas_principal:
        conhecidas = {d.get("id"): d for d in ultimas_listas_principal.get("dispositivos", []) if isinstance(d, dict)}
        for d in estado["listas"]["dispositivos"]:
            if d.get("capa") and (conhecidas.get(d.get("id")) or {}).get("capa_v") != d.get("capa_v"):
                dados = ler_capa_local(d["id"])
                if dados:
                    capas[d["id"]] = base64.b64encode(dados).decode()
    estado["capas"] = capas
    try:
        remoto = json.loads(_postar_cifrado(origem + "/api/sync/usuarios", json.dumps(estado).encode()).decode())
        ultimo_do_principal.clear()
        ultimo_do_principal.update(remoto.get("usuarios") or {})
        ultimas_listas_principal.clear()
        ultimas_listas_principal.update(remoto.get("listas") or {})
        for nome in mesclar_estado(remoto, preferir_remoto=True):
            try:
                gravar_foto_recebida(nome, _postar_cifrado(origem + "/api/sync/foto", json.dumps({"usuario": nome}).encode()))
            except (OSError, ValueError):
                pass
        for id_disp in mesclar_listas(remoto, preferir_remoto=True):
            try:
                gravar_capa_recebida(id_disp, _postar_cifrado(origem + "/api/sync/foto", json.dumps({"capa": id_disp}).encode()))
            except (OSError, ValueError):
                pass
        estado_sync["ok_em"] = time.time()
        if falhas_sync["perdido"]:
            notificar("Voltei a falar com o servidor principal da casa. Os horários voltaram para ele.", "servidor", "admin", "atualizacoes")
        falhas_sync.update(seguidas=0, perdido=False, ja_falou=True)
        estado_sync["ultima"] = datetime.now().strftime("%d/%m %H:%M:%S")
        estado_sync["mensagem"] = ""
    except urllib.error.HTTPError as erro:
        estado_sync["mensagem"] = (f"O PC principal recusou a sincronização ({erro.code}): ele ainda está na versão "
                                   "antiga ou a segredo.key dos dois é diferente.")
    except (OSError, ValueError) as erro:
        estado_sync["mensagem"] = f"Não consegui sincronizar os usuários: {erro}"
        perdeu_contato()


def perdeu_contato():
    """No servidor que recebe: avisa depois de 3 falhas seguidas (uns 40 segundos)."""
    falhas_sync["seguidas"] += 1
    if falhas_sync["seguidas"] == 3 and falhas_sync["ja_falou"] and not falhas_sync["perdido"]:
        falhas_sync["perdido"] = True
        notificar(f"O servidor {ip_da_rede()} perdeu contato com o servidor principal da casa (desligado ou sem rede). "
                  "Ele assume os horários até o principal voltar.", "servidor", "admin", "atualizacoes")


def vigiar_contatos():
    """No principal: avisa quando um servidor da casa para de sincronizar por mais de 2 minutos."""
    for ip, c in contatos_sync.items():
        if not c["perdido"] and c["t"] and time.time() - c["t"] > 120:
            c["perdido"] = True
            notificar(f"O servidor {ip} parou de sincronizar (desligado ou sem rede).", "servidor", "admin", "atualizacoes")


def laco_sync():
    time.sleep(5)
    while True:
        try:
            sincronizar_usuarios()
            vigiar_contatos()
        except Exception as erro:  # nunca derruba o servidor
            estado_sync["mensagem"] = f"Erro na sincronização: {erro}"
        aviso_sync.wait(INTERVALO_SYNC)
        aviso_sync.clear()


# ---------- Controles por tipo: celular e computador ----------
import ctypes  # noqa: E402
import platform  # noqa: E402


@app.route("/api/dispositivos/<id_disp>/celular")
@exige_login
def info_celular(id_disp):
    """Bateria, modelo e versão do Android do celular (pelo ADB)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    comando = ("dumpsys battery | grep -E 'level|status|AC powered|USB powered'; echo ===; "
               "getprop ro.product.manufacturer; getprop ro.product.model; getprop ro.build.version.release")
    ok, saida, codigo = adb_executar(aparelho, ["shell", comando])
    if not ok:
        return jsonify({"erro": saida or "O celular não respondeu"}), codigo
    bateria, _, props = saida.partition("===")
    info = {"bateria": None, "carregando": False}
    for linha in bateria.splitlines():
        chave, _, valor = linha.strip().partition(":")
        valor = valor.strip()
        if chave == "level" and valor.isdigit():
            info["bateria"] = int(valor)
        elif chave == "status":
            info["carregando"] = valor == "2" or info["carregando"]
        elif chave in ("AC powered", "USB powered") and valor == "true":
            info["carregando"] = True
    linhas = [l.strip() for l in props.strip().splitlines()]
    while len(linhas) < 3:
        linhas.append("")
    info.update(fabricante=linhas[0][:30], modelo=linhas[1][:40], android=linhas[2][:10])
    return jsonify(info)


@app.route("/api/dispositivos/<id_disp>/parear-adb", methods=["POST"])
@exige_admin
def parear_celular(id_disp):
    """Liga o controle de um celular Android 11+ pela 'Depuração por Wi-Fi' (a pessoa faz o pareamento no celular dela)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    d = request.get_json(silent=True) or {}
    porta_par, porta_con, codigo = str(d.get("porta_pareamento", "")).strip(), str(d.get("porta_conexao", "")).strip(), \
        str(d.get("codigo", "")).strip()
    if not (porta_par.isdigit() and porta_con.isdigit() and re.fullmatch(r"\d{6}", codigo)):
        return jsonify({"erro": "Preencha as duas portas e o código de 6 números que aparecem no celular."}), 400
    ip = aparelho["ip"]

    def rodar(args, limite=20):
        r = subprocess.run([ADB] + args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=limite, creationflags=SEM_JANELA)
        return (r.stdout + r.stderr).strip()
    try:
        saida = rodar(["pair", f"{ip}:{porta_par}", codigo])
        if "success" not in saida.lower():
            return jsonify({"erro": "O pareamento não deu certo: " + (saida[-160:] or "sem resposta") +
                            ". Confira se o código ainda está aparecendo no celular."}), 502
        saida = rodar(["connect", f"{ip}:{porta_con}"])
        if "connected to" not in saida.lower():
            return jsonify({"erro": "Pareou, mas não conectou: " + saida[-160:]}), 502
        rodar(["-s", f"{ip}:{porta_con}", "tcpip", "5555"])  # deixa na porta de sempre (até o celular reiniciar)
        time.sleep(2.5)
        conexoes.discard(ip + ":5555")
        ok, msg = conectar(ip + ":5555")
    except subprocess.TimeoutExpired:
        return jsonify({"erro": "O celular demorou demais pra responder."}), 504
    registrar("site", request.usuario, f"Ligou o controle do celular {aparelho['nome']} (depuração por Wi-Fi)", ok)
    if not ok:
        return jsonify({"erro": "Pareou, mas a porta 5555 não abriu: " + msg}), 502
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/tela")
@exige_admin
def tela_do_aparelho(id_disp):
    """Tira um print da tela do celular/TV (só administrador)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    alvo = aparelho["ip"] + ":5555"
    try:
        with trava_do_aparelho(alvo):
            if alvo not in conexoes and not conectar(alvo)[0]:
                return jsonify({"erro": "O aparelho não respondeu"}), 502
            r = subprocess.run([ADB, "-s", alvo, "exec-out", "screencap", "-p"], timeout=15,
                               capture_output=True, creationflags=SEM_JANELA)
            if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
                # algumas TVs não mandam o print direto: salva num arquivo na TV e lê depois
                primeiro_erro = (r.stderr or r.stdout[:300]).decode("utf-8", "replace").strip()
                subprocess.run([ADB, "-s", alvo, "shell", "screencap -p /data/local/tmp/casa_tela.png"], timeout=15,
                               capture_output=True, creationflags=SEM_JANELA)
                r = subprocess.run([ADB, "-s", alvo, "exec-out", "cat /data/local/tmp/casa_tela.png"], timeout=15,
                                   capture_output=True, creationflags=SEM_JANELA)
                if not r.stdout.startswith(b"\x89PNG"):
                    print("Print da tela falhou:", primeiro_erro, (r.stderr or r.stdout[:300]).decode("utf-8", "replace"))
                    detalhe = primeiro_erro.splitlines()[0][:150] if primeiro_erro else "sem resposta"
                    return jsonify({"erro": f"Essa TV não deixou tirar o print ({detalhe})."}), 502
    except (OSError, subprocess.TimeoutExpired):
        return jsonify({"erro": "O aparelho demorou para responder"}), 504
    ao_vivo = request.args.get("ao_vivo") == "1"
    if not ao_vivo or aparelho["id"] not in tela_vista_em:
        registrar("site", request.usuario, f"Viu a tela de {aparelho['nome']}" + (" (ao vivo)" if ao_vivo else ""), True)
    tela_vista_em[aparelho["id"]] = time.time()
    dados, tipo = r.stdout, "image/png"
    try:  # ao vivo: JPEG menor = bem mais rápido
        from PIL import Image
        img = Image.open(io.BytesIO(r.stdout)).convert("RGB")
        tamanhos_tela[aparelho["id"]] = img.size
        if ao_vivo:
            img.thumbnail((1280, 1280))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=70)
            dados, tipo = buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    return app.response_class(dados, mimetype=tipo, headers={"Cache-Control": "no-store"})


tela_vista_em = {}
tamanhos_tela = {}


def achar_scrcpy():
    for p in (PASTA_DADOS / "scrcpy" / "scrcpy.exe", PASTA_DADOS / "scrcpy" / "scrcpy"):
        if p.is_file():
            return str(p)
    return shutil.which("scrcpy") or ""


@app.route("/api/dispositivos/<id_disp>/espelhar", methods=["POST"])
@exige_admin
def espelhar_tela(id_disp):
    """Abre a tela da TV/celular em tempo real (scrcpy) numa janela NESTE computador (o servidor)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    if request.remote_addr not in ("127.0.0.1", "::1") or "Cf-Connecting-Ip" in request.headers:
        return jsonify({"erro": "Isso abre uma janela no computador do servidor. Use o site aberto nele mesmo (localhost)."}), 400
    exe = achar_scrcpy()
    if not exe:
        return jsonify({"erro": f"Falta o scrcpy: coloque a pasta dele em {PASTA_DADOS / 'scrcpy'}."}), 400
    ambiente = dict(os.environ, ADB=ADB)  # usa o mesmo adb do site (dois adb diferentes brigam)
    comando = [exe, "-s", aparelho["ip"] + ":5555", "--window-title", f"Casa Conectada - {aparelho['nome']}",
               "--max-size", "1280", "--video-bit-rate", "6M", "--no-audio", "--stay-awake"]
    try:
        registro = open(PASTA_DADOS / "scrcpy.log", "a", encoding="utf-8", errors="replace")
        subprocess.Popen(comando, env=ambiente, cwd=str(Path(exe).parent), stdout=registro, stderr=subprocess.STDOUT,
                         creationflags=SEM_JANELA)
    except OSError as erro:
        return jsonify({"erro": f"Não consegui abrir o scrcpy: {erro}"}), 500
    registrar("site", request.usuario, f"Abriu a tela de {aparelho['nome']} em tempo real", True)
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/toque", methods=["POST"])
@exige_admin
def tocar_na_tela(id_disp):
    """Toque ou arrasto na tela (posições de 0 a 1, relativas à imagem da tela ao vivo)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    d = request.get_json(silent=True) or {}
    tam = tamanhos_tela.get(aparelho["id"])
    if not tam:
        ok, saida, codigo = adb_executar(aparelho, ["shell", "wm size"])
        achado = re.findall(r"(\d+)x(\d+)", saida or "")
        if not ok or not achado:
            return jsonify({"erro": "Não consegui saber o tamanho da tela"}), 502
        tam = tamanhos_tela[aparelho["id"]] = (int(achado[-1][0]), int(achado[-1][1]))

    def ponto(cx, cy):
        try:
            return int(max(0, min(1, float(d[cx]))) * (tam[0] - 1)), int(max(0, min(1, float(d[cy]))) * (tam[1] - 1))
        except (KeyError, TypeError, ValueError):
            raise ValueError
    try:
        if d.get("tipo") == "arrastar":
            (x1, y1), (x2, y2) = ponto("x1", "y1"), ponto("x2", "y2")
            comando = f"input swipe {x1} {y1} {x2} {y2} 250"
        else:
            x, y = ponto("x", "y")
            comando = f"input tap {x} {y}"
    except ValueError:
        return jsonify({"erro": "posição inválida"}), 400
    ok, saida, codigo = adb_executar(aparelho, ["shell", comando])
    if not ok:
        return jsonify({"erro": saida or "O aparelho não respondeu"}), codigo
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/app/acao", methods=["POST"])
@exige_login
def acao_no_app(id_disp):
    """Fechar (qualquer um) ou bloquear/desbloquear (só admin) um app do celular."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    dados = request.get_json(silent=True) or {}
    pacote, acao = str(dados.get("pacote", "")), dados.get("acao")
    if not PACOTE_RE.match(pacote) or len(pacote) > 100:
        return jsonify({"erro": "nome de app inválido"}), 400
    comandos = {"fechar": ["am", "force-stop", pacote],
                "bloquear": ["pm", "disable-user", "--user", "0", pacote],
                "desbloquear": ["pm", "enable", pacote],
                "desinstalar": ["pm", "uninstall", pacote]}
    if acao not in comandos:
        return jsonify({"erro": "ação desconhecida"}), 400
    if acao != "fechar" and request.papel != "admin":
        return jsonify({"erro": "Só o administrador pode bloquear apps."}), 403
    if acao in ("bloquear", "desinstalar"):
        ok, terceiros, codigo = adb_executar(aparelho, ["shell", "pm", "list", "packages", "-3"])
        if not ok:
            return jsonify({"erro": terceiros}), codigo
        if f"package:{pacote}" not in terceiros.split():
            return jsonify({"erro": "Por segurança, só dá pra bloquear ou desinstalar apps que foram instalados (não os do sistema)."}), 400
    ok, saida, codigo = adb_executar(aparelho, ["shell"] + comandos[acao])
    if not ok or "Exception" in saida or "Error" in saida:
        return jsonify({"erro": (saida or "O celular recusou").strip()[:200]}), codigo if not ok else 502
    cache_apps.pop(aparelho["id"], None)
    nomes = {"fechar": "Fechou", "bloquear": "Bloqueou", "desbloquear": "Desbloqueou", "desinstalar": "Desinstalou"}
    registrar("site", request.usuario, f"{nomes[acao]} {rotulo_app(pacote)} em {aparelho['nome']}", True)
    return jsonify({"ok": True})


class _Energia(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


# ---------- Status do computador: processador, memória e temperatura ----------
class _Memoria(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _Tempo(ctypes.Structure):
    _fields_ = [("baixo", ctypes.c_ulong), ("alto", ctypes.c_ulong)]


def _tempos_cpu():
    ocioso, nucleo, usuario = _Tempo(), _Tempo(), _Tempo()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(ocioso), ctypes.byref(nucleo), ctypes.byref(usuario))
    v = lambda t: (t.alto << 32) | t.baixo
    return v(ocioso), v(nucleo) + v(usuario)


_cache_temperatura = {"t": 0.0, "valor": None}


def ler_temperaturas():
    """Temperaturas em °C: do LibreHardwareMonitor (se aberto) ou da zona térmica do Windows. Guardado por 60 s."""
    if time.time() - _cache_temperatura["t"] < 60:
        return _cache_temperatura["valor"]
    temps = {}
    try:  # LibreHardwareMonitor com o "Remote Web Server" ligado (porta 8085)
        with urllib.request.urlopen("http://127.0.0.1:8085/data.json", timeout=0.4) as r:
            arvore = json.loads(r.read(4 * 1024 * 1024))
        pilha = [arvore]
        while pilha:
            no = pilha.pop()
            texto, valor = str(no.get("Text", "")), str(no.get("Value", ""))
            if "°C" in valor:
                numero = float(valor.replace("°C", "").replace(",", ".").strip() or 0)
                if "cpu" not in temps and ("CPU Package" in texto or "Tctl" in texto or "Tdie" in texto):
                    temps["cpu"] = numero
                elif texto == "GPU Core" or (texto == "GPU Hot Spot" and "gpu" not in temps):
                    temps["gpu"] = numero
            pilha.extend(no.get("Children", []))
    except (OSError, ValueError):
        pass
    if not temps and sys.platform == "win32":
        try:  # zona térmica da placa (Windows 8 ou mais novo, não precisa de administrador)
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation).HighPrecisionTemperature"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6, creationflags=SEM_JANELA)
            valores = [int(l) for l in r.stdout.split() if l.strip().isdigit()]
            if valores:
                temps["placa"] = round(max(valores) / 10 - 273.15, 1)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    if "gpu" not in temps and sys.platform == "win32":  # placa NVIDIA: o próprio driver diz a temperatura
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=SEM_JANELA)
            partes = [x.strip() for x in r.stdout.splitlines()[0].split(",")] if r.returncode == 0 and r.stdout.strip() else []
            if partes and partes[0].isdigit():
                temps["gpu"] = float(partes[0])
            if len(partes) > 1 and partes[1].isdigit():
                _cache_temperatura["gpu_uso"] = int(partes[1])
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            pass
    _cache_temperatura.update(t=time.time(), valor=temps or None)
    return temps or None


def status_do_pc():
    info = {}
    if sys.platform.startswith("linux"):
        return status_linux()
    if sys.platform != "win32":
        return info
    try:
        m = _Memoria()
        m.dwLength = ctypes.sizeof(_Memoria)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            info["memoria_pct"] = int(m.dwMemoryLoad)
            info["memoria_total_gb"] = round(m.ullTotalPhys / 1024 ** 3, 1)
        o1, t1 = _tempos_cpu()
        time.sleep(0.3)
        o2, t2 = _tempos_cpu()
        if t2 > t1:
            info["cpu_pct"] = max(0, min(100, round(100 * (1 - (o2 - o1) / (t2 - t1)))))
    except (AttributeError, OSError):
        pass
    # A leitura da temperatura pode demorar (PowerShell): usa o último valor e atualiza em segundo plano
    if time.time() - _cache_temperatura["t"] >= 60 and not _cache_temperatura.get("lendo"):
        _cache_temperatura["lendo"] = True

        def atualizar():
            try:
                ler_temperaturas()
            finally:
                _cache_temperatura["lendo"] = False
        threading.Thread(target=atualizar, daemon=True).start()
    info["temperaturas"] = _cache_temperatura["valor"]
    if _cache_temperatura.get("gpu_uso") is not None:
        info["gpu_pct"] = _cache_temperatura["gpu_uso"]
    return info


def info_deste_pc():
    info = {"nome": platform.node(), "sistema": f"{platform.system()} {platform.release()}",
            "versao": nome_versao(versao_local()), "modo": config_atualiza()["modo"],
            "publica": config_atualiza()["publica"], "hub": config_atualiza()["hub"],
            "inicia_com_windows": inicia_com_windows() if sys.platform == "win32" else None,
            "bateria": None, "carregando": None, "ligado_ha_min": None}
    try:
        uso = shutil.disk_usage(str(Path.home().anchor or "/"))
        info["disco_livre_gb"] = round(uso.free / 1024 ** 3, 1)
        info["disco_total_gb"] = round(uso.total / 1024 ** 3, 1)
    except OSError:
        pass
    if sys.platform == "win32":
        try:
            e = _Energia()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(e)):
                pct = e.BatteryLifePercent & 0xFF
                if pct != 255 and (e.BatteryFlag & 0xFF) != 128:  # 128 = sem bateria
                    info["bateria"] = pct
                    info["carregando"] = e.ACLineStatus == 1
            ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            info["ligado_ha_min"] = int(ctypes.windll.kernel32.GetTickCount64() // 60000)
        except (AttributeError, OSError):
            pass
        info["descanso"] = minutos_do_descanso()
        info["acesso_inicio"] = acesso_inicia_com_windows()
    info.update(status_do_pc())
    return info


_FERRAMENTAS_STEAM = {"228980", "1070560", "1391110", "1628350", "1493710", "2180100", "250820", "1826330"}


def pastas_steam():
    """Pastas de biblioteca da Steam neste PC (a principal e as de outros discos)."""
    principal = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            principal = winreg.QueryValueEx(k, "SteamPath")[0]
    except (OSError, ImportError):
        pass
    for padrao in (principal, r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        if padrao and Path(padrao, "steamapps").is_dir():
            principal = padrao
            break
    else:
        return []
    pastas = [Path(principal, "steamapps")]
    try:
        texto = Path(principal, "steamapps", "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        for caminho in re.findall(r'"path"\s+"([^"]+)"', texto):
            p = Path(caminho.replace("\\\\", "\\"), "steamapps")
            if p.is_dir() and p not in pastas:
                pastas.append(p)
    except OSError:
        pass
    return pastas


def listar_jogos_steam():
    jogos = {}
    for pasta in pastas_steam():
        for arq in pasta.glob("appmanifest_*.acf"):
            try:
                texto = arq.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            campos = dict(re.findall(r'"(appid|name|StateFlags|SizeOnDisk|LastPlayed)"\s+"([^"]*)"', texto))
            appid = campos.get("appid", "")
            if not appid.isdigit() or appid in _FERRAMENTAS_STEAM or "redistributable" in campos.get("name", "").lower():
                continue
            if not int(campos.get("StateFlags", "0") or 0) & 4:  # 4 = instalado e pronto pra jogar
                continue
            jogos[appid] = {"appid": appid, "nome": campos.get("name", appid)[:80],
                            "gb": round(int(campos.get("SizeOnDisk", "0") or 0) / 1024 ** 3, 1),
                            "jogado": int(campos.get("LastPlayed", "0") or 0)}
    return sorted(jogos.values(), key=lambda j: (-j["jogado"], j["nome"].lower()))


def executar_no_pc(acao, texto="", quem=""):
    """Roda uma ação NESTE computador. Devolve (ok, resultado)."""
    if acao == "info":
        return True, info_deste_pc()
    if acao == "descanso":
        return mudar_descanso(texto)
    if acao in ("acesso_inicio_on", "acesso_inicio_off"):
        return acesso_com_windows(acao.endswith("on"))
    if acao in ("steam", "steam_janela", "steam_sair"):
        if sys.platform != "win32" or not pastas_steam():
            return False, "Não achei a Steam neste computador."
        os.startfile({"steam": "steam://open/bigpicture", "steam_janela": "steam://open/games",
                      "steam_sair": "steam://close/bigpicture"}[acao])
        return True, "ok"
    if acao == "jogos":
        return True, listar_jogos_steam() if sys.platform == "win32" else []
    if acao == "jogo":
        appid = "".join(ch for ch in str(texto) if ch.isdigit())[:10]
        jogo = next((j for j in listar_jogos_steam() if j["appid"] == appid), None) if sys.platform == "win32" else None
        if not jogo:
            return False, "Esse jogo não está instalado na Steam deste computador."
        os.startfile(f"steam://rungameid/{appid}")
        return True, jogo["nome"]
    if sys.platform.startswith("linux"):
        return executar_no_linux(acao)
    if sys.platform != "win32":
        return False, "Esse comando só funciona em computador com Windows."
    aviso = "Casa Conectada: o computador vai {} em 1 minuto. Salve o que estiver fazendo."
    comandos = {
        "desligar": ["shutdown", "/s", "/t", "60", "/c", aviso.format("desligar")],
        "reiniciar": ["shutdown", "/r", "/t", "60", "/c", aviso.format("reiniciar")],
        "cancelar": ["shutdown", "/a"],
    }
    try:
        if acao in comandos:
            r = subprocess.run(comandos[acao], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, creationflags=SEM_JANELA)
            if r.returncode != 0 and acao != "cancelar":
                return False, (r.stderr or r.stdout or "o Windows recusou").strip()[:200]
            return True, "ok"
        if acao == "bloquear":
            ctypes.windll.user32.LockWorkStation()
            return True, "ok"
        if acao == "suspender":
            def dormir():
                time.sleep(2)
                subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=SEM_JANELA)
            threading.Thread(target=dormir, daemon=True).start()
            return True, "ok"
        if acao == "mensagem":
            import avisotela  # cartão nosso, por cima de tudo (o popup antigo podia abrir escondido atrás das janelas)
            return avisotela.mostrar(texto, quem)
        if acao == "atualizar":
            ok, msg = atualizar_agora("site")
            return ok, msg
        if acao in ("inicio_on", "inicio_off"):
            return ligar_inicio_com_windows(acao == "inicio_on")
    except (OSError, subprocess.TimeoutExpired) as erro:
        return False, str(erro)
    return False, "ação desconhecida"


ACOES_PC = {"info", "bloquear", "suspender", "desligar", "reiniciar", "cancelar", "mensagem", "atualizar", "jogos", "jogo",
            "inicio_on", "inicio_off", "descanso", "acesso_inicio_on", "acesso_inicio_off", "steam", "steam_janela", "steam_sair"}


@app.route("/api/sync/pc", methods=["POST"])
def rota_sync_pc():
    """Outro servidor da casa pedindo uma ação neste computador (pedido cifrado com a chave da casa)."""
    try:
        pedido = json.loads(decifrar(request.get_data()).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return jsonify({"erro": "recusado"}), 403
    acao = pedido.get("acao")
    if acao not in ACOES_PC:
        return jsonify({"erro": "ação desconhecida"}), 400
    ok, resultado = executar_no_pc(acao, pedido.get("texto", ""), str(pedido.get("quem", ""))[:30])
    if acao != "info":
        registrar("rede", str(pedido.get("quem", "outro servidor"))[:30], f"Computador: {acao}", ok,
                  "" if ok else str(resultado))
    resposta = json.dumps({"ok": ok, "resultado": resultado}).encode("utf-8")
    return app.response_class(cifrar(resposta), mimetype="application/octet-stream")


def pedir_acao_pc(aparelho, acao, texto, quem):
    """Faz a ação neste computador ou pede pro Casa Conectada do outro computador. Devolve (ok, resultado)."""
    if aparelho["ip"] in ("127.0.0.1", ip_da_rede()):
        return executar_no_pc(acao, texto, quem)
    try:
        pedido = json.dumps({"acao": acao, "texto": str(texto)[:150], "quem": quem}).encode()
        resposta = json.loads(_postar_cifrado(f"http://{aparelho['ip']}:{PORTA}/api/sync/pc", pedido, 15).decode())
        return resposta.get("ok"), resposta.get("resultado")
    except urllib.error.HTTPError as erro:
        return False, ("Esse computador tem o Casa Conectada, mas recusou o pedido "
                       f"({erro.code}): ele está numa versão antiga ou com outra chave.")
    except (OSError, ValueError):
        return False, "sem_agente"


@app.route("/api/dispositivos/<id_disp>/pc", methods=["POST"])
@exige_login
def acao_no_pc(id_disp):
    """Controla um notebook/servidor que tem o Casa Conectada instalado."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    dados = request.get_json(silent=True) or {}
    acao = dados.get("acao")
    if acao not in ACOES_PC:
        return jsonify({"erro": "ação desconhecida"}), 400
    if acao not in ("info", "mensagem") and request.papel != "admin":
        return jsonify({"erro": "Só o administrador pode fazer isso."}), 403
    ok, resultado = pedir_acao_pc(aparelho, acao, dados.get("texto", ""), request.usuario)
    if not ok and resultado == "sem_agente":
        return jsonify({"erro": "sem_agente"}), 502
    if acao != "info":
        registrar("site", request.usuario, f"{aparelho['nome']}: {acao}", bool(ok), "" if ok else str(resultado))
    if not ok:
        return jsonify({"erro": str(resultado)}), 502
    return jsonify({"ok": True, "resultado": resultado})


# ---------- Aba Servidores: todos os computadores da casa com o Casa Conectada ----------
def info_de_servidor(ip):
    """Pergunta a um servidor da casa como ele está (pedido cifrado). None se não respondeu."""
    if ip in ("127.0.0.1", ip_da_rede()):
        return info_deste_pc()
    try:
        pedido = json.dumps({"acao": "info", "quem": "aba Servidores"}).encode()
        resposta = json.loads(_postar_cifrado(f"http://{ip}:{PORTA}/api/sync/pc", pedido, 4).decode())
        return resposta.get("resultado") if resposta.get("ok") else None
    except urllib.error.HTTPError as erro:
        return {"erro": "versao_antiga" if erro.code in (404, 405) else "chave_diferente"}
    except (OSError, ValueError):
        return None


@app.route("/api/servidores")
@exige_admin
def listar_servidores():
    eu = ip_da_rede()
    cfg = config_atualiza()
    aparelhos = {d.get("ip"): d for d in listar_dispositivos_salvos() if d.get("tipo") in ("servidor", "notebook")}
    ips = [eu] + [ip for ip, d in aparelhos.items() if d.get("tipo") == "servidor" and ip != eu]
    ips += [ip for ip in contatos_sync if ip not in ips]
    origem = cfg.get("hub_url", "") or cfg.get("origem", "")
    for url in {cfg.get("hub_url", ""), cfg.get("origem", "")} - {""}:
        ip_url = url.replace("http://", "").split(":")[0]
        if ip_url not in ips:
            ips.append(ip_url)
    with ThreadPoolExecutor(max_workers=8) as pool:
        infos = list(pool.map(info_de_servidor, ips))
    lista = []
    for ip, info in zip(ips, infos):
        aparelho = aparelhos.get(ip)
        item = {"ip": ip, "este": ip == eu, "online": bool(info) and "erro" not in (info or {}),
                "info": info if info and "erro" not in info else None,
                "problema": (info or {}).get("erro", ""),
                "aparelho_id": aparelho["id"] if aparelho else "", "nome": aparelho["nome"] if aparelho else "",
                "site": f"http://{ip}:{PORTA}"}
        if ip in contatos_sync:
            item["ultima_sync"] = estado_sync["contatos"].get(ip, "")
            item["sem_contato"] = contatos_sync[ip]["perdido"]
        if ip != eu and origem and ip == origem.replace("http://", "").split(":")[0]:
            item["ultima_sync"] = estado_sync.get("ultima", "")
            item["sem_contato"] = falhas_sync["perdido"]
        lista.append(item)
    return jsonify({"servidores": lista, "eu": eu, "modo": cfg["modo"], "hub": cfg["hub"], "publica": cfg["publica"]})


# ---------- Ligar o Casa Conectada junto com o Windows ----------
NOME_ATALHO_INICIO = "Casa Conectada.vbs"


def pasta_inicializar():
    appdata = os.environ.get("APPDATA")
    if sys.platform != "win32" or not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def inicia_com_windows():
    pasta = pasta_inicializar()
    return bool(pasta and (pasta / NOME_ATALHO_INICIO).exists())


def ligar_inicio_com_windows(ligar):
    """Cria (ou tira) um atalho na pasta Inicializar que abre o servidor minimizado quando o Windows liga."""
    pasta = pasta_inicializar()
    if pasta is None:
        return False, "Isso só funciona em computador com Windows."
    atalho = pasta / NOME_ATALHO_INICIO
    if not ligar:
        try:
            atalho.unlink()
        except FileNotFoundError:
            pass
        except OSError as erro:
            return False, f"Não consegui tirar o atalho: {erro}"
        return True, "O Casa Conectada não vai mais ligar sozinho com o Windows."
    lancador = PASTA_APP / "iniciar-casa-conectada.bat"
    bat = "\r\n".join([
        "@echo off",
        "title Casa Conectada - servidor (deixe esta janela aberta)",
        f'cd /d "{PASTA}"',
        f'set "ADB_PATH={ADB}"',
        f'set "CASA_DADOS={PASTA_DADOS}"',
        ":ligar",
        f'"{sys.executable}" -X utf8 "{Path(__file__).resolve()}"',
        "if errorlevel 3 if not errorlevel 4 (",
        "  timeout /t 3 >nul",
        "  goto ligar",
        ")",
        "",
    ])
    vbs = f'CreateObject("WScript.Shell").Run """{lancador}""", 7, False\r\n'  # 7 = minimizado
    try:
        # o cmd lê o .bat na página de código do console ("oem"); o .vbs é lido em "mbcs" (ANSI)
        lancador.write_text(bat, encoding="oem" if sys.platform == "win32" else "utf-8")
        pasta.mkdir(parents=True, exist_ok=True)
        atalho.write_text(vbs, encoding="mbcs" if sys.platform == "win32" else "utf-8")
    except OSError as erro:
        return False, f"Não consegui criar o atalho: {erro}"
    return True, "Pronto: o Casa Conectada vai abrir sozinho (minimizado) quando este computador ligar."


@app.route("/api/servidores/inicio", methods=["POST"])
@exige_admin
def rota_inicio_com_windows():
    dados = request.get_json(silent=True) or {}
    ip, ligar = str(dados.get("ip", "")), bool(dados.get("ligar"))
    if ip in ("", "127.0.0.1", ip_da_rede()):
        ok, msg = ligar_inicio_com_windows(ligar)
    else:
        try:
            pedido = json.dumps({"acao": "inicio_on" if ligar else "inicio_off", "quem": request.usuario}).encode()
            resposta = json.loads(_postar_cifrado(f"http://{ip}:{PORTA}/api/sync/pc", pedido, 8).decode())
            ok, msg = resposta.get("ok"), resposta.get("resultado")
        except urllib.error.HTTPError:
            return jsonify({"erro": "Esse servidor está numa versão antiga. Atualize ele primeiro."}), 502
        except (OSError, ValueError):
            return jsonify({"erro": "Esse servidor não respondeu."}), 502
    registrar("site", request.usuario, f"Ligar com o Windows ({ip or 'este'}): {'sim' if ligar else 'não'}", bool(ok))
    if not ok:
        return jsonify({"erro": str(msg)}), 502
    return jsonify({"ok": True, "mensagem": msg})


# ---------- Rede de casa: aparelhos conectados e quem está em casa ----------
ARQ_PRESENCA = PASTA_DADOS / "presenca.json"  # celulares de cada pessoa (sincronizado)
FABRICANTES = {  # começo do MAC -> fabricante (os mais comuns em casa)
    "00:1A:11": "Google", "3C:5A:B4": "Google", "F4:F5:D8": "Google", "D8:6C:63": "Google",
    "AC:63:BE": "Amazon", "74:C2:46": "Amazon", "FC:65:DE": "Amazon", "44:65:0D": "Amazon",
    "F0:18:98": "Apple", "A4:83:E7": "Apple", "BC:D0:74": "Apple", "3C:22:FB": "Apple", "DC:A9:04": "Apple",
    "8C:85:90": "Apple", "F4:0F:24": "Apple", "28:CF:E9": "Apple", "AC:BC:32": "Apple", "60:F8:1D": "Apple",
    "5C:0A:5B": "Samsung", "8C:77:12": "Samsung", "A0:CB:FD": "Samsung", "FC:A1:3E": "Samsung", "84:25:19": "Samsung",
    "B4:79:A7": "Samsung", "E4:7C:F9": "Samsung", "34:14:5F": "Samsung", "50:01:BB": "Samsung", "C0:BD:D1": "Samsung",
    "64:CC:2E": "Xiaomi", "28:6C:07": "Xiaomi", "F8:A4:5F": "Xiaomi", "7C:1D:D9": "Xiaomi", "50:EC:50": "Xiaomi",
    "AC:C1:EE": "Xiaomi", "04:CF:8C": "Xiaomi", "9C:99:A0": "Xiaomi", "D4:63:FE": "Motorola", "E8:91:20": "Motorola",
    "34:BB:26": "Motorola", "40:78:6A": "Motorola", "CC:61:E5": "Motorola", "9C:D9:17": "Motorola",
    "C8:28:E5": "TCL", "B8:BC:5B": "TCL", "8C:F7:10": "TCL", "60:32:B1": "TCL", "00:A0:96": "TCL",
    "A8:23:FE": "LG", "C8:08:E9": "LG", "88:C9:D0": "LG", "64:BC:0C": "LG",
    "B0:4E:26": "TP-Link", "50:C7:BF": "TP-Link", "98:DA:C4": "TP-Link", "C0:06:C3": "TP-Link", "60:A4:B7": "TP-Link",
    "00:E0:4C": "Realtek", "52:54:00": "Máquina virtual", "08:00:27": "Máquina virtual",
    "3C:A9:F4": "Intel", "A4:C3:F0": "Intel", "F8:94:C2": "Intel", "8C:8D:28": "Intel", "DC:21:5C": "Intel",
    "24:4B:FE": "ASUS", "04:D9:F5": "ASUS", "1C:87:2C": "ASUS", "E8:9C:25": "ASUS",
    "C4:6E:1F": "TP-Link", "E0:06:E6": "Hon Hai (Foxconn)", "B0:A4:60": "Intel",
    "24:0A:C4": "Espressif (casa inteligente)", "84:F3:EB": "Espressif (casa inteligente)", "A4:CF:12": "Espressif (casa inteligente)",
    "BC:DD:C2": "Espressif (casa inteligente)", "D8:F1:5B": "Espressif (casa inteligente)",
    "00:25:9E": "Huawei", "48:46:FB": "Huawei", "E8:CD:2D": "Huawei", "C8:51:95": "Huawei",
    "34:6B:5B": "ZTE", "FC:2D:5E": "ZTE", "D0:5B:A8": "ZTE", "00:1E:73": "ZTE", "54:22:F8": "ZTE",
    "E8:65:D4": "Fiberhome", "C4:70:0B": "Fiberhome", "8C:14:B4": "Fiberhome",
}
MAC_TEXTO_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})\s+((?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2})")
estado_rede = {"quando": 0.0, "itens": [], "vistos": {}}  # vistos: mac -> último momento visto
trava_rede = threading.Lock()


def fabricante_do_mac(mac):
    if int(mac[1], 16) & 2:  # bit "local": MAC privado/aleatório (iPhone e Android novos usam por rede)
        return "MAC privado (celular)"
    return FABRICANTES.get(mac[:8], "")


def tabela_arp():
    comando = ["arp", "-a"] if sys.platform == "win32" else ["ip", "neigh"]
    try:
        r = subprocess.run(comando, capture_output=True, text=True, timeout=8, creationflags=SEM_JANELA, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return {}
    pares = {}
    for linha in r.stdout.splitlines():
        if sys.platform != "win32":  # "192.168.0.5 dev wlan0 lladdr aa:bb:.. REACHABLE"
            partes = linha.split()
            if "lladdr" in partes:
                linha = partes[0] + " " + partes[partes.index("lladdr") + 1]
        m = MAC_TEXTO_RE.search(linha)
        if m:
            ip, mac = m.group(1), m.group(2).upper().replace("-", ":")
            if mac.startswith(("FF:FF", "01:00:5E", "33:33")) or mac == "00:00:00:00:00:00":
                continue
            pares[ip] = mac
    return pares


def nome_na_rede(ip):
    try:
        return socket.gethostbyaddr(ip)[0].split(".")[0][:40]
    except (OSError, UnicodeError):
        return ""


def varrer_rede():
    """'Chama' cada endereço da rede (um pacotinho UDP faz o computador descobrir quem responde) e lê a tabela ARP."""
    eu = ip_da_rede()
    base = eu.rsplit(".", 1)[0]
    ips = [f"{base}.{n}" for n in range(1, 255)]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for ip in ips:
            try:
                s.sendto(b"\x00", (ip, 9))
            except OSError:
                pass
    time.sleep(2.5)
    pares = {ip: mac for ip, mac in tabela_arp().items() if ip.startswith(base + ".") and ip != f"{base}.255"}
    try:
        corrigir_ips(pares)
    except Exception as erro:
        print("Corrigir IPs:", erro)
    with ThreadPoolExecutor(max_workers=32) as pool:
        nomes = dict(zip(pares, pool.map(nome_na_rede, pares)))
    aparelhos = {d.get("ip"): d for d in listar_dispositivos_salvos()}
    donos = {p.get("mac"): p for p in ler_json(ARQ_PRESENCA, []) if isinstance(p, dict)}
    apelidos = {c.get("mac"): c.get("apelido", "") for c in ler_json(ARQ_REDE_CONHECIDOS, []) if isinstance(c, dict)}
    usuarios = ler_usuarios()
    agora = time.time()
    itens = []
    for ip, mac in sorted(pares.items(), key=lambda par: int(par[0].rsplit(".", 1)[1])):
        dono = donos.get(mac)
        item = {"ip": ip, "mac": mac, "fabricante": fabricante_completo(mac), "nome": nomes.get(ip, ""),
                "apelido": apelidos.get(mac, ""),
                "roteador": ip == f"{base}.1", "cadastrado": (aparelhos.get(ip) or {}).get("nome", ""),
                "dono": (dono or {}).get("usuario", ""), "dono_nome": ""}
        if item["dono"]:
            item["dono_nome"] = (usuarios.get(item["dono"]) or {}).get("nome") or item["dono"]
        itens.append(item)
    itens.append({"ip": eu, "mac": "", "fabricante": "", "nome": platform.node(), "roteador": False,
                  "cadastrado": "", "dono": "", "dono_nome": "", "este": True})
    with trava_rede:
        estado_rede["quando"] = agora
        estado_rede["itens"] = itens
        for item in itens:
            if item["mac"]:
                estado_rede["vistos"][item["mac"]] = agora
    try:
        anotar_rede(itens, agora)
    except Exception as erro:
        print("Histórico da rede:", erro)
    return itens


def laco_presenca():
    """Varre a rede a cada 3 minutos: quem está em casa, IPs que mudaram e aparelhos novos."""
    time.sleep(30)
    while True:
        try:
            varrer_rede()
            checar_rotinas()
        except Exception as erro:  # nunca derruba o servidor
            print("Rede:", erro)
        time.sleep(180)


@app.route("/api/rede")
@exige_admin
def ver_rede():
    with trava_rede:
        return jsonify({"itens": estado_rede["itens"], "quando": estado_rede["quando"]})


@app.route("/api/rede/varrer", methods=["POST"])
@exige_admin
def rota_varrer_rede():
    return jsonify({"itens": varrer_rede(), "quando": estado_rede["quando"]})


@app.route("/api/rede/dono", methods=["POST"])
@exige_admin
def marcar_dono():
    """Diz de quem é um celular (pelo MAC). usuario vazio = tira."""
    dados = request.get_json(silent=True) or {}
    mac = str(dados.get("mac", "")).upper().replace("-", ":")
    usuario = str(dados.get("usuario", "")).strip().lower()
    if not MAC_RE.match(mac):
        return jsonify({"erro": "MAC inválido"}), 400
    if usuario and usuario not in ler_usuarios():
        return jsonify({"erro": "Usuário não encontrado"}), 404
    with trava_arquivos:
        lista = [p for p in ler_json(ARQ_PRESENCA, []) if isinstance(p, dict) and p.get("mac") != mac]
        if usuario:
            lista.append({"id": mac.replace(":", ""), "mac": mac, "usuario": usuario})
        salvar_json(ARQ_PRESENCA, lista)
    with trava_rede:
        for item in estado_rede["itens"]:
            if item.get("mac") == mac:
                item["dono"] = usuario
                item["dono_nome"] = (ler_usuarios().get(usuario) or {}).get("nome") or usuario if usuario else ""
    return jsonify({"ok": True})


@app.route("/api/presenca")
@exige_login
def quem_esta_em_casa():
    if not [p for p in ler_json(ARQ_PRESENCA, []) if isinstance(p, dict)]:
        return jsonify({"pessoas": [], "configurado": False})
    pessoas = pessoas_em_casa().values()
    return jsonify({"pessoas": sorted(pessoas, key=lambda x: (not x["em_casa"], x["nome"])), "configurado": True})


# ---------- Comandos de voz/texto sem IA ("desliga a TV da sala") ----------
APPS_POR_NOME = {
    "youtube": ["com.google.android.youtube.tv", "com.google.android.youtube"],
    "netflix": ["com.netflix.ninja", "com.netflix.mediaclient"],
    "prime": ["com.amazon.amazonvideo.livingroom", "com.amazon.avod.thirdpartyclient"],
    "disney": ["com.disney.disneyplus"], "max": ["com.wbd.stream", "com.hbo.hbonow"],
    "globoplay": ["com.globo.globotv"], "spotify": ["com.spotify.tv.android", "com.spotify.music"],
    "plex": ["com.plexapp.android"], "twitch": ["tv.twitch.android.app"], "pluto": ["tv.pluto.android"],
    "whatsapp": ["com.whatsapp"], "instagram": ["com.instagram.android"], "tiktok": ["com.zhiliaoapp.musically"],
}
NOME_BONITO_APP = {"youtube": "YouTube", "netflix": "Netflix", "prime": "Prime Video", "disney": "Disney+",
                   "max": "Max", "globoplay": "Globoplay", "spotify": "Spotify", "plex": "Plex", "twitch": "Twitch",
                   "pluto": "Pluto TV", "whatsapp": "WhatsApp", "instagram": "Instagram", "tiktok": "TikTok"}
PALAVRAS_VAZIAS = {"tv", "televisao", "da", "do", "de", "a", "o", "na", "no", "em", "celular", "notebook"}
NUMEROS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
           "oito": 8, "nove": 9, "dez": 10}


def _escolher_aparelhos(t, aparelhos):
    """Acha de quais aparelhos a frase fala pelo nome ('sala', 'quarto'). 'todas'/'tudo' = todas as TVs."""
    controlaveis = [d for d in aparelhos if d.get("tipo") in ("tv", "celular", "outro")]
    if re.search(r"\b(todas|todos|tudo|todas as tvs)\b", t):
        return [d for d in controlaveis if d.get("tipo") == "tv"] or controlaveis
    palavras = set(t.split())
    pontos = []
    for d in controlaveis:
        chaves = [w for w in sem_acento(d["nome"]).split() if w not in PALAVRAS_VAZIAS]
        acertos = sum(1 for w in chaves if w in palavras)
        if acertos:
            pontos.append((acertos, d))
    if pontos:
        melhor = max(p for p, _ in pontos)
        return [d for p, d in pontos if p == melhor]
    tvs = [d for d in controlaveis if d.get("tipo") == "tv"]
    return tvs if len(tvs) == 1 else []


def entender_comando(texto, aparelhos, cenas):
    """Transforma a frase em passos. Devolve (passos, cena, resposta) ou (None, None, motivo)."""
    t = re.sub(r"[^a-z0-9 ]", " ", sem_acento(texto))
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return None, None, "Diga o que fazer."
    # Cena pelo nome ("boa noite", "roda a cena cinema")
    for c in cenas:
        nome = sem_acento(c.get("nome", ""))
        if nome and (nome in t):
            return [], c, f"Rodando a cena \"{c['nome']}\"."
    alvo = _escolher_aparelhos(t, aparelhos)
    numero = next((int(w) for w in t.split() if w.isdigit() and int(w) <= 30), None) \
        or next((NUMEROS[w] for w in t.split() if w in NUMEROS), None)

    def passos_para(acao, **extra):
        return [dict({"tipo": acao, "dispositivo_id": d["id"]}, **extra) for d in alvo]

    acao = None
    app = next((nome for nome in APPS_POR_NOME if re.search(r"\b" + nome + r"\b", t)), None)
    if app and not re.search(r"\b(desliga|desligar|apaga|apagar|fecha|fechar)\b", t):
        pacotes = APPS_POR_NOME[app]
        passos = []
        for d in alvo:
            ok, apps, _ = listar_apps(d)
            instalados = {a["pacote"] for a in apps} if ok else set()
            pacote = next((p for p in pacotes if p in instalados), pacotes[0])
            passos.append({"tipo": "app", "dispositivo_id": d["id"], "pacote": pacote})
        acao, feito = "app", f"abri o {NOME_BONITO_APP.get(app, app.title())}"
    elif re.search(r"\b(desliga|desligar|apaga|apagar)\b", t):
        acao, passos, feito = "desligar", passos_para("comando", comando="SLEEP", repetir=1), "desliguei"
    elif re.search(r"\b(liga|ligar|acende|acender)\b", t):
        acao, passos, feito = "ligar", passos_para("acordar"), "mandei ligar"
    elif re.search(r"\b(aumenta|aumentar|sobe|subir|mais alto)\b", t) or re.search(r"volume (mais|pra cima|\+)", t):
        acao, passos, feito = "volume", passos_para("comando", comando="VOLUME_UP", repetir=numero or 3), "aumentei o volume"
    elif re.search(r"\b(abaixa|abaixar|diminui|diminuir|mais baixo|baixa)\b", t) or re.search(r"volume (menos|pra baixo|-)", t):
        acao, passos, feito = "volume", passos_para("comando", comando="VOLUME_DOWN", repetir=numero or 3), "abaixei o volume"
    elif re.search(r"\b(muta|mutar|mudo|silencio|sem som|tira o som)\b", t):
        acao, passos, feito = "mudo", passos_para("comando", comando="MUTE", repetir=1), "deixei no mudo"
    elif re.search(r"\b(pausa|pausar|pause|continua|continuar|play|despausa)\b", t):
        acao, passos, feito = "play", passos_para("comando", comando="MEDIA_PLAY_PAUSE", repetir=1), "apertei play/pause"
    elif re.search(r"\b(volta|voltar)\b", t):
        acao, passos, feito = "voltar", passos_para("comando", comando="BACK", repetir=1), "voltei"
    elif re.search(r"\b(inicio|tela inicial|home)\b", t):
        acao, passos, feito = "inicio", passos_para("comando", comando="HOME", repetir=1), "fui pro início"
    elif re.search(r"\b(manda|mandar|mostra|mostrar|avisa|avisar|escreve)\b.*\b(mensagem|aviso|que|dizendo)\b", t):
        m = re.search(r"\b(?:dizendo|que|mensagem)\b\s*(?:que\s+)?(.+)$", texto, re.I)
        recado = (m.group(1) if m else "").strip()
        for d in alvo:  # tira o nome do aparelho do fim do recado ("... na tv da sala")
            recado = re.sub(r"\s*(na|no)\s+" + re.escape(d["nome"]) + r"\s*$", "", recado, flags=re.I)
        if not recado:
            return None, None, "Qual é a mensagem? Ex: \"avisa na TV da sala que o jantar está pronto\"."
        acao, passos, feito = "mensagem", passos_para("mensagem", texto=recado[:150]), "mostrei a mensagem"
    if acao is None:
        return None, None, "Não entendi esse comando."
    if not alvo:
        nomes = ", ".join(d["nome"] for d in aparelhos if d.get("tipo") in ("tv", "celular", "outro")) or "nenhum"
        return None, None, f"Em qual aparelho? Diga o nome (ex: \"na TV da sala\"). Aparelhos: {nomes}."
    return passos, None, f"Pronto, {feito}: " + ", ".join(d["nome"] for d in alvo) + "."


@app.route("/api/falar", methods=["POST"])
@exige_login
def rota_falar():
    texto = str((request.get_json(silent=True) or {}).get("texto", ""))[:300]
    aparelhos = listar_dispositivos_salvos()
    erro_ia = ""
    if texto.strip() and ia_configurada() and chat_liberado(request.usuario):
        # com IA ligada, ela entende o pedido (bem melhor que as palavras-chave)
        try:
            resposta, acoes = conversar_ia([{"role": "user", "content": texto}], request.usuario)
            return jsonify({"entendeu": True, "ok": all(a["ok"] for a in acoes), "resposta": resposta,
                            "acoes": acoes, "ia": True})
        except ErroIA as erro:
            erro_ia = str(erro)
    passos, cena, resposta = entender_comando(texto, aparelhos, listar_cenas_salvas())
    if erro_ia and passos is None and cena is None:
        resposta = f"{resposta} (A IA não respondeu: {erro_ia})"
    if passos is None and cena is None:
        return jsonify({"entendeu": False, "resposta": resposta})
    if cena is not None:
        if not iniciar_cena(cena, "voz", request.usuario):
            return jsonify({"entendeu": True, "ok": False, "resposta": f"A cena \"{cena['nome']}\" já está rodando."})
        return jsonify({"entendeu": True, "ok": True, "resposta": resposta})
    erros = []
    for passo in passos:
        ok, _desc, erro, _codigo = executar_passo(passo, aparelhos, "voz", request.usuario)
        if not ok:
            nome = next((d["nome"] for d in aparelhos if d["id"] == passo["dispositivo_id"]), "?")
            erros.append(f"{nome}: {erro}")
    if erros:
        return jsonify({"entendeu": True, "ok": False, "resposta": "Não consegui em " + "; ".join(erros)})
    return jsonify({"entendeu": True, "ok": True, "resposta": resposta})


# ---------- Adicionar um servidor novo à casa com um código de 6 números ----------
codigos_pareamento = {}  # codigo -> {"expira", "tentativas"}
tentativas_pareamento = {"n": 0, "desde": 0.0}


def _chaves_do_codigo(codigo, sal):
    dk = hashlib.pbkdf2_hmac("sha256", codigo.encode(), sal, 150000, dklen=64)
    return dk[:32], dk[32:]


def _cifrar_com(chaves, dados):
    k_cifra, k_mac = chaves
    nonce = secrets.token_bytes(16)
    fluxo = b"".join(hmac.new(k_cifra, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                     for i in range((len(dados) + 31) // 32))[:len(dados)]
    corpo = nonce + _xor(dados, fluxo)
    return hmac.new(k_mac, corpo, hashlib.sha256).digest() + corpo


def _decifrar_com(chaves, pacote):
    k_cifra, k_mac = chaves
    marca, corpo = pacote[:32], pacote[32:]
    if len(pacote) < 49 or not hmac.compare_digest(marca, hmac.new(k_mac, corpo, hashlib.sha256).digest()):
        raise ValueError("código errado")
    nonce, cifrado = corpo[:16], corpo[16:]
    fluxo = b"".join(hmac.new(k_cifra, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                     for i in range((len(cifrado) + 31) // 32))[:len(cifrado)]
    return _xor(cifrado, fluxo)


@app.route("/api/pareamento/codigo", methods=["POST"])
@exige_admin
def gerar_codigo_pareamento():
    agora = time.time()
    for c in [c for c, v in codigos_pareamento.items() if v["expira"] < agora]:
        codigos_pareamento.pop(c, None)
    codigo = f"{secrets.randbelow(1000000):06d}"
    codigos_pareamento[codigo] = {"expira": agora + 600, "tentativas": 0}
    registrar("site", request.usuario, "Gerou um código para adicionar servidor", True)
    return jsonify({"codigo": codigo, "endereco": f"{ip_da_rede()}:{PORTA}", "expira_em": 600})


@app.route("/api/pareamento/trocar", methods=["POST"])
def trocar_pareamento():
    """O servidor novo prova que tem o código e recebe a chave da casa, cifrada com o próprio código."""
    agora = time.time()
    if agora - tentativas_pareamento["desde"] > 600:
        tentativas_pareamento.update(n=0, desde=agora)
    if tentativas_pareamento["n"] >= 10:
        return jsonify({"erro": "Muitas tentativas. Gere um código novo daqui a 10 minutos."}), 429
    dados = request.get_json(silent=True) or {}
    try:
        sal = base64.b64decode(str(dados.get("sal", "")))
        prova = base64.b64decode(str(dados.get("prova", "")))
    except ValueError:
        return jsonify({"erro": "pedido inválido"}), 400
    if len(sal) != 16:
        return jsonify({"erro": "pedido inválido"}), 400
    for codigo, v in list(codigos_pareamento.items()):
        if v["expira"] < agora:
            codigos_pareamento.pop(codigo, None)
            continue
        chaves = _chaves_do_codigo(codigo, sal)
        try:
            if _decifrar_com(chaves, prova) != b"casa-conectada-pareamento":
                continue
        except ValueError:
            continue
        codigos_pareamento.pop(codigo, None)  # cada código vale uma vez
        cfg = config_atualiza()
        pacote = json.dumps({"segredo": _segredo, "nome": platform.node(),
                             "hub": cfg["hub"], "publica": cfg["publica"]}).encode()
        notificar(f"Um servidor novo ({request.remote_addr}) entrou na casa com o código.", "servidor", "admin", "servidores")
        registrar("rede", request.remote_addr, "Servidor novo entrou na casa", True)
        return jsonify({"chave": base64.b64encode(_cifrar_com(chaves, pacote)).decode()})
    tentativas_pareamento["n"] += 1
    return jsonify({"erro": "Código errado ou vencido. Gere um novo no servidor da casa."}), 403


@app.route("/api/pareamento/entrar", methods=["POST"])
@exige_admin
def entrar_numa_casa():
    """Roda no servidor NOVO: usa o código pra pegar a chave da casa e religa já fazendo parte dela."""
    dados = request.get_json(silent=True) or {}
    codigo = re.sub(r"\D", "", str(dados.get("codigo", "")))
    endereco = str(dados.get("endereco", "")).strip().replace("http://", "").rstrip("/")
    if len(codigo) != 6:
        return jsonify({"erro": "O código tem 6 números."}), 400
    if endereco and ":" not in endereco:
        endereco += f":{PORTA}"
    candidatos = [f"http://{endereco}"] if endereco else []
    if not candidatos:
        achado = achar_hub() or achar_principal()
        if not achado:
            return jsonify({"erro": "Não achei o servidor da casa na rede. Digite o endereço que aparece junto do código."}), 404
        candidatos = [achado]
    sal = secrets.token_bytes(16)
    chaves = _chaves_do_codigo(codigo, sal)
    prova = _cifrar_com(chaves, b"casa-conectada-pareamento")
    corpo = json.dumps({"sal": base64.b64encode(sal).decode(), "prova": base64.b64encode(prova).decode()}).encode()
    try:
        pedido = urllib.request.Request(candidatos[0] + "/api/pareamento/trocar", data=corpo, method="POST",
                                        headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=20) as r:
            resposta = json.loads(r.read(64 * 1024).decode())
    except urllib.error.HTTPError as erro:
        try:
            msg = json.loads(erro.read().decode()).get("erro")
        except (ValueError, OSError):
            msg = ""
        return jsonify({"erro": msg or f"O servidor da casa recusou ({erro.code})."}), 400
    except (OSError, ValueError):
        return jsonify({"erro": "Não consegui falar com o servidor da casa nesse endereço."}), 502
    try:
        casa = json.loads(_decifrar_com(chaves, base64.b64decode(resposta["chave"])).decode())
    except (ValueError, KeyError):
        return jsonify({"erro": "A resposta do servidor da casa veio estranha. Tente de novo."}), 502
    segredo = str(casa.get("segredo", "")).strip()
    if len(segredo) < 16:
        return jsonify({"erro": "Chave inválida."}), 502
    if segredo != _segredo:
        ARQ_SEGREDO.write_text(segredo, encoding="utf-8")
    cfg = config_atualiza()
    cfg.update(publica=False, hub=False, origem="", hub_url="", auto=True, modo="receber")
    salvar_json(ARQ_CONFIG_ATUALIZA, cfg)
    registrar("site", request.usuario, f"Entrou na casa de {casa.get('nome') or candidatos[0]}", True)
    reiniciar_servidor()
    return jsonify({"ok": True, "mensagem": f"Pronto! Este servidor entrou na casa ({casa.get('nome') or 'servidor da casa'}). "
                                           "Ele vai religar e começar a sincronizar. Depois entre de novo com o login da casa."})


# ---------- Rotinas quando alguém chega ou sai ----------
QUANDO_ROTINA = {"chegou": "Quando chegar em casa", "saiu": "Quando sair de casa",
                 "primeiro_chegou": "Quando o primeiro chegar (casa vazia)", "todos_sairam": "Quando o último sair"}
estado_presenca = {"antes": None}


def pessoas_em_casa():
    """usuario -> {nome, foto_v, visto, em_casa} de quem tem celular marcado."""
    marcados = [p for p in ler_json(ARQ_PRESENCA, []) if isinstance(p, dict)]
    usuarios = ler_usuarios()
    agora = time.time()
    with trava_rede:
        vistos = dict(estado_rede["vistos"])
    pessoas = {}
    for p in marcados:
        u = p.get("usuario")
        if u not in usuarios:
            continue
        atual = pessoas.setdefault(u, {"usuario": u, "nome": usuarios[u].get("nome") or u,
                                       "foto_v": usuarios[u].get("foto_v", 0), "visto": 0})
        atual["visto"] = max(atual["visto"], vistos.get(p.get("mac"), 0))
    for pessoa in pessoas.values():
        pessoa["em_casa"] = agora - pessoa["visto"] < 10 * 60
    return pessoas


def disparar_rotina(rotina, quando, nome):
    texto = {"chegou": f"{nome} chegou em casa", "saiu": f"{nome} saiu de casa",
             "primeiro_chegou": f"{nome} chegou (a casa estava vazia)", "todos_sairam": "Todo mundo saiu de casa"}[quando]
    cena = achar_cena(rotina.get("cena_id")) if rotina.get("cena_id") else None
    if cena:
        iniciar_cena(cena, "rotina", "rotina")
        texto += f" · rodei a cena \"{cena['nome']}\""
    if rotina.get("avisar", True) or cena:
        notificar(texto + ".", "presenca", rotina.get("para") or "todos", "")
    registrar("rotina", "rotina", f"Rotina \"{rotina.get('nome', '')}\": {texto}", True)


def checar_rotinas():
    pessoas = pessoas_em_casa()
    agora_em_casa = {u for u, p in pessoas.items() if p["em_casa"]}
    antes = estado_presenca["antes"]
    estado_presenca["antes"] = agora_em_casa
    if antes is None or not pessoas:
        return  # primeira olhada depois de ligar: só aprende quem está
    chegaram = agora_em_casa - antes
    sairam = (antes - agora_em_casa) & set(pessoas)
    if (not chegaram and not sairam) or principal_cuida_dos_horarios():
        return
    eventos = [("chegou", u) for u in chegaram] + [("saiu", u) for u in sairam]
    if chegaram and not antes:
        eventos.append(("primeiro_chegou", sorted(chegaram)[0]))
    if sairam and not agora_em_casa:
        eventos.append(("todos_sairam", ""))
    rotinas = [r for r in ler_json(ARQ_ROTINAS, []) if isinstance(r, dict) and r.get("ativa", True)]
    for quando, u in eventos:
        for r in rotinas:
            if r.get("quando") != quando:
                continue
            if quando in ("chegou", "saiu") and r.get("pessoa") and r["pessoa"] != u:
                continue
            try:
                disparar_rotina(r, quando, pessoas[u]["nome"] if u else "")
            except Exception as erro:
                print("Rotina:", erro)


@app.route("/api/rotinas")
@exige_admin
def listar_rotinas():
    return jsonify({"itens": [r for r in ler_json(ARQ_ROTINAS, []) if isinstance(r, dict)], "quando": QUANDO_ROTINA})


@app.route("/api/rotinas", methods=["POST"])
@exige_admin
def salvar_rotina():
    d = request.get_json(silent=True) or {}
    quando = str(d.get("quando", ""))
    if quando not in QUANDO_ROTINA:
        return jsonify({"erro": "Escolha quando a rotina acontece."}), 400
    pessoa = str(d.get("pessoa", "")).strip().lower() if quando in ("chegou", "saiu") else ""
    if pessoa and pessoa not in ler_usuarios():
        return jsonify({"erro": "Pessoa não encontrada."}), 404
    cena_id = str(d.get("cena_id", "")).strip()
    if cena_id and not achar_cena(cena_id):
        return jsonify({"erro": "Cena não encontrada."}), 404
    avisar = bool(d.get("avisar", True))
    if not cena_id and not avisar:
        return jsonify({"erro": "A rotina precisa rodar uma cena ou avisar."}), 400
    with trava_arquivos:
        lista = [r for r in ler_json(ARQ_ROTINAS, []) if isinstance(r, dict)]
        id_r = str(d.get("id", ""))
        if not any(r.get("id") == id_r for r in lista):
            id_r = secrets.token_hex(5)
        nova = {"id": id_r, "nome": str(d.get("nome", "")).strip()[:60] or QUANDO_ROTINA[quando],
                "quando": quando, "pessoa": pessoa, "cena_id": cena_id, "avisar": avisar,
                "para": "todos", "ativa": bool(d.get("ativa", True))}
        lista = [nova if r.get("id") == id_r else r for r in lista]
        if nova not in lista:
            lista.append(nova)
        salvar_json(ARQ_ROTINAS, lista)
    return jsonify({"ok": True, "id": id_r})


@app.route("/api/rotinas/<id_r>", methods=["DELETE"])
@exige_admin
def apagar_rotina(id_r):
    with trava_arquivos:
        lista = [r for r in ler_json(ARQ_ROTINAS, []) if isinstance(r, dict) and r.get("id") != id_r]
        salvar_json(ARQ_ROTINAS, lista)
    return jsonify({"ok": True})


# ---------- Backup automático dos dados da casa ----------
PASTA_BACKUPS = PASTA_DADOS / "backups"
FORA_DO_BACKUP = {"segredo.key", "chave_anthropic.txt", "chave_gemini.txt", "telegram.json", "atalhos.json", "email.json", "atualizacao.json", "tunel.json"}
NOME_BACKUP_RE = re.compile(r"^casa-[0-9_-]+(-[a-z-]+)?\.zip$")
serializador_backup = URLSafeTimedSerializer(_segredo, salt="casa-backup")
TIPO_BACKUP_RE = re.compile(r"^casa-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:-([a-z-]+))?$")


def tipo_backup(nome):
    achado = TIPO_BACKUP_RE.match(Path(nome).stem)
    return (achado.group(1) or "") if achado else "?"


def fazer_backup(motivo=""):
    PASTA_BACKUPS.mkdir(parents=True, exist_ok=True)
    nome = datetime.now().strftime("casa-%Y-%m-%d_%H-%M-%S") + (f"-{motivo}" if motivo else "") + ".zip"
    destino = PASTA_BACKUPS / nome
    temp = destino.with_suffix(".tmp")
    with trava_arquivos, zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(PASTA_DADOS.glob("*.json")):
            if p.name not in FORA_DO_BACKUP:
                z.write(p, p.name)
        for pasta in (PASTA_CAPAS, PASTA_FOTOS):
            if pasta.is_dir():
                for f in pasta.iterdir():
                    if f.is_file():
                        z.write(f, f"{pasta.name}/{f.name}")
    os.replace(temp, destino)
    copiar_backup_pra_nuvem(destino)
    # guarda os 14 diários mais novos e os 5 mais novos de cada outro tipo
    grupos = {}
    for p in sorted(PASTA_BACKUPS.glob("casa-*.zip"), reverse=True):
        grupos.setdefault(tipo_backup(p.name), []).append(p)
    for tipo, arquivos in grupos.items():
        for velho in arquivos[14 if tipo == "" else 5:]:
            try:
                velho.unlink()
            except OSError:
                pass
    return nome


ARQ_BACKUP_NUVEM = PASTA_DADOS / "backup_nuvem.json"


def pasta_onedrive():
    for p in (os.environ.get("OneDrive"), os.environ.get("OneDriveConsumer"), str(Path.home() / "OneDrive")):
        if p and Path(p).is_dir():
            return Path(p)
    return None


def config_backup_nuvem():
    cfg = ler_json(ARQ_BACKUP_NUVEM, {})
    od = pasta_onedrive()
    return {"ligado": bool(cfg.get("ligado", True)) and od is not None, "tem_onedrive": od is not None,
            "pasta": str(od / "Casa Conectada - backups") if od else "", "ultimo": cfg.get("ultimo", ""),
            "erro": cfg.get("erro", "")}


def copiar_backup_pra_nuvem(arquivo):
    """Guarda uma cópia no OneDrive (que sobe pra nuvem sozinho): se o PC der problema, os dados da casa não se perdem.
    Chaves e tokens nunca entram no backup (e as senhas dos logins ficam só embaralhadas, nunca em texto)."""
    cfg = config_backup_nuvem()
    if not cfg["ligado"]:
        return
    salvo = ler_json(ARQ_BACKUP_NUVEM, {})
    try:
        pasta = Path(cfg["pasta"])
        pasta.mkdir(exist_ok=True)
        shutil.copy2(arquivo, pasta / Path(arquivo).name)
        for velho in sorted(pasta.glob("casa-*.zip"), reverse=True)[7:]:  # 7 cópias na nuvem bastam
            velho.unlink()
        salvo.update(ultimo=Path(arquivo).name, erro="")
    except OSError as erro:
        salvo["erro"] = str(erro)[:200]
    salvar_json(ARQ_BACKUP_NUVEM, salvo)


@app.route("/api/backups/nuvem", methods=["GET", "POST"])
@exige_admin
def rota_backup_nuvem():
    if request.method == "POST":
        salvo = ler_json(ARQ_BACKUP_NUVEM, {})
        salvo["ligado"] = bool((request.get_json(silent=True) or {}).get("ligado"))
        salvar_json(ARQ_BACKUP_NUVEM, salvo)
    return jsonify(config_backup_nuvem())


def lista_backups():
    itens = []
    for p in sorted(PASTA_BACKUPS.glob("casa-*.zip"), reverse=True) if PASTA_BACKUPS.is_dir() else []:
        try:
            info = p.stat()
        except OSError:
            continue
        itens.append({"nome": p.name, "tamanho": info.st_size, "quando": int(info.st_mtime), "tipo": tipo_backup(p.name)})
    return itens


def laco_backup():
    time.sleep(120)
    while True:
        try:
            diarios = [b for b in lista_backups() if tipo_backup(b["nome"]) == ""]
            if not diarios or time.time() - diarios[0]["quando"] > 20 * 3600:
                fazer_backup()
        except Exception as erro:
            print("Backup:", erro)
        time.sleep(3600)


def restaurar_backup(nome):
    arquivo = PASTA_BACKUPS / nome
    fazer_backup("antes-de-restaurar")
    agora = time.time()
    sincronizadas = {a.name for a in LISTAS_SYNC}
    with trava_arquivos, zipfile.ZipFile(arquivo) as z:
        for info in z.infolist():
            n = info.filename
            if "/" in n:
                pasta, resto = n.split("/", 1)
                if pasta not in (PASTA_CAPAS.name, PASTA_FOTOS.name) or not resto or Path(resto).name != resto:
                    continue
                destino = PASTA_DADOS / pasta / resto
                dados = z.read(info)
            else:
                if not n.endswith(".json") or n in FORA_DO_BACKUP or Path(n).name != n:
                    continue
                destino = PASTA_DADOS / n
                obj = json.loads(z.read(info).decode("utf-8"))
                # a cópia restaurada tem que vencer a sincronização com os outros servidores
                if n in sincronizadas and isinstance(obj, list):
                    for item in obj:
                        if isinstance(item, dict):
                            item["atualizado"] = agora
                elif n == ARQ_USUARIOS.name and isinstance(obj, dict):
                    for u in obj.values():
                        if isinstance(u, dict):
                            u["atualizado"] = agora
                elif n in (ARQ_APAGADOS.name, ARQ_APAGADOS_LISTAS.name):
                    obj = {}
                dados = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
            destino.parent.mkdir(parents=True, exist_ok=True)
            temp = destino.with_name(destino.name + ".tmp")
            temp.write_bytes(dados)
            os.replace(temp, destino)


@app.route("/api/backups")
@exige_admin
def rota_lista_backups():
    return jsonify({"itens": lista_backups()})


@app.route("/api/backups", methods=["POST"])
@exige_admin
def rota_fazer_backup():
    nome = fazer_backup("manual")
    registrar("site", request.usuario, "Fez um backup", True)
    return jsonify({"ok": True, "nome": nome})


@app.route("/api/backups/link")
@exige_admin
def rota_link_backup():
    nome = request.args.get("nome", "")
    if not NOME_BACKUP_RE.match(nome) or not (PASTA_BACKUPS / nome).is_file():
        return jsonify({"erro": "backup não encontrado"}), 404
    return jsonify({"url": "/baixar-backup/" + serializador_backup.dumps({"n": nome})})


@app.route("/baixar-backup/<token>")
def baixar_backup(token):
    try:
        nome = serializador_backup.loads(token, max_age=60).get("n", "")
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    if not NOME_BACKUP_RE.match(nome) or not (PASTA_BACKUPS / nome).is_file():
        return jsonify({"erro": "backup não encontrado"}), 404
    return send_file(PASTA_BACKUPS / nome, as_attachment=True, download_name=nome)


@app.route("/api/backups/restaurar", methods=["POST"])
@exige_admin
def rota_restaurar_backup():
    nome = str((request.get_json(silent=True) or {}).get("nome", ""))
    if not NOME_BACKUP_RE.match(nome) or not (PASTA_BACKUPS / nome).is_file():
        return jsonify({"erro": "backup não encontrado"}), 404
    try:
        restaurar_backup(nome)
    except (OSError, ValueError, zipfile.BadZipFile) as erro:
        return jsonify({"erro": f"Não consegui restaurar: {erro}"}), 500
    registrar("site", request.usuario, f"Restaurou o backup {nome}", True)
    notificar(f"{request.usuario} restaurou o backup de {nome[5:21].replace('_', ' ')}.", "servidor", "admin", "backup")
    reiniciar_servidor()
    return jsonify({"ok": True})


# ---------- Alertas dos servidores ----------
LIMITE_TEMPERATURA = 88
LIMITE_DISCO_GB = 5
alertas_enviados = {}
estado_alerta_hub = {"avisado": False}


def alertar(chave, texto, intervalo=6 * 3600):
    if time.time() - alertas_enviados.get(chave, 0) < intervalo:
        return
    alertas_enviados[chave] = time.time()
    notificar(texto, "alerta", "admin", "servidores")


def checar_alertas():
    info = info_deste_pc()
    nome = info.get("nome") or "Este servidor"
    nomes_temp = {"cpu": "o processador", "gpu": "a placa de vídeo", "placa": "a placa-mãe"}
    for qual, valor in (info.get("temperaturas") or {}).items():
        if valor and valor >= LIMITE_TEMPERATURA:
            alertar(f"temp-{qual}", f"🔥 {nome}: {nomes_temp.get(qual, qual)} está a {round(valor)} °C.")
    livre, total = info.get("disco_livre_gb"), info.get("disco_total_gb")
    if livre is not None and total and (livre < LIMITE_DISCO_GB or livre / total < 0.05):
        alertar("disco", f"💽 {nome}: o disco está quase cheio ({livre} GB livres).", 24 * 3600)
    if info.get("bateria") is not None and info.get("carregando") is False:
        alertar("tomada", f"🔌 {nome} está na bateria ({info['bateria']}%). Acabou a energia ou o carregador soltou?", 2 * 3600)
        if info["bateria"] <= 15:
            alertar("bateria", f"🪫 {nome}: bateria em {info['bateria']}%, vai desligar logo.", 3600)
    cfg = config_atualiza()
    if not cfg["hub"] and estado_sync.get("ok_em"):
        sumido = time.time() - estado_sync["ok_em"]
        if sumido > 10 * 60 and not estado_alerta_hub["avisado"]:
            estado_alerta_hub["avisado"] = True
            notificar("⚠️ O servidor principal da casa não responde há mais de 10 minutos.", "alerta", "admin", "servidores")
        elif sumido < 120 and estado_alerta_hub["avisado"]:
            estado_alerta_hub["avisado"] = False
            notificar("✅ O servidor principal da casa voltou.", "servidor", "admin", "servidores")


def laco_alertas():
    time.sleep(90)
    while True:
        try:
            checar_alertas()
        except Exception as erro:
            print("Alertas:", erro)
        time.sleep(120)


# ---------- Velocidade da internet ----------
URL_BAIXAR_TESTE = "https://speed.cloudflare.com/__down?bytes="
URL_SUBIR_TESTE = "https://speed.cloudflare.com/__up"
estado_internet = {"testando": False, "erro": ""}
INTERVALO_TESTE_INTERNET = 6 * 3600


def _ping_internet():
    conexao = http.client.HTTPSConnection("speed.cloudflare.com", timeout=6)
    tempos = []
    try:
        for _ in range(5):
            inicio = time.perf_counter()
            conexao.request("GET", "/__down?bytes=0", headers={"User-Agent": "CasaConectada"})
            conexao.getresponse().read()
            tempos.append((time.perf_counter() - inicio) * 1000)
    finally:
        conexao.close()
    return round(min(tempos[1:] or tempos))


def _medir(trabalho, linhas, segundos):
    contador = [0]
    trava = threading.Lock()
    fim = time.time() + segundos
    aquecer = time.time() + 1.5
    marca = {}

    def somar(n):
        with trava:
            contador[0] += n
            if time.time() >= aquecer and "t" not in marca:
                marca.update(t=time.time(), b=contador[0])

    linhas_t = [threading.Thread(target=trabalho, args=(fim, somar), daemon=True) for _ in range(linhas)]
    for t in linhas_t:
        t.start()
    for t in linhas_t:
        t.join(segundos + 15)
    if "t" not in marca:
        return 0.0
    duracao = max(0.3, min(time.time(), fim) - marca["t"])
    return round((contador[0] - marca["b"]) * 8 / duracao / 1e6, 1)


def _baixar(fim, somar):
    while time.time() < fim:
        try:
            pedido = urllib.request.Request(URL_BAIXAR_TESTE + "25000000", headers={"User-Agent": "CasaConectada"})
            with urllib.request.urlopen(pedido, timeout=10) as r:
                while time.time() < fim:
                    pedaco = r.read(65536)
                    if not pedaco:
                        break
                    somar(len(pedaco))
        except OSError:
            return


def _subir(fim, somar):
    bloco = os.urandom(2 * 1024 * 1024)
    while time.time() < fim:
        try:
            pedido = urllib.request.Request(URL_SUBIR_TESTE, data=bloco, method="POST",
                                            headers={"User-Agent": "CasaConectada", "Content-Type": "application/octet-stream"})
            with urllib.request.urlopen(pedido, timeout=15) as r:
                r.read()
            somar(len(bloco))
        except OSError:
            return


def testar_internet(quem="automático"):
    if estado_internet["testando"]:
        return None
    estado_internet.update(testando=True, erro="")
    try:
        ping = _ping_internet()
        baixa = _medir(_baixar, 4, 8)
        sobe = _medir(_subir, 3, 7)
        item = {"id": secrets.token_hex(5), "t": time.time(), "baixa": baixa, "sobe": sobe, "ping": ping,
                "servidor": platform.node(), "quem": quem}
        with trava_arquivos:
            lista = [i for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict)]
            lista.append(item)
            lista.sort(key=lambda i: i.get("t", 0))
            salvar_json(ARQ_INTERNET, lista[-200:])
        checar_internet_lenta(item)
        return item
    except (OSError, ValueError, http.client.HTTPException) as erro:
        estado_internet["erro"] = ("O servidor não conseguiu um certificado seguro (Windows antigo?)"
                                   if "CERTIFICATE" in str(erro).upper() else f"Não consegui medir: {erro}")
        return None
    finally:
        estado_internet["testando"] = False


def laco_internet():
    time.sleep(300)
    while True:
        try:
            ultimos = [i.get("t", 0) for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict)]
            if not principal_cuida_dos_horarios() and time.time() - max(ultimos or [0]) > INTERVALO_TESTE_INTERNET:
                testar_internet()
        except Exception as erro:
            print("Internet:", erro)
        time.sleep(600)


@app.route("/api/internet")
@exige_login
def rota_internet():
    itens = sorted([i for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict)], key=lambda i: i.get("t", 0))
    return jsonify({"itens": itens[-120:], "testando": estado_internet["testando"], "erro": estado_internet["erro"],
                    "intervalo_h": INTERVALO_TESTE_INTERNET // 3600})


@app.route("/api/internet/testar", methods=["POST"])
@exige_admin
def rota_testar_internet():
    if estado_internet["testando"]:
        return jsonify({"ok": True, "ja": True})
    threading.Thread(target=testar_internet, args=(request.usuario,), daemon=True).start()
    return jsonify({"ok": True})


# ---------- Acesso de fora de casa (túnel do Cloudflare) ----------
ARQ_TUNEL = PASTA_DADOS / "tunel.json"
estado_tunel = {"proc": None, "url": "", "erro": "", "pid_externo": None}
trava_tunel = threading.Lock()


def achar_cloudflared():
    for p in (PASTA_DADOS / "cloudflared.exe", PASTA_APP / "cloudflared.exe", PASTA_DADOS / "cloudflared"):
        if p.is_file():
            return str(p)
    return shutil.which("cloudflared") or ""


def processo_vivo(pid):
    """O programa com esse número ainda está rodando? (sem matar nada)"""
    if not pid:
        return False
    try:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True,
                               timeout=8, creationflags=SEM_JANELA)
            return b"cloudflared" in (r.stdout or b"").lower()  # o Windows responde em outra codificação: compara bytes
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def tunel_rodando():
    if estado_tunel["proc"] and estado_tunel["proc"].poll() is None:
        return True
    return bool(estado_tunel.get("pid_externo") and processo_vivo(estado_tunel["pid_externo"]))


def ligar_tunel():
    with trava_tunel:
        if estado_tunel["proc"] and estado_tunel["proc"].poll() is None:
            return True
        cfg_salvo = ler_json(ARQ_TUNEL, {})
        if cfg_salvo.get("pid") and cfg_salvo.get("url_atual") and processo_vivo(cfg_salvo["pid"]):
            # o túnel continuou rodando quando o servidor religou: reaproveita (o endereço não muda)
            estado_tunel.update(url=cfg_salvo["url_atual"], pid_externo=cfg_salvo["pid"], erro="")
            return True
        exe = achar_cloudflared()
        if not exe:
            estado_tunel["erro"] = "cloudflared.exe não encontrado."
            return False
        cfg_tunel = ler_json(ARQ_TUNEL, {})
        if cfg_tunel.get("token"):  # túnel com nome (endereço fixo, configurado no painel do Cloudflare)
            comando = [exe, "tunnel", "--no-autoupdate", "run", "--token", cfg_tunel["token"]]
        else:
            comando = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORTA}"]
        try:
            proc = subprocess.Popen(comando,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=SEM_JANELA)
        except OSError as erro:
            estado_tunel["erro"] = f"Não consegui abrir o cloudflared: {erro}"
            return False
        estado_tunel.update(proc=proc, url=cfg_tunel.get("endereco_fixo", "") if cfg_tunel.get("token") else "", erro="")

    def ler_saida():
        for linha in proc.stdout:
            achado = re.search(rb"https://[a-z0-9-]+\.trycloudflare\.com", linha)
            if achado and not estado_tunel["url"]:
                estado_tunel["url"] = achado.group().decode()
                cfg_novo = ler_json(ARQ_TUNEL, {})
                cfg_novo.update(url_atual=estado_tunel["url"], pid=proc.pid)
                salvar_json(ARQ_TUNEL, cfg_novo)
                notificar(f"🌍 Acesso de fora ligado: {estado_tunel['url']}", "servidor", "admin", "fora")
        with trava_tunel:
            if estado_tunel["proc"] is proc:
                estado_tunel.update(proc=None, url="")
                if ler_json(ARQ_TUNEL, {}).get("ligado"):
                    estado_tunel["erro"] = "O túnel parou. Tente ligar de novo."
    threading.Thread(target=ler_saida, daemon=True).start()
    return True


def desligar_tunel():
    with trava_tunel:
        proc = estado_tunel["proc"]
        externo = estado_tunel.get("pid_externo")
        estado_tunel.update(proc=None, url="", erro="", pid_externo=None)
    cfg_t = ler_json(ARQ_TUNEL, {})
    if cfg_t.pop("pid", None) or cfg_t.pop("url_atual", None):
        salvar_json(ARQ_TUNEL, cfg_t)
    if externo and processo_vivo(externo):
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(int(externo)), "/F"], capture_output=True, timeout=10,
                               creationflags=SEM_JANELA)
            else:
                os.kill(int(externo), 15)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if proc:
        try:
            proc.terminate()
        except OSError:
            pass


@app.route("/api/fora")
@exige_admin
def rota_fora():
    ligado = tunel_rodando()
    cfg_tunel = ler_json(ARQ_TUNEL, {})
    return jsonify({"tem_programa": bool(achar_cloudflared()), "ligado": ligado, "url": estado_tunel["url"],
                    "fixo": bool(cfg_tunel.get("token")), "endereco_fixo": cfg_tunel.get("endereco_fixo", ""),
                    "erro": estado_tunel["erro"], "pasta": str(PASTA_DADOS),
                    "por_fora": "Cf-Connecting-Ip" in request.headers})


@app.route("/api/fora", methods=["POST"])
@exige_admin
def rota_fora_ligar():
    ligar = bool((request.get_json(silent=True) or {}).get("ligar"))
    if not ligar and "Cf-Connecting-Ip" in request.headers:
        return jsonify({"erro": "Desligue o acesso de fora estando em casa (senão você se tranca pra fora)."}), 400
    cfg_tunel = ler_json(ARQ_TUNEL, {})
    cfg_tunel["ligado"] = ligar
    salvar_json(ARQ_TUNEL, cfg_tunel)
    if ligar:
        if not ligar_tunel():
            return jsonify({"erro": estado_tunel["erro"]}), 400
    else:
        desligar_tunel()
    registrar("site", request.usuario, "Ligou o acesso de fora" if ligar else "Desligou o acesso de fora", True)
    return jsonify({"ok": True})


@app.route("/api/fora/fixo", methods=["POST"])
@exige_admin
def rota_fora_fixo():
    """Endereço fixo: token de um túnel com nome criado no painel do Cloudflare (precisa de um domínio)."""
    if "Cf-Connecting-Ip" in request.headers:
        return jsonify({"erro": "Mude isso estando em casa."}), 400
    d = request.get_json(silent=True) or {}
    pedacos = str(d.get("token", "")).replace("--token", " ").split()
    token = max(pedacos, key=len) if pedacos else ""  # aceita o comando inteiro que o Cloudflare mostra
    endereco = str(d.get("endereco", "")).strip().rstrip("/")
    cfg_tunel = ler_json(ARQ_TUNEL, {})
    if token:
        if not re.match(r"^[A-Za-z0-9=_+/-]{60,600}$", token):
            return jsonify({"erro": "Esse token não parece certo. Copie só o texto grande depois de --token."}), 400
        if endereco and not endereco.startswith("https://"):
            endereco = "https://" + endereco
        cfg_tunel.update(token=token, endereco_fixo=endereco)
    else:
        cfg_tunel.pop("token", None)
        cfg_tunel.pop("endereco_fixo", None)
    salvar_json(ARQ_TUNEL, cfg_tunel)
    desligar_tunel()
    if cfg_tunel.get("ligado"):
        ligar_tunel()
    return jsonify({"ok": True})


# ---------- Bloqueador de anúncios (DNS da casa) ----------
ARQ_BLOQUEADOR = PASTA_DADOS / "bloqueador.json"
ARQ_LISTA_ANUNCIOS = PASTA_DADOS / "lista_anuncios.txt"
URL_LISTA_ANUNCIOS = "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts"
PORTA_DNS = int(os.environ.get("PORTA_DNS", "53"))
DNS_DE_FORA = [("1.1.1.1", 53), ("8.8.8.8", 53)]
estado_dns = {"rodando": False, "erro": "", "consultas": 0, "bloqueadas": 0, "top": {}, "dominios": set(),
              "liberados": set(), "lista_em": 0, "socks": [], "desde": 0}
trava_dns = threading.Lock()


def config_bloqueador():
    cfg = {"ligado": False, "liberados": [], "extras": []}
    cfg.update(ler_json(ARQ_BLOQUEADOR, {}))
    return cfg


def carregar_lista_anuncios(baixar=False):
    velha = not ARQ_LISTA_ANUNCIOS.exists() or time.time() - ARQ_LISTA_ANUNCIOS.stat().st_mtime > 7 * 86400
    if baixar or velha:
        try:
            pedido = urllib.request.Request(URL_LISTA_ANUNCIOS, headers={"User-Agent": "CasaConectada"})
            with urllib.request.urlopen(pedido, timeout=60) as r:
                dados = r.read(40 * 1024 * 1024)
            temp = ARQ_LISTA_ANUNCIOS.with_suffix(".tmp")
            temp.write_bytes(dados)
            os.replace(temp, ARQ_LISTA_ANUNCIOS)
        except OSError as erro:
            if not ARQ_LISTA_ANUNCIOS.exists():
                estado_dns["erro"] = f"Não consegui baixar a lista de anúncios: {erro}"
                return 0
    dominios = set()
    for linha in ARQ_LISTA_ANUNCIOS.read_text(encoding="utf-8", errors="ignore").splitlines():
        partes = linha.split("#", 1)[0].split()
        if len(partes) >= 2 and partes[0] in ("0.0.0.0", "127.0.0.1") and "." in partes[1]:
            d = partes[1].lower().rstrip(".")
            if d not in ("localhost", "localhost.localdomain", "0.0.0.0", "broadcasthost"):
                dominios.add(d)
    cfg = config_bloqueador()
    dominios.update(str(d).lower() for d in cfg["extras"])
    estado_dns.update(dominios=dominios, liberados={str(d).lower() for d in cfg["liberados"]},
                      lista_em=ARQ_LISTA_ANUNCIOS.stat().st_mtime)
    return len(dominios)


def dominio_bloqueado(nome):
    partes = nome.split(".")
    sufixos = [".".join(partes[i:]) for i in range(len(partes) - 1)]
    if any(s in estado_dns["liberados"] for s in sufixos):
        return False
    return any(s in estado_dns["dominios"] for s in sufixos)


def _ler_pergunta(pacote):
    """Devolve (nome, tipo, fim_da_pergunta) de uma consulta DNS simples, ou (None, 0, 0)."""
    if len(pacote) < 17 or pacote[4:6] != b"\x00\x01":
        return None, 0, 0
    i, partes = 12, []
    while i < len(pacote):
        n = pacote[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 or i + 1 + n > len(pacote):
            return None, 0, 0
        partes.append(pacote[i + 1:i + 1 + n].decode("ascii", "ignore"))
        i += 1 + n
    if i + 4 > len(pacote):
        return None, 0, 0
    return ".".join(partes).lower(), struct.unpack(">H", pacote[i:i + 2])[0], i + 4


def _resposta_bloqueada(pacote, tipo, fim):
    respostas = 1 if tipo in (1, 28) else 0
    cab = pacote[:2] + bytes([0x81 | (pacote[2] & 0x01), 0x80]) + b"\x00\x01" + struct.pack(">H", respostas) + b"\x00\x00\x00\x00"
    corpo = pacote[12:fim]
    if tipo == 1:
        corpo += b"\xc0\x0c\x00\x01\x00\x01" + struct.pack(">I", 300) + b"\x00\x04" + bytes(4)
    elif tipo == 28:
        corpo += b"\xc0\x0c\x00\x1c\x00\x01" + struct.pack(">I", 300) + b"\x00\x10" + bytes(16)
    return cab + corpo


def _perguntar_fora(pacote):
    for servidor in DNS_DE_FORA:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2.5)
            try:
                s.sendto(pacote, servidor)
                return s.recv(4096)
            except OSError:
                continue
    return None


def _receber_tudo(conexao, n):
    dados = b""
    while len(dados) < n:
        pedaco = conexao.recv(n - len(dados))
        if not pedaco:
            raise OSError("fechou")
        dados += pedaco
    return dados


def _perguntar_fora_tcp(pacote):
    for servidor in DNS_DE_FORA:
        try:
            with socket.create_connection(servidor, timeout=4) as c:
                c.sendall(struct.pack(">H", len(pacote)) + pacote)
                return _receber_tudo(c, struct.unpack(">H", _receber_tudo(c, 2))[0])
        except OSError:
            continue
    return None


def _responder_dns(pacote, tcp=False):
    nome, tipo, fim = _ler_pergunta(pacote)
    estado_dns["consultas"] += 1
    if nome and dominio_bloqueado(nome):
        with trava_dns:
            estado_dns["bloqueadas"] += 1
            top = estado_dns["top"]
            top[nome] = top.get(nome, 0) + 1
            if len(top) > 4000:
                estado_dns["top"] = dict(sorted(top.items(), key=lambda x: -x[1])[:800])
        return _resposta_bloqueada(pacote, tipo, fim)
    return _perguntar_fora_tcp(pacote) if tcp else _perguntar_fora(pacote)


def _laco_dns_udp(sock, pool):
    while estado_dns["rodando"]:
        try:
            pacote, quem = sock.recvfrom(4096)
        except OSError:
            if not estado_dns["rodando"]:
                break
            continue

        def atender(pacote=pacote, quem=quem):
            resposta = _responder_dns(pacote)
            if resposta:
                try:
                    sock.sendto(resposta, quem)
                except OSError:
                    pass
        pool.submit(atender)


def _laco_dns_tcp(sock, pool):
    while estado_dns["rodando"]:
        try:
            conexao, _ = sock.accept()
        except OSError:
            if not estado_dns["rodando"]:
                break
            continue

        def atender(conexao=conexao):
            with conexao:
                try:
                    conexao.settimeout(6)
                    pacote = _receber_tudo(conexao, struct.unpack(">H", _receber_tudo(conexao, 2))[0])
                    resposta = _responder_dns(pacote, tcp=True)
                    if resposta:
                        conexao.sendall(struct.pack(">H", len(resposta)) + resposta)
                except OSError:
                    pass
        pool.submit(atender)


def ligar_bloqueador():
    with trava_dns:
        if estado_dns["rodando"]:
            return True
        estado_dns["erro"] = ""
        if not estado_dns["dominios"] and not carregar_lista_anuncios():
            return False
        try:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp.bind(("0.0.0.0", PORTA_DNS))
            tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            tcp.bind(("0.0.0.0", PORTA_DNS))
            tcp.listen(32)
        except OSError as erro:
            estado_dns["erro"] = f"Não consegui usar a porta {PORTA_DNS} ({erro}). Outro programa de DNS está aberto?"
            return False
        pool = ThreadPoolExecutor(max_workers=48)
        estado_dns.update(rodando=True, socks=[udp, tcp], desde=time.time(), consultas=0, bloqueadas=0, top={})
        threading.Thread(target=_laco_dns_udp, args=(udp, pool), daemon=True).start()
        threading.Thread(target=_laco_dns_tcp, args=(tcp, pool), daemon=True).start()
        return True


def desligar_bloqueador():
    with trava_dns:
        estado_dns["rodando"] = False
        for s in estado_dns["socks"]:
            try:
                s.close()
            except OSError:
                pass
        estado_dns["socks"] = []


def laco_lista_anuncios():
    while True:
        time.sleep(24 * 3600)
        if estado_dns["rodando"]:
            try:
                carregar_lista_anuncios()
            except Exception as erro:
                print("Lista de anúncios:", erro)


@app.route("/api/bloqueador")
@exige_admin
def rota_bloqueador():
    cfg = config_bloqueador()
    top = sorted(estado_dns["top"].items(), key=lambda x: -x[1])[:12]
    return jsonify({"ligado": cfg["ligado"], "rodando": estado_dns["rodando"], "erro": estado_dns["erro"],
                    "consultas": estado_dns["consultas"], "bloqueadas": estado_dns["bloqueadas"],
                    "desde": estado_dns["desde"], "top": [{"dominio": d, "vezes": n} for d, n in top],
                    "total_lista": len(estado_dns["dominios"]), "lista_em": estado_dns["lista_em"],
                    "liberados": cfg["liberados"], "ip": ip_da_rede()})


@app.route("/api/bloqueador", methods=["POST"])
@exige_admin
def rota_bloqueador_ligar():
    ligar = bool((request.get_json(silent=True) or {}).get("ligar"))
    cfg = config_bloqueador()
    cfg["ligado"] = ligar
    salvar_json(ARQ_BLOQUEADOR, cfg)
    if ligar:
        if not ligar_bloqueador():
            return jsonify({"erro": estado_dns["erro"]}), 400
    else:
        desligar_bloqueador()
    registrar("site", request.usuario, "Ligou o bloqueador de anúncios" if ligar else "Desligou o bloqueador de anúncios", True)
    return jsonify({"ok": True})


@app.route("/api/bloqueador/liberar", methods=["POST"])
@exige_admin
def rota_bloqueador_liberar():
    d = request.get_json(silent=True) or {}
    dominio = str(d.get("dominio", "")).strip().lower().rstrip(".")
    dominio = re.sub(r"^https?://", "", dominio).split("/")[0]
    if not re.match(r"^[a-z0-9.-]{3,253}$", dominio) or "." not in dominio:
        return jsonify({"erro": "Domínio inválido."}), 400
    cfg = config_bloqueador()
    liberados = [x for x in cfg["liberados"] if x != dominio]
    if d.get("liberar", True):
        liberados.append(dominio)
    cfg["liberados"] = liberados
    salvar_json(ARQ_BLOQUEADOR, cfg)
    estado_dns["liberados"] = set(liberados)
    return jsonify({"ok": True})


@app.route("/api/bloqueador/lista", methods=["POST"])
@exige_admin
def rota_bloqueador_lista():
    total = carregar_lista_anuncios(baixar=True)
    if not total:
        return jsonify({"erro": estado_dns["erro"] or "Não consegui atualizar a lista."}), 502
    return jsonify({"ok": True, "total": total})


# ---------- Nuvem da casa: Jellyfin e backup das fotos do celular ----------
def _jellyfin_em(ip):
    try:
        with urllib.request.urlopen(f"http://{ip}:8096/System/Info/Public", timeout=2) as r:
            info = json.loads(r.read(64 * 1024).decode())
        return {"ip": ip, "url": f"http://{ip}:8096", "nome": info.get("ServerName", ""), "versao": info.get("Version", "")}
    except (OSError, ValueError):
        return None


@app.route("/api/nuvem")
@exige_login
def rota_nuvem():
    ips = [ip_da_rede()]
    ips += [d.get("ip") for d in listar_dispositivos_salvos() if d.get("tipo") in ("servidor", "notebook") and d.get("ip")]
    ips += list(contatos_sync)
    hub = config_atualiza().get("hub_url", "")
    if hub:
        ips.append(hub.replace("http://", "").split(":")[0])
    ips = list(dict.fromkeys(i for i in ips if i))[:8]
    with ThreadPoolExecutor(max_workers=8) as pool:
        achados = [j for j in pool.map(_jellyfin_em, ips) if j]
    return jsonify({"jellyfin": achados})


@app.route("/api/fotos/faltando", methods=["POST"])
@exige_login
def fotos_faltando():
    """Backup do celular: cria 'Fotos do celular/<pessoa>' e diz quais fotos ainda não estão lá."""
    itens = (request.get_json(silent=True) or {}).get("itens") or []
    pasta = PASTA_COMPARTILHADA / "Fotos do celular" / request.usuario
    pasta.mkdir(parents=True, exist_ok=True)
    existentes = set()
    for p in pasta.iterdir():
        try:
            existentes.add((p.name, p.stat().st_size))
        except OSError:
            pass
    faltando = []
    for n, item in enumerate(itens[:5000]):
        if not isinstance(item, dict):
            continue
        nome = secure_filename(str(item.get("nome", "")))
        try:
            tamanho = int(item.get("tamanho", -1))
        except (TypeError, ValueError):
            tamanho = -1
        if nome and (nome, tamanho) not in existentes:
            faltando.append(n)
    return jsonify({"caminho": relativo_a_base(pasta.resolve()), "faltando": faltando})


# ---------- Avisos no celular (ntfy) ----------
SERVIDOR_NTFY = "https://ntfy.sh"
TOPICO_RE = re.compile(r"^casa-[a-z0-9]{20}$")


def _mandar_ntfy(topico, texto, link=""):
    try:
        cabecalhos = {"Title": "Casa Conectada", "Tags": "house", "User-Agent": "CasaConectada"}
        url_fora = estado_tunel.get("url") or ler_json(ARQ_TUNEL, {}).get("endereco_fixo", "")
        if url_fora:
            cabecalhos["Click"] = url_fora
        pedido = urllib.request.Request(f"{SERVIDOR_NTFY}/{topico}", data=str(texto).encode("utf-8"),
                                        method="POST", headers=cabecalhos)
        with urllib.request.urlopen(pedido, timeout=10) as r:
            r.read()
        return True
    except (OSError, ValueError) as erro:
        print("Aviso no celular falhou:", erro)
        return False


def avisar_celulares(texto, para, link="", tipo="info"):
    """Manda o aviso pro app ntfy de cada pessoa que ligou os avisos no celular."""
    alvos = []
    for u, info in ler_usuarios().items():
        topico = info.get("ntfy", "")
        if not TOPICO_RE.match(str(topico)) or info.get("pendente"):
            continue
        if tipo not in ("alerta", "lembrete") and (em_silencio(info) or jogando(u)):  # lembrete a pessoa mesma pediu
            continue
        if para == "todos" or para == u or (para == "admin" and info.get("papel") == "admin"):
            alvos.append(topico)
    for topico in alvos:
        _mandar_ntfy(topico, texto, link)


@app.route("/api/eu/avisos")
@exige_login
def meus_avisos():
    info = ler_usuarios().get(request.usuario, {})
    topico = info.get("ntfy", "")
    return jsonify({"topico": topico, "servidor": SERVIDOR_NTFY, "silencio": info.get("silencio") or None,
                    "link": f"{SERVIDOR_NTFY}/{topico}" if topico else ""})


@app.route("/api/eu/avisos", methods=["POST"])
@exige_login
def ligar_meus_avisos():
    ligar = bool((request.get_json(silent=True) or {}).get("ligar"))
    with trava_arquivos:
        usuarios = ler_usuarios()
        if ligar:
            usuarios[request.usuario]["ntfy"] = "casa-" + "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(20))
        else:
            usuarios[request.usuario].pop("ntfy", None)
        salvar_usuarios(usuarios)
        topico = usuarios[request.usuario].get("ntfy", "")
    return jsonify({"ok": True, "topico": topico})


@app.route("/api/eu/avisos/testar", methods=["POST"])
@exige_login
def testar_meus_avisos():
    topico = ler_usuarios().get(request.usuario, {}).get("ntfy", "")
    if not topico:
        return jsonify({"erro": "Ligue os avisos primeiro."}), 400
    if not _mandar_ntfy(topico, "🔔 Teste: os avisos da casa estão chegando no seu celular!"):
        return jsonify({"erro": "Não consegui mandar. O servidor está com internet?"}), 502
    return jsonify({"ok": True})


# ---------- IP que muda: acha o aparelho pelo MAC ----------
def corrigir_ips(pares):
    """pares: ip -> mac (da varredura). Se um aparelho cadastrado aparece com outro IP, atualiza sozinho."""
    por_mac = {}
    for ip, mac in pares.items():
        por_mac.setdefault(mac.upper(), []).append(ip)
    mudancas = []
    with trava_arquivos:
        lista = [d for d in ler_json(ARQ_DISPOSITIVOS, []) if isinstance(d, dict)]
        usados = {d.get("ip") for d in lista}
        for d in lista:
            mac = str(d.get("mac", "")).upper()
            ips = por_mac.get(mac, [])
            if not mac or len(ips) != 1 or ips[0] == d.get("ip") or ips[0] in usados:
                continue
            if pares.get(d.get("ip"), "").upper() == mac:
                continue  # ainda responde no IP antigo também
            mudancas.append((d, d.get("ip"), ips[0]))
            usados.discard(d.get("ip"))
            usados.add(ips[0])
            d["ip"] = ips[0]
        if mudancas:
            salvar_json(ARQ_DISPOSITIVOS, lista)
    for d, velho, novo in mudancas:
        try:
            fechar_shell(f"{velho}:5555")
        except Exception:
            pass
        cache_apps.pop(d.get("id"), None)
        registrar("rede", "automático", f"{d.get('nome')} mudou de IP: {velho} → {novo}", True)
        notificar(f"📍 {d.get('nome')} mudou de IP ({velho} → {novo}). Já atualizei sozinho.", "servidor", "admin", "dispositivos")
    return mudancas


# ---------- Rede: nomes, fabricantes completos, aparelho novo e histórico ----------
ARQ_FABRICANTES = PASTA_DADOS / "fabricantes.txt"
URL_FABRICANTES = "https://www.wireshark.org/download/automated/data/manuf"
ARQ_REDE_HIST = PASTA_DADOS / "rede_historico.json"  # só deste servidor: quando cada aparelho esteve conectado
_fabricantes = {"tabela": None, "baixando": False}
SUFIXOS_EMPRESA = re.compile(r"[,.]?\s+(co\.?,?\s*ltd\.?|ltd\.?|inc\.?|corp(oration)?\.?|llc|gmbh|limited|s\.?a\.?|"
                             r"technologies|technology|electronics|communications?|international|holding(s)?|"
                             r"mobile|telecom|digital|network(s)?|systems?|company|\(.*?\))\b.*$", re.I)


def _carregar_fabricantes():
    tabela = {}
    try:
        for linha in ARQ_FABRICANTES.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not linha or linha[0] == "#":
                continue
            partes = linha.split("\t")
            prefixo = partes[0].strip().upper()
            if len(prefixo) != 8 or len(partes) < 2:
                continue
            nome = (partes[2] if len(partes) > 2 and partes[2].strip() else partes[1]).strip()
            curto = SUFIXOS_EMPRESA.sub("", nome).strip(" ,.") or nome
            tabela[prefixo] = curto[:40]
    except OSError:
        pass
    _fabricantes["tabela"] = tabela


def _baixar_fabricantes():
    if _fabricantes["baixando"]:
        return
    _fabricantes["baixando"] = True
    try:
        pedido = urllib.request.Request(URL_FABRICANTES, headers={"User-Agent": "CasaConectada"})
        with urllib.request.urlopen(pedido, timeout=60) as r:
            dados = r.read(12 * 1024 * 1024)
        temp = ARQ_FABRICANTES.with_suffix(".tmp")
        temp.write_bytes(dados)
        os.replace(temp, ARQ_FABRICANTES)
        _carregar_fabricantes()
    except OSError as erro:
        print("Lista de fabricantes:", erro)
    finally:
        _fabricantes["baixando"] = False


def fabricante_completo(mac):
    """Primeiro a tabela curta (nomes bonitos); depois a lista oficial completa (baixada uma vez por mês)."""
    curto = fabricante_do_mac(mac)
    if curto:
        return curto
    if _fabricantes["tabela"] is None:
        _carregar_fabricantes()
    velho = not ARQ_FABRICANTES.exists() or time.time() - ARQ_FABRICANTES.stat().st_mtime > 30 * 86400
    if velho and not _fabricantes["baixando"]:
        threading.Thread(target=_baixar_fabricantes, daemon=True).start()
    return _fabricantes["tabela"].get(mac[:8].upper(), "")


def anotar_rede(itens, agora):
    """Guarda o histórico de conexões e avisa quando um aparelho nunca visto entra no Wi-Fi."""
    macs = [i["mac"] for i in itens if i.get("mac")]
    hist = ler_json(ARQ_REDE_HIST, {})
    for mac in macs:
        sessoes = hist.setdefault(mac, [])
        if sessoes and agora - sessoes[-1][1] < 12 * 60:
            sessoes[-1][1] = agora
        else:
            sessoes.append([agora, agora])
        hist[mac] = [s for s in sessoes if agora - s[1] < 14 * 86400][-40:]
    salvar_json(ARQ_REDE_HIST, hist)
    novos = []
    with trava_arquivos:
        conhecidos = [c for c in ler_json(ARQ_REDE_CONHECIDOS, []) if isinstance(c, dict)]
        ja = {c.get("mac") for c in conhecidos}
        primeira_vez = not conhecidos
        for i in itens:
            if i.get("mac") and i["mac"] not in ja:
                conhecidos.append({"id": i["mac"].replace(":", ""), "mac": i["mac"], "apelido": "", "primeiro": agora})
                ja.add(i["mac"])
                if not primeira_vez and not i.get("roteador"):
                    novos.append(i)
        if novos or primeira_vez:
            salvar_json(ARQ_REDE_CONHECIDOS, conhecidos)
    if novos and not principal_cuida_dos_horarios():
        for i in novos:
            nome = i.get("nome") or i.get("fabricante") or "aparelho desconhecido"
            notificar(f"📶 Aparelho novo conectou no Wi-Fi: {nome} ({i['ip']}). Se não for de casa, troque a senha do Wi-Fi.",
                      "alerta", "admin", "rede")


@app.route("/api/rede/apelido", methods=["POST"])
@exige_admin
def dar_apelido():
    d = request.get_json(silent=True) or {}
    mac = str(d.get("mac", "")).upper().replace("-", ":")
    apelido = re.sub(r"\s+", " ", str(d.get("apelido", ""))).strip()[:40]
    if not MAC_RE.match(mac):
        return jsonify({"erro": "MAC inválido"}), 400
    with trava_arquivos:
        lista = [c for c in ler_json(ARQ_REDE_CONHECIDOS, []) if isinstance(c, dict)]
        alvo = next((c for c in lista if c.get("mac") == mac), None)
        if alvo is None:
            alvo = {"id": mac.replace(":", ""), "mac": mac, "primeiro": time.time()}
            lista.append(alvo)
        alvo["apelido"] = apelido
        salvar_json(ARQ_REDE_CONHECIDOS, lista)
    with trava_rede:
        for item in estado_rede["itens"]:
            if item.get("mac") == mac:
                item["apelido"] = apelido
    return jsonify({"ok": True})


@app.route("/api/rede/historico")
@exige_admin
def historico_aparelho():
    mac = str(request.args.get("mac", "")).upper()
    sessoes = ler_json(ARQ_REDE_HIST, {}).get(mac, [])
    conhecido = next((c for c in ler_json(ARQ_REDE_CONHECIDOS, []) if isinstance(c, dict) and c.get("mac") == mac), {})
    return jsonify({"sessoes": [{"de": s[0], "ate": s[1]} for s in reversed(sessoes)], "primeiro": conhecido.get("primeiro", 0)})


# ---------- Linux (Orange Pi / Raspberry Pi / mini PC) ----------
def status_linux():
    info = {}
    try:
        mem = {}
        for linha in Path("/proc/meminfo").read_text().splitlines():
            chave, _, resto = linha.partition(":")
            mem[chave] = int(resto.split()[0])
        total, livre = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
        if total:
            info["memoria_pct"] = round(100 * (total - livre) / total)
            info["memoria_total_gb"] = round(total / 1024 ** 2, 1)

        def tempos():
            v = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
            return v[3] + (v[4] if len(v) > 4 else 0), sum(v)
        o1, t1 = tempos()
        time.sleep(0.3)
        o2, t2 = tempos()
        if t2 > t1:
            info["cpu_pct"] = max(0, min(100, round(100 * (1 - (o2 - o1) / (t2 - t1)))))
        info["ligado_ha_min"] = int(float(Path("/proc/uptime").read_text().split()[0]) // 60)
    except (OSError, ValueError, IndexError):
        pass
    temps = []
    for zona in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temps.append(int(zona.read_text().strip()) / 1000)
        except (OSError, ValueError):
            pass
    if temps:
        info["temperaturas"] = {"cpu": round(max(temps), 1)}
    return info


def executar_no_linux(acao):
    comandos = {"desligar": ["sudo", "-n", "shutdown", "-h", "+1"], "reiniciar": ["sudo", "-n", "shutdown", "-r", "+1"],
                "cancelar": ["sudo", "-n", "shutdown", "-c"]}
    if acao not in comandos:
        return False, "Isso não existe na placa (só desligar, reiniciar e cancelar)."
    try:
        r = subprocess.run(comandos[acao], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired) as erro:
        return False, str(erro)[:200]
    if r.returncode != 0 and acao != "cancelar":
        return False, (r.stderr or "sem permissão (rode o instalador de novo)").strip()[:200]
    return True, "ok"


# ---------- Aparelhos com IP repetido ----------
def conflitos_de_ip(lista):
    eu = ip_da_rede()
    contagem = {}
    def conta(d):  # aparelho com o app de acesso é achado pelo app, o IP dele não importa
        return d.get("tipo") not in ("servidor", "notebook") and not d.get("agente") and d.get("ip")
    for d in lista:
        if conta(d):
            contagem[d.get("ip")] = contagem.get(d.get("ip"), 0) + 1
    avisos = {}
    for d in lista:
        if not conta(d):
            continue
        if contagem.get(d.get("ip"), 0) > 1:
            avisos[d["id"]] = "Outro aparelho está salvo com o mesmo IP."
        elif d.get("ip") == eu:
            avisos[d["id"]] = "Esse IP agora é do próprio servidor: o aparelho mudou de endereço."
    return avisos


# ---------- Timer: desligar a TV daqui a X minutos ----------
ARQ_TIMERS = PASTA_DADOS / "timers.json"  # só deste servidor
trava_timers = threading.Lock()


def laco_timers():
    while True:
        time.sleep(15)
        try:
            with trava_timers:
                timers = ler_json(ARQ_TIMERS, {})
                vencidos = {i: t for i, t in timers.items() if t.get("quando", 0) <= time.time()}
                if vencidos:
                    salvar_json(ARQ_TIMERS, {i: t for i, t in timers.items() if i not in vencidos})
            for id_disp, t in vencidos.items():
                aparelhos = listar_dispositivos_salvos()
                tecla = "SLEEP"
                executar_passo({"tipo": "comando", "dispositivo_id": id_disp, "comando": tecla, "repetir": 1},
                               aparelhos, "timer", t.get("por", "timer"))
                nome = next((d.get("nome") for d in aparelhos if d.get("id") == id_disp), "A TV")
                notificar(f"⏲️ {nome} foi desligada pelo timer.", "info", t.get("por") or "admin", "dispositivos")
        except Exception as erro:
            print("Timer:", erro)


@app.route("/api/timers")
@exige_login
def listar_timers():
    return jsonify({"timers": ler_json(ARQ_TIMERS, {}), "agora": time.time()})


@app.route("/api/dispositivos/<id_disp>/timer", methods=["POST"])
@exige_login
def rota_timer(id_disp):
    if not any(d.get("id") == id_disp for d in listar_dispositivos_salvos()):
        return jsonify({"erro": "aparelho não encontrado"}), 404
    try:
        minutos = int((request.get_json(silent=True) or {}).get("minutos", 0))
    except (TypeError, ValueError):
        return jsonify({"erro": "minutos inválidos"}), 400
    with trava_timers:
        timers = ler_json(ARQ_TIMERS, {})
        if minutos <= 0:
            timers.pop(id_disp, None)
        else:
            timers[id_disp] = {"quando": time.time() + min(minutos, 600) * 60, "por": request.usuario}
        salvar_json(ARQ_TIMERS, timers)
    registrar("site", request.usuario, f"Timer de {minutos} min" if minutos > 0 else "Timer cancelado", True)
    return jsonify({"ok": True, "timer": timers.get(id_disp)})


# ---------- Clima (Open-Meteo, grátis e sem chave) ----------
ARQ_CLIMA = PASTA_DADOS / "clima.json"
cache_clima = {"t": 0, "dados": None}
CODIGOS_CLIMA = {0: ("☀️", "Céu limpo"), 1: ("🌤️", "Quase limpo"), 2: ("⛅", "Parcialmente nublado"), 3: ("☁️", "Nublado"),
                 45: ("🌫️", "Neblina"), 48: ("🌫️", "Neblina"), 51: ("🌦️", "Garoa"), 53: ("🌦️", "Garoa"), 55: ("🌧️", "Garoa forte"),
                 61: ("🌧️", "Chuva fraca"), 63: ("🌧️", "Chuva"), 65: ("🌧️", "Chuva forte"), 80: ("🌦️", "Pancadas de chuva"),
                 81: ("🌧️", "Pancadas de chuva"), 82: ("⛈️", "Chuva muito forte"), 95: ("⛈️", "Trovoada"), 96: ("⛈️", "Trovoada"),
                 99: ("⛈️", "Trovoada com granizo")}


def _buscar_json_fora(url, limite=10):
    pedido = urllib.request.Request(url, headers={"User-Agent": "CasaConectada"})
    with urllib.request.urlopen(pedido, timeout=limite) as r:
        return json.loads(r.read(512 * 1024).decode("utf-8"))


def localizar_pela_internet():
    """Descobre a cidade da casa pelo endereço da internet (sem GPS). Devolve a config ou None."""
    for url in ("https://ipwho.is/", "https://ipapi.co/json/"):
        try:
            d = _buscar_json_fora(url, 8)
        except (OSError, ValueError):
            continue
        lat, lon = d.get("latitude"), d.get("longitude")
        cidade = d.get("city") or ""
        uf = d.get("region_code") or ""
        if lat is not None and lon is not None and cidade:
            return {"nome": cidade + (f", {uf}" if uf and d.get("country_code") == "BR" else ""), "lat": lat, "lon": lon, "auto": True}
    return None


def nome_do_lugar(lat, lon):
    try:
        d = _buscar_json_fora("https://api.bigdatacloud.net/data/reverse-geocode-client?localityLanguage=pt"
                              f"&latitude={lat}&longitude={lon}", 8)
    except (OSError, ValueError):
        return ""
    cidade = d.get("city") or d.get("locality") or ""
    uf = str(d.get("principalSubdivisionCode") or "").replace("BR-", "")
    return cidade + (f", {uf}" if cidade and uf and d.get("countryCode") == "BR" else "")


@app.route("/api/clima")
@exige_login
def rota_clima():
    cfg = ler_json(ARQ_CLIMA, {})
    if not cfg.get("lat") and not cfg.get("manual_vazio"):
        if time.time() - cache_clima.get("tentou_auto", 0) > 3600:  # descobre sozinho pela internet da casa
            cache_clima["tentou_auto"] = time.time()
            achado = localizar_pela_internet()
            if achado:
                salvar_json(ARQ_CLIMA, achado)
                cfg = achado
    if not cfg.get("lat"):
        return jsonify({"configurado": False})
    if cache_clima["dados"] and time.time() - cache_clima["t"] < 20 * 60 and cache_clima.get("cidade") == cfg.get("nome"):
        return jsonify(cache_clima["dados"])
    url = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&timezone=auto"
           "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code"
           "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&forecast_days=1").format(**cfg)
    try:
        d = _buscar_json_fora(url)
        atual, dia = d["current"], d["daily"]
        icone, texto = CODIGOS_CLIMA.get(int(atual.get("weather_code", 0)), ("🌡️", ""))
        dados = {"configurado": True, "auto": bool(cfg.get("auto")), "cidade": cfg.get("nome", ""), "temp": round(atual["temperature_2m"]),
                 "sensacao": round(atual["apparent_temperature"]), "umidade": atual.get("relative_humidity_2m"),
                 "icone": icone, "texto": texto, "max": round(dia["temperature_2m_max"][0]),
                 "min": round(dia["temperature_2m_min"][0]), "chuva": dia.get("precipitation_probability_max", [None])[0]}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return jsonify({"configurado": True, "erro": "Sem previsão agora", "cidade": cfg.get("nome", "")})
    cache_clima.update(t=time.time(), dados=dados, cidade=cfg.get("nome"))
    return jsonify(dados)


@app.route("/api/clima", methods=["POST"])
@exige_admin
def configurar_clima():
    dados = request.get_json(silent=True) or {}
    cidade = str(dados.get("cidade", "")).strip()[:80]
    if dados.get("lat") is not None and dados.get("lon") is not None:  # localização do navegador (GPS do celular)
        try:
            lat, lon = round(float(dados["lat"]), 3), round(float(dados["lon"]), 3)
        except (TypeError, ValueError):
            return jsonify({"erro": "Localização inválida."}), 400
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return jsonify({"erro": "Localização inválida."}), 400
        nome = nome_do_lugar(lat, lon) or "Minha localização"
        salvar_json(ARQ_CLIMA, {"nome": nome, "lat": lat, "lon": lon, "auto": True})
        cache_clima.update(t=0, dados=None)
        return jsonify({"ok": True, "nome": nome})
    if dados.get("auto"):
        achado = localizar_pela_internet()
        if not achado:
            return jsonify({"erro": "Não consegui descobrir a cidade pela internet agora."}), 502
        salvar_json(ARQ_CLIMA, achado)
        cache_clima.update(t=0, dados=None)
        return jsonify({"ok": True, "nome": achado["nome"]})
    if not cidade:
        salvar_json(ARQ_CLIMA, {})
        return jsonify({"ok": True})
    nome_busca = cidade.split(",")[0].strip()
    try:
        r = _buscar_json_fora("https://geocoding-api.open-meteo.com/v1/search?count=10&language=pt&name="
                              + urllib.parse.quote(nome_busca))
    except (OSError, ValueError):
        return jsonify({"erro": "Não consegui procurar a cidade agora."}), 502
    achados = r.get("results") or []
    if "," in cidade:  # "Sousa, PB": prefere o estado/país que bate
        resto = sem_acento(cidade.split(",", 1)[1])
        melhores = [a for a in achados if resto and (resto in sem_acento(a.get("admin1", "")) or resto in sem_acento(a.get("country", ""))
                                                    or resto == sem_acento(SIGLAS_UF.get(a.get("admin1", ""), "")))]
        achados = melhores or achados
    br = [a for a in achados if a.get("country_code") == "BR"]
    escolhido = (br or achados or [None])[0]
    if not escolhido:
        return jsonify({"erro": "Não achei essa cidade. Tente \"Cidade, UF\"."}), 404
    nome = f"{escolhido['name']}" + (f", {SIGLAS_UF.get(escolhido.get('admin1', ''), escolhido.get('admin1', ''))}" if escolhido.get("admin1") else "")
    salvar_json(ARQ_CLIMA, {"nome": nome, "lat": escolhido["latitude"], "lon": escolhido["longitude"]})
    cache_clima.update(t=0, dados=None)
    return jsonify({"ok": True, "nome": nome})


SIGLAS_UF = {"Acre": "AC", "Alagoas": "AL", "Amapá": "AP", "Amazonas": "AM", "Bahia": "BA", "Ceará": "CE", "Distrito Federal": "DF",
             "Espírito Santo": "ES", "Goiás": "GO", "Maranhão": "MA", "Mato Grosso": "MT", "Mato Grosso do Sul": "MS",
             "Minas Gerais": "MG", "Pará": "PA", "Paraíba": "PB", "Paraná": "PR", "Pernambuco": "PE", "Piauí": "PI",
             "Rio de Janeiro": "RJ", "Rio Grande do Norte": "RN", "Rio Grande do Sul": "RS", "Rondônia": "RO", "Roraima": "RR",
             "Santa Catarina": "SC", "São Paulo": "SP", "Sergipe": "SE", "Tocantins": "TO"}


# ---------- Quedas da internet ----------
ARQ_QUEDAS = PASTA_DADOS / "quedas.json"  # sincronizado
estado_conexao = {"offline_desde": 0.0, "ultimo_ok": 0.0}


def internet_ok():
    for destino in (("1.1.1.1", 443), ("8.8.8.8", 53), ("208.67.222.222", 443)):
        try:
            with socket.create_connection(destino, timeout=3):
                return True
        except OSError:
            continue
    return False


def laco_conexao():
    time.sleep(60)
    while True:
        try:
            if principal_cuida_dos_horarios():
                estado_conexao["offline_desde"] = 0.0
            elif internet_ok():
                agora = time.time()
                caiu = estado_conexao["offline_desde"]
                if caiu and agora - caiu >= 60:
                    with trava_arquivos:
                        lista = [q for q in ler_json(ARQ_QUEDAS, []) if isinstance(q, dict)]
                        lista.append({"id": secrets.token_hex(5), "de": caiu, "ate": agora, "servidor": platform.node()})
                        salvar_json(ARQ_QUEDAS, [q for q in lista if agora - q.get("ate", 0) < 60 * 86400][-300:])
                    minutos = max(1, round((agora - caiu) / 60))
                    notificar(f"🌐 A internet caiu às {datetime.fromtimestamp(caiu).strftime('%H:%M')} e voltou às "
                              f"{datetime.fromtimestamp(agora).strftime('%H:%M')} ({minutos} min fora).", "alerta", "admin", "internet")
                estado_conexao.update(offline_desde=0.0, ultimo_ok=agora)
            elif not estado_conexao["offline_desde"]:
                estado_conexao["offline_desde"] = time.time()
        except Exception as erro:
            print("Conexão:", erro)
        time.sleep(30)


@app.route("/api/internet/quedas")
@exige_login
def rota_quedas():
    agora = time.time()
    quedas = sorted([q for q in ler_json(ARQ_QUEDAS, []) if isinstance(q, dict)], key=lambda q: -q.get("de", 0))
    ultimos30 = [q for q in quedas if agora - q.get("de", 0) < 30 * 86400]
    return jsonify({"quedas": quedas[:30], "total_30d": len(ultimos30),
                    "minutos_30d": round(sum(q["ate"] - q["de"] for q in ultimos30) / 60),
                    "fora_agora": bool(estado_conexao["offline_desde"])})


def checar_internet_lenta(item):
    anteriores = [i for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict) and i.get("id") != item.get("id")][-10:]
    if len(anteriores) < 4:
        return
    media = sum(i.get("baixa", 0) for i in anteriores) / len(anteriores)
    if media and item.get("baixa", 0) < media * 0.4:
        alertar("internet-lenta", f"🐢 Internet lenta: {item['baixa']} Mbps agora (o normal aqui é uns {round(media)} Mbps).", 12 * 3600)


# ---------- Lista de compras da casa ----------
ARQ_COMPRAS = PASTA_DADOS / "compras.json"  # sincronizado


def ler_compras():
    lista = ler_json(ARQ_COMPRAS, [])
    return [c for c in lista if isinstance(c, dict) and c.get("id") and c.get("texto")] if isinstance(lista, list) else []


def adicionar_compras(textos, autor):
    """Põe itens na lista sem repetir (se já tinha e estava comprado, volta a faltar). Devolve os nomes postos."""
    postos = []
    with trava_arquivos:
        lista = ler_compras()
        for bruto in textos[:40]:
            texto = re.sub(r"[\x00-\x1f<>]", "", re.sub(r"\s+", " ", str(bruto))).strip(" .-")[:80]
            if not texto:
                continue
            ja = next((c for c in lista if c["texto"].lower() == texto.lower()), None)
            if ja:
                ja.update(feito=False, t=time.time())
            else:
                lista.append({"id": secrets.token_hex(5), "texto": texto, "feito": False, "autor": autor, "t": time.time()})
            postos.append(texto)
        salvar_json(ARQ_COMPRAS, lista[-300:])
    return postos


@app.route("/api/compras", methods=["GET", "POST"])
@exige_login
def rota_compras():
    if request.method == "POST":
        texto = str((request.get_json(silent=True) or {}).get("texto", ""))
        if not adicionar_compras(re.split(r"[,;\n]+", texto), request.usuario):
            return jsonify({"erro": "Escreva o que falta comprar."}), 400
    return jsonify({"itens": sorted(ler_compras(), key=lambda c: (bool(c.get("feito")), c.get("t", 0)))})


@app.route("/api/compras/<id_c>", methods=["POST", "DELETE"])
@exige_login
def mudar_compra(id_c):
    """POST marca/desmarca; DELETE tira. "comprados" no lugar do id limpa tudo o que já foi comprado."""
    with trava_arquivos:
        lista = ler_compras()
        if request.method == "DELETE":
            nova = [c for c in lista if (not c.get("feito") if id_c == "comprados" else c["id"] != id_c)]
        else:
            nova = lista
            for c in nova:
                if c["id"] == id_c:
                    c["feito"] = bool((request.get_json(silent=True) or {}).get("feito"))
        salvar_json(ARQ_COMPRAS, nova)
    return jsonify({"ok": True})


# ---------- Mural de recados da família ----------
ARQ_MURAL = PASTA_DADOS / "mural.json"  # sincronizado


@app.route("/api/mural")
@exige_login
def ver_mural():
    usuarios = ler_usuarios()
    itens = sorted([m for m in ler_json(ARQ_MURAL, []) if isinstance(m, dict)], key=lambda m: (not m.get("fixado"), -m.get("t", 0)))
    for m in itens:
        m["autor_nome"] = (usuarios.get(m.get("autor")) or {}).get("nome") or m.get("autor", "")
        m["foto_v"] = (usuarios.get(m.get("autor")) or {}).get("foto_v", 0)
        m["pode_apagar"] = m.get("autor") == request.usuario or request.papel == "admin"
    return jsonify({"itens": itens[:30]})


@app.route("/api/mural", methods=["POST"])
@exige_login
def escrever_mural():
    texto = re.sub(r"[ \t]+", " ", str((request.get_json(silent=True) or {}).get("texto", ""))).strip()[:300]
    if not texto:
        return jsonify({"erro": "Escreva o recado."}), 400
    item = {"id": secrets.token_hex(5), "texto": texto, "autor": request.usuario, "t": time.time(), "fixado": False}
    with trava_arquivos:
        lista = [m for m in ler_json(ARQ_MURAL, []) if isinstance(m, dict)]
        lista.append(item)
        salvar_json(ARQ_MURAL, lista[-100:])
    nome = (ler_usuarios().get(request.usuario) or {}).get("nome") or request.usuario
    notificar(f"📝 {nome} deixou um recado: {texto[:120]}", "recado", "todos", "dispositivos")
    return jsonify({"ok": True, "id": item["id"]})


@app.route("/api/mural/<id_m>", methods=["DELETE"])
@exige_login
def apagar_recado(id_m):
    with trava_arquivos:
        lista = [m for m in ler_json(ARQ_MURAL, []) if isinstance(m, dict)]
        alvo = next((m for m in lista if m.get("id") == id_m), None)
        if not alvo:
            return jsonify({"erro": "recado não encontrado"}), 404
        if alvo.get("autor") != request.usuario and request.papel != "admin":
            return jsonify({"erro": "Só quem escreveu (ou o administrador) apaga."}), 403
        salvar_json(ARQ_MURAL, [m for m in lista if m.get("id") != id_m])
    return jsonify({"ok": True})


@app.route("/api/mural/<id_m>/fixar", methods=["POST"])
@exige_login
def fixar_recado(id_m):
    with trava_arquivos:
        lista = [m for m in ler_json(ARQ_MURAL, []) if isinstance(m, dict)]
        alvo = next((m for m in lista if m.get("id") == id_m), None)
        if not alvo:
            return jsonify({"erro": "recado não encontrado"}), 404
        alvo["fixado"] = not alvo.get("fixado")
        salvar_json(ARQ_MURAL, lista)
    return jsonify({"ok": True, "fixado": alvo["fixado"]})


@app.route("/api/mural/<id_m>/tv", methods=["POST"])
@exige_login
def recado_na_tv(id_m):
    recado = next((m for m in ler_json(ARQ_MURAL, []) if isinstance(m, dict) and m.get("id") == id_m), None)
    id_disp = str((request.get_json(silent=True) or {}).get("dispositivo_id", ""))
    if not recado:
        return jsonify({"erro": "recado não encontrado"}), 404
    nome = (ler_usuarios().get(recado.get("autor")) or {}).get("nome") or recado.get("autor", "")
    ok, desc, erro, codigo = executar_passo({"tipo": "mensagem", "dispositivo_id": id_disp, "texto": f"{nome}: {recado['texto']}"},
                                            listar_dispositivos_salvos(), "site", request.usuario)
    if not ok:
        return jsonify({"erro": erro or "Não consegui mostrar na TV."}), codigo if codigo >= 400 else 502
    return jsonify({"ok": True})


# ---------- Resumo da casa (Início) ----------
@app.route("/api/resumo")
@exige_login
def resumo_da_casa():
    agora = time.time()
    testes = [i for i in ler_json(ARQ_INTERNET, []) if isinstance(i, dict)]
    ultimo = max(testes, key=lambda i: i.get("t", 0)) if testes else None
    quedas_hoje = [q for q in ler_json(ARQ_QUEDAS, []) if isinstance(q, dict)
                   and datetime.fromtimestamp(q.get("de", 0)).date() == datetime.now().date()]
    pessoas = pessoas_em_casa() if ler_json(ARQ_PRESENCA, []) else {}
    proximos = sorted((l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict) and agora < l.get("quando", 0) < agora + 7 * 86400
                       and (l.get("todos") or l.get("usuario") == request.usuario)), key=lambda l: l["quando"])
    cfg = config_atualiza()
    servidores = 1 + (1 if (not cfg["hub"] and agora - estado_sync.get("ok_em", 0) < 120) else 0) \
        + sum(1 for c in contatos_sync.values() if agora - c.get("t", 0) < 120)
    return jsonify({
        "internet": {"baixa": ultimo.get("baixa"), "quando": ultimo.get("t")} if ultimo else None,
        "fora_agora": bool(estado_conexao["offline_desde"]), "quedas_hoje": len(quedas_hoje),
        "bloqueados": estado_dns["bloqueadas"] if estado_dns["rodando"] else None,
        "em_casa": sum(1 for p in pessoas.values() if p["em_casa"]) if pessoas else None,
        "servidores": servidores,
        "timers": len(ler_json(ARQ_TIMERS, {})),
        "lembretes": [{"texto": l["texto"], "quando": l["quando"]} for l in proximos[:3]],
        "jogo": bool(ler_jogo()[1]) if request.papel == "admin" and ler_jogo()[0].get("pc") else None,
    })


# ---------- Avisos no celular: horário de silêncio ----------
def em_silencio(info):
    s = info.get("silencio") or {}
    if not isinstance(s, dict) or not s.get("de") or not s.get("ate"):
        return False
    agora = datetime.now().strftime("%H:%M")
    de, ate = s["de"], s["ate"]
    return (de <= agora < ate) if de < ate else (agora >= de or agora < ate)


@app.route("/api/eu/silencio", methods=["POST"])
@exige_login
def salvar_silencio():
    d = request.get_json(silent=True) or {}
    de, ate = str(d.get("de", "")), str(d.get("ate", ""))
    hora = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
    with trava_arquivos:
        usuarios = ler_usuarios()
        if d.get("ligar"):
            if not hora.match(de) or not hora.match(ate) or de == ate:
                return jsonify({"erro": "Horários inválidos."}), 400
            usuarios[request.usuario]["silencio"] = {"de": de, "ate": ate}
        else:
            usuarios[request.usuario].pop("silencio", None)
        salvar_usuarios(usuarios)
    return jsonify({"ok": True})


# ---------- Mensagem na TV em tela cheia (Chromecast embutido da TV) ----------
# Android TV não mostra notificação comum por cima do que está passando. Então a mensagem vira uma
# imagem e é "transmitida" pro Chromecast da própria TV (app padrão de mídia), some sozinha depois.
NS_CONEXAO = "urn:x-cast:com.google.cast.tp.connection"
NS_BATIDA = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEPTOR = "urn:x-cast:com.google.cast.receiver"
NS_MIDIA = "urn:x-cast:com.google.cast.media"
APP_MIDIA_PADRAO = "CC1AD845"
serializador_tvmsg = URLSafeTimedSerializer(_segredo, salt="casa-tvmsg")


def _varint(n):
    saida = b""
    while True:
        b = n & 0x7F
        n >>= 7
        saida += bytes([b | (0x80 if n else 0)])
        if not n:
            return saida


def _cast_pacote(origem, destino, ns, carga):
    def texto(campo, valor):
        v = valor.encode("utf-8")
        return _varint(campo << 3 | 2) + _varint(len(v)) + v
    corpo = (_varint(1 << 3) + _varint(0) + texto(2, origem) + texto(3, destino) + texto(4, ns)
             + _varint(5 << 3) + _varint(0) + texto(6, json.dumps(carga)))
    return struct.pack(">I", len(corpo)) + corpo


def _cast_ler(sock):
    tam = struct.unpack(">I", _receber_tudo(sock, 4))[0]
    corpo = _receber_tudo(sock, tam)
    campos, i = {}, 0
    while i < len(corpo):
        chave, desloc = 0, 0
        while True:
            b = corpo[i]
            i += 1
            chave |= (b & 0x7F) << desloc
            desloc += 7
            if not b & 0x80:
                break
        num, tipo = chave >> 3, chave & 7
        valor, desloc = 0, 0
        while True:
            b = corpo[i]
            i += 1
            valor |= (b & 0x7F) << desloc
            desloc += 7
            if not b & 0x80:
                break
        if tipo == 2:
            campos[num] = corpo[i:i + valor]
            i += valor
        else:
            campos[num] = valor
    ns = campos.get(4, b"").decode("utf-8", "replace")
    try:
        return ns, json.loads(campos.get(6, b"{}").decode("utf-8", "replace"))
    except ValueError:
        return ns, {}


def imagem_da_mensagem(texto):
    """PNG 1280x720 com a mensagem (se tiver Pillow); senão SVG. Devolve (bytes, tipo)."""
    texto = re.sub(r"[^\u0000-\u024F\u2010-\u2027]", "", texto).strip() or "Casa Conectada"  # sem emoji (vira quadrado)
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (1280, 720), (11, 20, 48))
        d = ImageDraw.Draw(img)
        fontes = ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        caminho = next((f for f in fontes if Path(f).exists()), None)

        def fonte(t):
            return ImageFont.truetype(caminho, t) if caminho else ImageFont.load_default()
        d.rounded_rectangle((60, 60, 1220, 660), 40, fill=(29, 45, 80), outline=(255, 210, 63), width=6)
        d.text((640, 150), "Casa Conectada", font=fonte(44), fill=(255, 210, 63), anchor="mm")
        tamanho = 72 if len(texto) < 40 else 56 if len(texto) < 90 else 44
        linhas, linha = [], ""
        for palavra in texto.split():
            teste = (linha + " " + palavra).strip()
            if d.textlength(teste, font=fonte(tamanho)) > 1040 and linha:
                linhas.append(linha)
                linha = palavra
            else:
                linha = teste
        linhas.append(linha)
        y = 380 - (len(linhas) - 1) * tamanho * 0.6
        for l in linhas[:6]:
            d.text((640, y), l, font=fonte(tamanho), fill=(255, 255, 255), anchor="mm")
            y += tamanho * 1.2
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue(), "image/png"
    except Exception:  # sem Pillow: SVG (o Chromecast desenha também)
        from html import escape
        palavras, linhas, linha = texto.split(), [], ""
        for p in palavras:
            if len(linha) + len(p) > 28 and linha:
                linhas.append(linha)
                linha = p
            else:
                linha = (linha + " " + p).strip()
        linhas.append(linha)
        y0 = 380 - (len(linhas) - 1) * 40
        textos = "".join(f'<text x="640" y="{y0 + n * 80}" font-size="64" fill="#fff" text-anchor="middle" '
                         f'font-family="sans-serif" font-weight="bold">{escape(l)}</text>' for n, l in enumerate(linhas[:6]))
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
               '<rect width="1280" height="720" fill="#0B1430"/>'
               '<rect x="60" y="60" width="1160" height="600" rx="40" fill="#1D2D50" stroke="#FFD23F" stroke-width="6"/>'
               '<text x="640" y="165" font-size="44" fill="#FFD23F" text-anchor="middle" font-family="sans-serif" '
               f'font-weight="bold">Casa Conectada</text>{textos}</svg>')
        return svg.encode("utf-8"), "image/svg+xml"


@app.route("/tvmsg/<token>")
def imagem_tvmsg(token):
    try:
        texto = serializador_tvmsg.loads(token, max_age=300).get("t", "")
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    dados, tipo = imagem_da_mensagem(texto)
    return app.response_class(dados, mimetype=tipo)


PACOTE_AVISOS_TV = "br.casaconectada.avisos"
ARQ_APK_AVISOS = PASTA_SITE / "tv-avisos.apk"


def token_avisos_tv():
    return hmac.new(_segredo.encode(), b"casa-tv-avisos", hashlib.sha256).hexdigest()[:32]


def mensagem_por_app_tv(ip, texto, segundos=10):
    """App "Casa Conectada Avisos" na TV (porta 7979): cartão no canto, por cima do vídeo. Devolve (ok, erro)."""
    corpo = json.dumps({"token": token_avisos_tv(), "titulo": "Casa Conectada", "mensagem": texto,
                        "segundos": segundos}).encode("ascii")  # ensure_ascii: tamanho em bytes = em letras
    try:
        pedido = urllib.request.Request(f"http://{ip}:7979/aviso", data=corpo, method="POST",
                                        headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=3) as r:
            r.read()
        return True, ""
    except urllib.error.HTTPError as erro:
        return False, "sem permissão de aparecer por cima" if erro.code == 409 else f"o app recusou ({erro.code})"
    except (OSError, ValueError) as erro:
        return False, str(erro)


def app_em_primeiro_plano(aparelho):
    """pacote/atividade que está na tela (pra voltar pra ele depois)."""
    ok, saida, _ = adb_executar(aparelho, ["shell", "dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity' | head -1"])
    achado = re.search(r"([a-zA-Z0-9_.]+)/([a-zA-Z0-9_.$]+)", saida or "") if ok else None
    return achado.group(1) if achado else ""


def mensagem_por_cast(ip, texto, segundos=10, voltar_para=""):
    """Mostra a mensagem em tela cheia na TV, fecha sozinha e volta pro app de antes. Devolve (ok, erro)."""
    url = f"http://{ip_da_rede()}:{PORTA}/tvmsg/" + serializador_tvmsg.dumps({"t": texto})
    tipo = imagem_da_mensagem(texto)[1]
    contexto = ssl.create_default_context()
    contexto.check_hostname = False
    contexto.verify_mode = ssl.CERT_NONE  # o Chromecast da TV usa certificado próprio (só dentro de casa)
    try:
        bruto = socket.create_connection((ip, 8009), timeout=4)
        s = contexto.wrap_socket(bruto)
    except OSError:
        return False, "A TV não aceitou a transmissão (Chromecast desligado?)"
    s.settimeout(8)

    def mandar(destino, ns, carga):
        s.sendall(_cast_pacote("sender-0", destino, ns, carga))

    try:
        mandar("receiver-0", NS_CONEXAO, {"type": "CONNECT"})
        mandar("receiver-0", NS_RECEPTOR, {"type": "LAUNCH", "appId": APP_MIDIA_PADRAO, "requestId": 1})
        transporte, sessao, fim = None, None, time.time() + 15
        while not transporte and time.time() < fim:
            ns, d = _cast_ler(s)
            if ns == NS_BATIDA and d.get("type") == "PING":
                mandar("receiver-0", NS_BATIDA, {"type": "PONG"})
            for a in (d.get("status") or {}).get("applications") or []:
                if a.get("appId") == APP_MIDIA_PADRAO and a.get("transportId"):
                    transporte, sessao = a["transportId"], a.get("sessionId")
        if not transporte:
            s.close()
            return False, "A TV não abriu o receptor de mídia"
        mandar(transporte, NS_CONEXAO, {"type": "CONNECT"})
        mandar(transporte, NS_MIDIA, {"type": "LOAD", "requestId": 2, "autoplay": True,
                                      "media": {"contentId": url, "contentType": tipo, "streamType": "NONE",
                                                "metadata": {"metadataType": 0, "title": "Casa Conectada"}}})
    except (OSError, ValueError, struct.error) as erro:
        s.close()
        return False, f"Falhou ao transmitir: {erro}"

    def esperar_e_fechar():
        fim = time.time() + segundos
        try:
            s.settimeout(3)
            while time.time() < fim:
                try:
                    ns, d = _cast_ler(s)
                    if ns == NS_BATIDA and d.get("type") == "PING":
                        mandar("receiver-0", NS_BATIDA, {"type": "PONG"})
                except socket.timeout:
                    mandar("receiver-0", NS_BATIDA, {"type": "PING"})
            mandar("receiver-0", NS_RECEPTOR, {"type": "STOP", "requestId": 3, "sessionId": sessao})
            time.sleep(1.5)
            if voltar_para:  # reabre o app que estava na tela (YouTube etc.)
                adb_executar({"ip": ip}, ["shell", f"monkey -p {voltar_para} -c android.intent.category.LAUNCHER 1"])
        except (OSError, ValueError, struct.error):
            pass
        finally:
            try:
                s.close()
            except OSError:
                pass
    threading.Thread(target=esperar_e_fechar, daemon=True).start()
    return True, ""


# ---------- Instalar o app de avisos na TV (Casa Conectada Avisos, feito pra cá) ----------
PACOTE_ACESSO = "com.casaconectada.acesso"


@app.route("/api/dispositivos/<id_disp>/app-acesso", methods=["POST"])
@exige_admin
def rota_app_acesso(id_disp):
    """Instala o Casa Conectada Acesso (acesso pelo ID, de qualquer lugar) na TV pelo ADB, liga o controle
    (serviço de acessibilidade do próprio app) e abre o app pra mostrar o ID. acao: "status" | "instalar"."""
    aparelho = next((d for d in listar_dispositivos_salvos() if d.get("id") == id_disp), None)
    if not aparelho or aparelho.get("tipo") != "tv":
        return jsonify({"erro": "TV não encontrada"}), 404
    acao = str((request.get_json(silent=True) or {}).get("acao", "status"))
    ok, saida, codigo = adb_executar(aparelho, ["shell", f"dumpsys package {PACOTE_ACESSO} | grep versionName"])
    if not ok:
        return jsonify({"erro": saida or "A TV não respondeu"}), codigo
    versao = (saida or "").split("versionName=")[-1].strip() if "versionName=" in (saida or "") else ""
    if acao != "instalar":
        return jsonify({"ok": True, "instalado": bool(versao), "versao": versao})
    apk = PASTA_SITE / "casa-acesso.apk"
    if not apk.exists():
        return jsonify({"erro": "Falta o arquivo casa-acesso.apk na pasta do site."}), 500
    ok, saida, codigo = adb_executar(aparelho, ["install", "-r", str(apk)], limite=180)
    if not ok or "Success" not in (saida or ""):
        linhas = [l.strip() for l in (saida or "").splitlines() if l.strip() and not l.strip().startswith("at ")]
        return jsonify({"erro": "A TV não deixou instalar: " + (" | ".join(linhas)[:400] or "sem resposta")
                        + ". Se apareceu uma pergunta na TV (Play Protect), aceite e tente de novo."}), 502
    # liga o controle (acessibilidade) sem tirar os que já estavam ligados
    servico = f"{PACOTE_ACESSO}/{PACOTE_ACESSO}.Toques"
    _, ligados, _ = adb_executar(aparelho, ["shell", "settings get secure enabled_accessibility_services"])
    lista = [x for x in (ligados or "").strip().split(":") if x and x != "null" and x != servico]
    adb_executar(aparelho, ["shell", "settings put secure enabled_accessibility_services " + ":".join(lista + [servico])])
    adb_executar(aparelho, ["shell", "settings put secure accessibility_enabled 1"])
    adb_executar(aparelho, ["shell", f"am start -n {PACOTE_ACESSO}/.Principal"])
    registrar("site", request.usuario, f"Casa Conectada Acesso instalado em {aparelho['nome']}", True, "")
    return jsonify({"ok": True, "instalado": True})


@app.route("/api/dispositivos/<id_disp>/app-avisos", methods=["POST"])
@exige_admin
def rota_app_avisos(id_disp):
    """acao: "status" | "instalar" (instala pelo ADB, libera aparecer por cima e testa)."""
    aparelho = next((d for d in listar_dispositivos_salvos() if d.get("id") == id_disp), None)
    if not aparelho or aparelho.get("tipo") != "tv":
        return jsonify({"erro": "TV não encontrada"}), 404
    acao = str((request.get_json(silent=True) or {}).get("acao", "status"))
    ok, saida, codigo = adb_executar(aparelho, ["shell", f"pm list packages {PACOTE_AVISOS_TV}"])
    if not ok:
        return jsonify({"erro": saida or "A TV não respondeu"}), codigo
    instalado = PACOTE_AVISOS_TV in (saida or "")
    if acao not in ("instalar", "liberar"):
        return jsonify({"ok": True, "instalado": instalado})
    if acao == "liberar" and not instalado:
        return jsonify({"erro": "O app ainda não está instalado nessa TV."}), 400
    if acao == "instalar" and not ARQ_APK_AVISOS.exists():
        return jsonify({"erro": "Falta o arquivo tv-avisos.apk na pasta do site."}), 500
    if acao == "instalar":
        # sem_verificacao: só quando o dono pede (desliga a pergunta do Play Protect para instalações pelo ADB nessa TV)
        if (request.get_json(silent=True) or {}).get("sem_verificacao"):
            adb_executar(aparelho, ["shell", "settings put global verifier_verify_adb_installs 0"])
        ok, saida, codigo = adb_executar(aparelho, ["install", "-r", str(ARQ_APK_AVISOS)], limite=120)
    else:
        ok, saida, codigo = True, "Success", 200
    if (not ok or "Success" not in (saida or "")) and "enough space" in (saida or ""):
        # memória da TV cheia: limpa o cache dos apps (só arquivos temporários, nada salvo) e tenta de novo
        adb_executar(aparelho, ["shell", "pm trim-caches 64G"], limite=60)
        ok, saida, codigo = adb_executar(aparelho, ["install", "-r", str(ARQ_APK_AVISOS)], limite=120)
        if not ok or "Success" not in (saida or ""):
            _, livre, _ = adb_executar(aparelho, ["shell", "df -h /data | tail -1"])
            return jsonify({"erro": "A memória da TV está cheia (" + " ".join((livre or "").split()[1:5]) + ", tamanho/usado/livre/%). "
                            "Limpei o cache dos apps e mesmo assim não coube: o Android só instala com mais de 500 MB livres. "
                            "Desinstale algum app que não usa na TV e tente de novo."}), 507
    if not ok or "Success" not in (saida or ""):
        linhas = [l.strip() for l in (saida or "").splitlines() if l.strip() and not l.strip().startswith("at ")]
        print("Instalar app de avisos falhou:", saida)
        return jsonify({"erro": "A TV não deixou instalar: " + (" | ".join(linhas)[:400] or "sem resposta")
                        + ". Se apareceu uma pergunta na TV (Play Protect), aceite e tente de novo."}), 502
    adb_executar(aparelho, ["shell", f"appops set {PACOTE_AVISOS_TV} SYSTEM_ALERT_WINDOW allow"])
    adb_executar(aparelho, ["shell", f"am start -n {PACOTE_AVISOS_TV}/.Inicio --es token {token_avisos_tv()}"])
    time.sleep(3)
    ok_teste, erro = mensagem_por_app_tv(aparelho["ip"], "Pronto! Os avisos da Casa Conectada vão aparecer aqui no canto.")
    registrar("site", request.usuario, f"App de avisos instalado em {aparelho['nome']}", ok_teste, erro)
    return jsonify({"ok": True, "instalado": True, "funcionando": ok_teste, "erro_teste": erro})


# ---------- Tela em tempo real no site (vídeo H.264 do scrcpy-server, tocado no navegador) ----------
VERSAO_SCRCPY = "5.0.1"
JAR_TV = "/data/local/tmp/casa-scrcpy-server.jar"
jar_enviado = set()


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


sessoes_controle = {}  # sessao -> {"sock": socket do controle do scrcpy, "trava": Lock, "aparelho": id}
# A TV codifica o vídeo no processador dela (sem chip de vídeo): quanto menor, mais quadros por segundo.
# Medido na TV do quarto: 360 = 30 qps, 480 = 17 qps, 720 = 8 qps.
QUALIDADES_VIDEO = {"fluida": (360, 1_000_000), "rapida": (480, 1_500_000), "normal": (720, 2_500_000),
                    "alta": (1280, 5_000_000)}
serializador_mjpeg = URLSafeTimedSerializer(_segredo, salt="casa-mjpeg")
estado_ffmpeg = {"instalando": False, "erro": ""}


class LeitorPacotes:
    """Separa o vídeo do scrcpy (formato com cabeçalhos) em pacotes inteiros: cada um é um quadro completo."""

    def __init__(self):
        self.buf = bytearray()
        self.codec = None
        self.tam = None

    def alimentar(self, dados):
        self.buf += dados
        saida = []
        while True:
            if self.codec is None:
                if len(self.buf) < 4:
                    break
                self.codec = bytes(self.buf[:4])
                del self.buf[:4]
                continue
            if len(self.buf) < 12:
                break
            if self.buf[0] & 0x80:  # pacote de sessão: tamanho do vídeo
                self.tam = (int.from_bytes(self.buf[4:8], "big"), int.from_bytes(self.buf[8:12], "big"))
                del self.buf[:12]
                saida.append(("sessao", self.tam, b""))
                continue
            n = int.from_bytes(self.buf[8:12], "big")
            if n > 16_000_000:
                raise ValueError("pacote de vídeo estranho")
            if len(self.buf) < 12 + n:
                break
            cab = int.from_bytes(self.buf[:8], "big")
            dados_ = bytes(self.buf[12:12 + n])
            del self.buf[:12 + n]
            tipo = "config" if cab & (1 << 62) else ("chave" if cab & (1 << 61) else "p")
            saida.append((tipo, cab & ((1 << 61) - 1), dados_))
        return saida


estado_av = {"instalando": False, "erro": ""}


def tem_av():
    try:
        import av  # noqa: F401
        return True
    except Exception:
        return False


def instalar_av():
    """PyAV (o FFmpeg dentro do Python, do PyPI): decodifica cada quadro na hora, sem o atraso do ffmpeg separado."""
    if estado_av["instalando"]:
        return
    estado_av["instalando"] = True
    try:
        import componentes
        if componentes.serve_aqui():  # Python portátil do Windows 7: sem pip, tem um jeito próprio
            preparar_video_aqui()
            estado_av["erro"] = ""
            return
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "av"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                           creationflags=SEM_JANELA)
        estado_av["erro"] = "" if r.returncode == 0 else (r.stdout + r.stderr).strip()[-300:]
        import importlib
        importlib.invalidate_caches()
    except Exception as erro:
        estado_av["erro"] = str(erro)
    finally:
        estado_av["instalando"] = False


def diag_tela_servidor(**dados):
    """Anota no diagnóstico da tela ao vivo o que aconteceu do lado do servidor."""
    try:
        with trava_arquivos:
            with open(PASTA_DADOS / "diagnostico_tela.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "servidor": True, **dados}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def tamanho_sps(dados):
    """Lê largura x altura de verdade (já com o corte) do SPS de um vídeo H.264. Devolve (w, h) ou None."""
    i = dados.find(b"\x00\x00\x01\x67") if dados else -1
    if i < 0:
        return None
    fim = dados.find(b"\x00\x00\x01", i + 4)
    nal = dados[i + 4:fim if fim > 0 else i + 200]
    rbsp = bytearray()
    zeros = 0
    for b in nal:  # tira os bytes 0x03 de "prevenção"
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        rbsp.append(b)
        zeros = zeros + 1 if b == 0 else 0
    pos = [0]

    def bit():
        p = pos[0]
        pos[0] += 1
        return (rbsp[p >> 3] >> (7 - (p & 7))) & 1

    def bits(n):
        v = 0
        for _ in range(n):
            v = (v << 1) | bit()
        return v

    def ue():
        z = 0
        while bit() == 0:
            z += 1
            if z > 31:
                raise ValueError
        return (1 << z) - 1 + bits(z)

    def se():
        v = ue()
        return (v + 1) // 2 if v & 1 else -(v // 2)
    try:
        perfil = bits(8)
        bits(16)
        ue()
        croma = 1
        if perfil in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
            croma = ue()
            if croma == 3:
                bit()
            ue(); ue(); bit()
            if bit():
                for n in range(8 if croma != 3 else 12):
                    if bit():
                        ultimo = proximo = 8
                        for _ in range(16 if n < 6 else 64):
                            if proximo:
                                proximo = (ultimo + se()) % 256
                            ultimo = proximo or ultimo
        ue()
        tipo_poc = ue()
        if tipo_poc == 0:
            ue()
        elif tipo_poc == 1:
            bit(); se(); se()
            for _ in range(ue()):
                se()
        ue(); bit()
        larg = (ue() + 1) * 16
        so_quadros = None
        alt_mapa = ue() + 1
        so_quadros = bit()
        alt = (2 - so_quadros) * alt_mapa * 16
        if not so_quadros:
            bit()
        bit()
        if bit():
            esq, dir_, cima, baixo = ue(), ue(), ue(), ue()
            ux = 2 if croma in (1, 2) else 1
            uy = (2 if croma == 1 else 1) * (2 - so_quadros)
            larg -= (esq + dir_) * ux
            alt -= (cima + baixo) * uy
        return (larg, alt) if 16 <= larg <= 8192 and 16 <= alt <= 8192 else None
    except (IndexError, ValueError):
        return None


def abrir_scrcpy(aparelho, tamanho, taxa, opcoes_codec, com_controle, sessao, formato="cru", nivel_log="warn", encoder=None):
    """Liga o scrcpy-server na TV e conecta no vídeo (e no controle). Devolve (dados, erro, código).
    formato "cru" = só o H.264; "pacotes" = com o cabeçalho do scrcpy (tamanho do vídeo e começo/fim de cada quadro)."""
    t_ini = time.time()
    tempos = {}
    jar = PASTA_DADOS / "scrcpy" / "scrcpy-server"
    if not jar.is_file():
        return None, f"Falta o scrcpy na pasta {PASTA_DADOS / 'scrcpy'}.", 400
    alvo = aparelho["ip"] + ":5555"
    ok, saida, codigo = adb_executar(aparelho, ["shell", "echo ok"])
    tempos["echo"] = round(time.time() - t_ini, 2)
    if not ok:
        return None, saida or "O aparelho não respondeu", codigo
    if alvo not in jar_enviado:
        ok, saida, codigo = adb_executar(aparelho, ["push", str(jar), JAR_TV], limite=60)
        if not ok:
            return None, "Não consegui mandar o programa de vídeo pra TV: " + (saida or "")[:150], 502
        jar_enviado.add(alvo)
    scid = f"{secrets.randbelow(0x7FFFFFFF):08x}"
    porta = _porta_livre()
    subprocess.run([ADB, "-s", alvo, "forward", f"tcp:{porta}", f"localabstract:scrcpy_{scid}"],
                   capture_output=True, timeout=10, creationflags=SEM_JANELA)
    meta = "raw_stream=true" if formato == "cru" else "send_device_meta=false send_dummy_byte=false"
    comando_tv = (f"CLASSPATH={JAR_TV} app_process / com.genymobile.scrcpy.Server {VERSAO_SCRCPY} "
                  f"scid={scid} tunnel_forward=true audio=false control={'true' if com_controle else 'false'} "
                  f"cleanup=false {meta} video_codec=h264 max_size={tamanho} video_bit_rate={taxa} "
                  f"max_fps=30 stay_awake=false clipboard_autosync=false log_level={nivel_log} "
                  f"video_codec_options={opcoes_codec}" + (f" video_encoder={encoder}" if encoder else ""))
    proc = subprocess.Popen([ADB, "-s", alvo, "shell", comando_tv],
                            stdout=subprocess.DEVNULL if nivel_log == "warn" else subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=SEM_JANELA)
    avisos = deque(maxlen=80)

    def ler_avisos(saida):  # o que o programa da TV escreve (se ninguém ler, ele trava quando enche)
        try:
            for linha in iter(saida.readline, b""):
                avisos.append(f"{time.time() - t_ini:.1f}s " + linha.decode("utf-8", "replace").strip()[:220])
        except (OSError, ValueError):
            pass
    threading.Thread(target=ler_avisos, args=(proc.stderr,), daemon=True).start()
    if proc.stdout:
        threading.Thread(target=ler_avisos, args=(proc.stdout,), daemon=True).start()

    def limpar():
        try:
            proc.kill()
        except OSError:
            pass
        subprocess.run([ADB, "-s", alvo, "forward", "--remove", f"tcp:{porta}"], capture_output=True, timeout=10,
                       creationflags=SEM_JANELA)

    fim = time.time() + 10  # espera o programa da TV abrir o "socket" dele (senão a ordem das conexões se perde)
    while time.time() < fim and proc.poll() is None:
        r = subprocess.run([ADB, "-s", alvo, "shell", f"grep -c scrcpy_{scid} /proc/net/unix"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=SEM_JANELA)
        if r.stdout.strip() not in ("", "0"):
            break
        time.sleep(0.25)
    tempos["socket"] = round(time.time() - t_ini, 2)
    sock = ctrl = None
    primeiro = b""
    try:
        sock = socket.create_connection(("127.0.0.1", porta), timeout=5)
        if com_controle:
            ctrl = socket.create_connection(("127.0.0.1", porta), timeout=5)
        sock.settimeout(8)
        primeiro = sock.recv(65536)
        while formato != "cru" and primeiro and len(primeiro) < 16:  # codec (4) + sessão com o tamanho (12)
            mais = sock.recv(65536)
            if not mais:
                break
            primeiro += mais
    except OSError:
        primeiro = primeiro if len(primeiro) >= 16 else b""
    tempos["primeiro"] = round(time.time() - t_ini, 2)
    if not primeiro:
        erro = ""
        for s_ in (sock, ctrl):
            try:
                if s_:
                    s_.close()
            except OSError:
                pass
        try:
            proc.kill()
        except OSError:
            pass
        time.sleep(0.3)
        erro = " | ".join(a.split(" ", 1)[-1] for a in list(avisos)[-3:])[-250:]
        limpar()
        return None, "A TV não mandou vídeo" + (f": {erro}" if erro else "."), 502
    tam = tamanho_sps(primeiro) if formato == "cru" else None
    if formato != "cru" and len(primeiro) >= 16 and primeiro[4] & 0x80:
        tam = (int.from_bytes(primeiro[8:12], "big"), int.from_bytes(primeiro[12:16], "big"))
    if ctrl is not None:
        ctrl.settimeout(None)
        sessoes_controle[sessao] = {"sock": ctrl, "trava": threading.Lock(), "aparelho": aparelho["id"], "tam": tam,
                                    "avisos": avisos}

        def esvaziar():  # a TV às vezes manda coisas pelo controle (área de transferência): só descarta
            try:
                while ctrl.recv(4096):
                    pass
            except OSError:
                pass
        threading.Thread(target=esvaziar, daemon=True).start()
    sock.settimeout(None)  # tela parada pode ficar muito tempo sem mandar nada: não desiste

    def fechar():
        sessoes_controle.pop(sessao, None)
        for s_ in (sock, ctrl):
            try:
                if s_:
                    s_.close()
            except OSError:
                pass
        limpar()
    return {"sock": sock, "primeiro": primeiro, "fechar": fechar, "controle": ctrl is not None, "tam": tam,
            "avisos": avisos, "tempos": tempos}, "", 200


def parametros_video():
    tamanho, taxa = QUALIDADES_VIDEO.get(request.args.get("qualidade", ""), QUALIDADES_VIDEO["rapida"])
    try:
        tamanho = max(320, min(1920, int(request.args.get("tamanho", tamanho))))
    except ValueError:
        pass
    opcoes = "i-frame-interval:int=2"
    if request.args.get("perfil") == "baseline":  # o decodificador em JavaScript só entende o perfil básico
        opcoes = "i-frame-interval:int=1,profile:int=1,level:int=2048"
    return tamanho, taxa, opcoes


@app.route("/api/dispositivos/<id_disp>/video")
@exige_admin
def video_da_tela(id_disp):
    """Vídeo ao vivo da tela (H.264 cru) + canal de controle rápido do scrcpy (toques sem atraso)."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    tamanho, taxa, opcoes = parametros_video()
    sessao = secrets.token_hex(8)
    formato = "pacotes" if request.args.get("formato") == "pacotes" else "cru"
    s, erro, codigo = abrir_fonte(aparelho, tamanho, taxa, opcoes, request.args.get("controle", "1") != "0", sessao,
                                  formato=formato, qualidade=request.args.get("qualidade", "rapida"),
                                  usuario=request.usuario, monitor=request.args.get("monitor", 0))
    if s is None:
        registrar("site", request.usuario, f"Tela ao vivo de {aparelho['nome']}", False, erro)
        diag_tela_servidor(sessao=sessao, modo="video", erro=erro)
        return jsonify({"erro": erro}), codigo
    registrar("site", request.usuario, f"Abriu a tela de {aparelho['nome']} em tempo real no site", True)

    def transmitir():
        t_ini, total, motivo = time.time(), 0, "o site fechou"
        try:
            yield s["primeiro"]
            while True:
                pedaco = s["sock"].recv(131072)
                if not pedaco:
                    motivo = "a TV parou de mandar vídeo"
                    break
                total += len(pedaco)
                yield pedaco
        except OSError as e:
            motivo = f"erro: {e}"
        finally:
            s["fechar"]()
            diag_tela_servidor(sessao=sessao, modo="video", formato=formato, motivo=motivo, bytes=total, tam=s.get("tam"),
                               tempos=s.get("tempos"), duracao_s=round(time.time() - t_ini, 1),
                               avisos_tv=list(s["avisos"])[-5:])

    return app.response_class(transmitir(), mimetype="video/h264",
                              headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no",
                                       "X-Sessao": sessao if s["controle"] else "", "X-Formato": formato,
                                       "Access-Control-Expose-Headers": "X-Sessao, X-Formato"})


def achar_ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg") or ""


def instalar_ffmpeg():
    """Baixa o ffmpeg oficial (pacote imageio-ffmpeg do PyPI) uma vez, em segundo plano."""
    if estado_ffmpeg["instalando"]:
        return
    estado_ffmpeg["instalando"] = True
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "imageio-ffmpeg"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                           creationflags=SEM_JANELA)
        estado_ffmpeg["erro"] = "" if r.returncode == 0 else (r.stdout + r.stderr).strip()[-200:]
        import importlib
        importlib.invalidate_caches()
    except Exception as erro:
        estado_ffmpeg["erro"] = str(erro)
    finally:
        estado_ffmpeg["instalando"] = False


@app.route("/api/dispositivos/<id_disp>/mjpeg-link", methods=["POST"])
@exige_admin
def link_mjpeg(id_disp):
    """Pro iPhone: o servidor converte o vídeo em imagens (MJPEG), que qualquer navegador mostra numa <img>."""
    if achar_dispositivo(id_disp) is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    if not achar_ffmpeg():
        threading.Thread(target=instalar_ffmpeg, daemon=True).start()
        return jsonify({"ffmpeg": False, "instalando": True, "erro": estado_ffmpeg["erro"]})
    sessao = secrets.token_hex(8)
    q = request.args.get("qualidade", "normal")
    token = serializador_mjpeg.dumps({"d": id_disp, "s": sessao, "q": q, "u": request.usuario})
    return jsonify({"ffmpeg": True, "url": "/mjpeg/" + token, "sessao": sessao})


@app.route("/mjpeg/<token>")
def video_mjpeg(token):
    try:
        d = serializador_mjpeg.loads(token, max_age=60)
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    aparelho = achar_dispositivo(d.get("d"))
    exe = achar_ffmpeg()
    if aparelho is None or not exe:
        return jsonify({"erro": "indisponível"}), 404
    tamanho, taxa = QUALIDADES_VIDEO.get(d.get("q"), QUALIDADES_VIDEO["normal"])
    tamanho = min(tamanho, 1280)
    s, erro, codigo = abrir_scrcpy(aparelho, tamanho, taxa, "i-frame-interval:int=2", True, d.get("s"))
    if s is None:
        registrar("site", d.get("u", "?"), f"Tela ao vivo (iPhone) de {aparelho['nome']}", False, erro)
        return jsonify({"erro": erro}), codigo
    registrar("site", d.get("u", "?"), f"Abriu a tela de {aparelho['nome']} em tempo real (modo celular)", True)
    conv = subprocess.Popen([exe, "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay", "-threads", "1",
                             "-probesize", "32", "-analyzeduration", "0", "-f", "h264", "-i", "pipe:0",
                             "-fps_mode", "passthrough", "-q:v", "6", "-f", "mjpeg", "pipe:1"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=SEM_JANELA, bufsize=0)

    def bombear():  # TV -> ffmpeg
        try:
            conv.stdin.write(s["primeiro"])
            while True:
                pedaco = s["sock"].recv(131072)
                if not pedaco:
                    break
                conv.stdin.write(pedaco)
        except (OSError, ValueError):
            pass
        finally:
            try:
                conv.stdin.close()
            except OSError:
                pass
    threading.Thread(target=bombear, daemon=True).start()

    def transmitir():  # ffmpeg -> navegador, uma imagem JPEG por quadro
        buf = b""
        try:
            while True:
                pedaco = conv.stdout.read1(262144) if hasattr(conv.stdout, "read1") else os.read(conv.stdout.fileno(), 262144)
                if not pedaco:
                    break
                buf += pedaco
                ultimo = None
                while True:
                    ini = buf.find(b"\xff\xd8")
                    fim = buf.find(b"\xff\xd9", ini + 2) if ini >= 0 else -1
                    if ini < 0 or fim < 0:
                        break
                    ultimo = buf[ini:fim + 2]
                    buf = buf[fim + 2:]
                if ultimo:  # se chegaram vários de uma vez, manda só o mais novo (menos atraso)
                    yield (b"--quadro\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(ultimo)).encode() +
                           b"\r\n\r\n" + ultimo + b"\r\n")
                if len(buf) > 4_000_000:
                    buf = b""
        except (OSError, ValueError):
            pass
        finally:
            try:
                conv.kill()
            except OSError:
                pass
            s["fechar"]()

    return app.response_class(transmitir(), mimetype="multipart/x-mixed-replace; boundary=quadro",
                              headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


ARQ_DIAG_TELA = PASTA_DADOS / "diagnostico_tela.jsonl"


@app.route("/api/diagnostico-tela", methods=["POST"])
@exige_admin
def diagnostico_tela():
    """O site manda como a tela ao vivo está indo (ajuda a achar problema no celular)."""
    d = request.get_json(silent=True) or {}
    linha = json.dumps({"t": time.time(), "u": request.usuario, "ua": request.headers.get("User-Agent", "")[:160],
                        "d": d}, ensure_ascii=False)[:4000]
    try:
        if ARQ_DIAG_TELA.exists() and ARQ_DIAG_TELA.stat().st_size > 500_000:
            ARQ_DIAG_TELA.unlink()
        with open(ARQ_DIAG_TELA, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except OSError:
        pass
    return jsonify({"ok": True})


# ---------- Tela ao vivo "rápida" pro celular: o servidor decodifica e manda só a imagem mais nova ----------
sessoes_jpeg = {}  # sessao -> {"quadro": bytes, "n": int, "visto": t, "erro": str, "parar": fn, "evento": Condition}


def _rodar_sessao_jpeg(sessao, aparelho, tamanho, taxa, usuario):
    estado = sessoes_jpeg[sessao]
    t_ini = time.time()
    usar_av = tem_av()
    exe = "" if usar_av else achar_ffmpeg()
    if not usar_av:
        threading.Thread(target=instalar_av, daemon=True).start()
        if not exe:
            threading.Thread(target=instalar_ffmpeg, daemon=True).start()
            estado["erro"] = "O servidor ainda está preparando o conversor de vídeo (1 a 2 minutos). Tente de novo já já."
            return
    s, erro, _codigo = abrir_fonte(aparelho, tamanho, taxa, "i-frame-interval:int=2", True, sessao, formato="pacotes",
                                   qualidade=estado.get("qualidade", "rapida"), usuario=usuario,
                                   monitor=estado.get("monitor", 0))
    if s is None:
        estado["erro"] = erro
        diag_tela_servidor(sessao=sessao, modo="imagens", erro=erro)
        return
    registrar("site", usuario, f"Abriu a tela de {aparelho['nome']} em tempo real (modo celular)", True)
    motivo = "?"
    leitor = LeitorPacotes()
    conv = None

    def publicar(jpeg):
        with estado["evento"]:
            estado["quadro"] = jpeg
            estado["n"] += 1
            if estado["n"] == 1:
                estado["primeiro_s"] = round(time.time() - t_ini, 2)
            estado["evento"].notify_all()

    def vigiar():  # ninguém pedindo imagem há 15 s: desliga (a pessoa fechou o site)
        while sessao in sessoes_jpeg:
            time.sleep(3)
            if time.time() - estado["visto"] > 15:
                estado["motivo"] = "ninguém pediu imagem há 15 s"
                parar_sessao_jpeg(sessao)
    threading.Thread(target=vigiar, daemon=True).start()
    if usar_av:
        import av
        from fractions import Fraction
        dec = av.CodecContext.create("h264", "r")
        enc = {}

        def para_jpeg(quadro):
            c = enc.get((quadro.width, quadro.height))
            if c is None:
                c = av.CodecContext.create("mjpeg", "w")
                c.width, c.height = quadro.width, quadro.height
                c.pix_fmt = "yuvj420p"
                c.time_base = Fraction(1, 30)
                c.flags = c.flags | 2  # qualidade fixa (qscale)
                c.global_quality = 6 * 118
                enc.clear()
                enc[(quadro.width, quadro.height)] = c
            return b"".join(bytes(p) for p in c.encode(quadro.reformat(format="yuvj420p")))
        estado["parar"] = s["fechar"]
    else:
        conv = subprocess.Popen([exe, "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay", "-threads", "1",
                                 "-probesize", "32", "-analyzeduration", "1", "-f", "h264", "-i", "pipe:0",
                                 "-fps_mode", "passthrough", "-q:v", "6", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=SEM_JANELA, bufsize=0)
        estado["parar"] = lambda: (conv.kill(), s["fechar"]())

        def ler_conv():
            buf = b""
            try:
                while sessao in sessoes_jpeg:
                    pedaco = os.read(conv.stdout.fileno(), 262144)
                    if not pedaco:
                        break
                    buf += pedaco
                    while True:
                        ini = buf.find(b"\xff\xd8")
                        fim = buf.find(b"\xff\xd9", ini + 2) if ini >= 0 else -1
                        if ini < 0 or fim < 0:
                            break
                        publicar(buf[ini:fim + 2])
                        buf = buf[fim + 2:]
                    if len(buf) > 4_000_000:
                        buf = b""
            except OSError:
                pass
        threading.Thread(target=ler_conv, daemon=True).start()
    config = b""
    quadros_tv = 0
    try:
        pedaco = s["primeiro"]
        while sessao in sessoes_jpeg:
            if not pedaco:
                pedaco = s["sock"].recv(262144)
                if not pedaco:
                    motivo = "a TV parou de mandar vídeo"
                    break
            pacotes = leitor.alimentar(pedaco)
            pedaco = b""
            ultimo = None
            for tipo, _pts, dados in pacotes:
                if tipo == "sessao":
                    continue
                if tipo == "config":
                    config = dados
                    continue
                quadros_tv += 1
                if config:
                    dados, config = config + dados, b""
                if conv is not None:
                    conv.stdin.write(dados + b"\x00\x00\x00\x01\x09\xf0")  # fim do quadro: o ffmpeg solta na hora
                    continue
                try:
                    for q in dec.decode(av.Packet(dados)):
                        ultimo = q
                except Exception:  # quadro estragado: espera o próximo
                    pass
            if ultimo is not None:
                publicar(para_jpeg(ultimo))  # só a imagem mais nova vira JPEG
        else:
            motivo = estado.get("motivo") or "parou"
    except (OSError, ValueError) as e:
        motivo = f"erro: {e}"
    diag_tela_servidor(sessao=sessao, modo="imagens", conversor="pyav" if usar_av else "ffmpeg", motivo=motivo,
                       quadros_tv=quadros_tv, imagens=estado["n"], primeira_imagem_s=estado.get("primeiro_s"),
                       tempos=s.get("tempos"), tam=leitor.tam, duracao_s=round(time.time() - t_ini, 1),
                       avisos_tv=list(s["avisos"])[-5:])
    if sessao in sessoes_jpeg and not estado["n"]:
        estado["erro"] = "A TV não mandou imagem (" + motivo + ")."
    parar_sessao_jpeg(sessao, manter_erro=True)


def parar_sessao_jpeg(sessao, manter_erro=False):
    estado = sessoes_jpeg.get(sessao)
    if not estado:
        return
    if not manter_erro or not estado.get("erro"):
        sessoes_jpeg.pop(sessao, None)
    else:
        estado["fim"] = True
    try:
        if estado.get("parar"):
            estado["parar"]()
    except OSError:
        pass
    with estado["evento"]:
        estado["evento"].notify_all()


@app.route("/api/dispositivos/<id_disp>/tela-rapida", methods=["POST"])
@exige_admin
def iniciar_tela_rapida(id_disp):
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    tamanho, taxa = QUALIDADES_VIDEO.get(request.args.get("qualidade", ""), QUALIDADES_VIDEO["rapida"])
    tamanho = min(tamanho, 1280)
    sessao = secrets.token_hex(8)
    sessoes_jpeg[sessao] = {"quadro": b"", "n": 0, "visto": time.time(), "erro": "", "parar": None,
                            "evento": threading.Condition(), "aparelho": id_disp,
                            "qualidade": request.args.get("qualidade", "rapida"), "monitor": request.args.get("monitor", 0)}
    threading.Thread(target=_rodar_sessao_jpeg, args=(sessao, aparelho, tamanho, taxa, request.usuario), daemon=True).start()
    return jsonify({"sessao": sessao})


@app.route("/api/tela-rapida/<sessao>/quadro")
@exige_admin
def quadro_tela_rapida(sessao):
    """Devolve a imagem mais nova (espera até 3 s por uma mais nova que 'depois')."""
    estado = sessoes_jpeg.get(sessao)
    if estado is None:
        return jsonify({"erro": "sessão encerrada"}), 410
    estado["visto"] = time.time()
    try:
        depois = int(request.args.get("depois", 0))
    except ValueError:
        depois = 0
    with estado["evento"]:
        estado["evento"].wait_for(lambda: estado["n"] > depois or estado.get("erro") or estado.get("fim"), timeout=3)
    if estado.get("erro"):
        sessoes_jpeg.pop(sessao, None)
        return jsonify({"erro": estado["erro"]}), 502
    if not estado["quadro"]:
        return ("", 204)
    return app.response_class(estado["quadro"], mimetype="image/jpeg",
                              headers={"Cache-Control": "no-store", "X-Quadro": str(estado["n"]),
                                       "Access-Control-Expose-Headers": "X-Quadro"})


@app.route("/api/tela-rapida/<sessao>/parar", methods=["POST"])
@exige_admin
def parar_tela_rapida(sessao):
    parar_sessao_jpeg(sessao)
    return jsonify({"ok": True})


# ---------- Quando uma TV não responde, procura ela de novo na rede (o IP pode ter mudado) ----------
reprocura = {"ultima": 0.0, "rodando": False}


def reprocurar_em_fundo(aparelho):
    if aparelho.get("tipo") != "tv" or reprocura["rodando"] or time.time() - reprocura["ultima"] < 180:
        return
    reprocura.update(rodando=True, ultima=time.time())

    def rodar():
        try:
            _encontrados, atualizados, _sem_par = procurar_tvs()
            for a in atualizados:
                registrar("servidor", "servidor", f"IP atualizado: {a}", True)
        except Exception as erro:
            print("Procurar TVs:", erro)
        finally:
            reprocura["rodando"] = False
    threading.Thread(target=rodar, daemon=True).start()


@app.route("/api/controle-rapido/<sessao>", methods=["POST"])
@exige_admin
def controle_rapido(sessao):
    """Toques, arrastos, teclas e texto direto pelo canal do scrcpy (sem abrir o adb a cada toque)."""
    s_ = sessoes_controle.get(sessao)
    if s_ is None:
        return jsonify({"erro": "sessão encerrada"}), 410
    eventos = (request.get_json(silent=True) or {}).get("eventos") or []
    if s_.get("agente"):
        lista = eventos_para_agente(eventos, s_.get("tam"))
        if lista:
            try:
                s_["agente"].enviar({"t": "eventos", "sessao": sessao, "eventos": lista})
            except (OSError, ConnectionError):
                sessoes_controle.pop(sessao, None)
                return jsonify({"erro": "sessão encerrada"}), 410
        return jsonify({"ok": True})
    pacote = b""
    for e in eventos[:60]:
        tipo = e.get("t")
        try:
            if tipo in ("down", "move", "up"):
                acao = {"down": 0, "up": 1, "move": 2}[tipo]
                w, h = int(e["w"]), int(e["h"])
                x, y = max(0, min(w - 1, int(e["x"]))), max(0, min(h - 1, int(e["y"])))
                real = s_.get("tam")
                if real and (w, h) != tuple(real):  # a TV ignora o toque se o tamanho não for exatamente o do vídeo
                    if 0 <= w - real[0] < 16 and 0 <= h - real[1] < 16:  # decodificador com borda extra: mesmo pixel
                        x, y = min(x, real[0] - 1), min(y, real[1] - 1)
                    else:
                        x, y = min(real[0] - 1, round(x * real[0] / max(1, w))), min(real[1] - 1, round(y * real[1] / max(1, h)))
                    w, h = real
                pressao = 0 if tipo == "up" else 0xFFFF
                # INJECT_TOUCH_EVENT: tipo, ação, ponteiro, x, y, largura, altura, pressão, botão da ação, botões
                pacote += struct.pack(">BBqiiHHHii", 2, acao, -2, x, y, w, h, pressao, 0, 0)  # -2 = dedo
            elif tipo == "tecla":
                codigo = TECLAS.get(str(e.get("k")))
                if codigo is None:
                    continue
                for acao in (0, 1):  # aperta e solta
                    pacote += struct.pack(">BBiii", 0, acao, codigo, 0, 0)
            elif tipo == "keycode":
                codigo = int(e.get("k"))
                if not 0 < codigo < 400:
                    continue
                for acao in (0, 1):
                    pacote += struct.pack(">BBiii", 0, acao, codigo, 0, 0)
            elif tipo == "texto":
                t = str(e.get("v", ""))[:300].encode("utf-8")
                pacote += struct.pack(">BI", 1, len(t)) + t
        except (KeyError, ValueError, TypeError, struct.error):
            continue
    if pacote:
        try:
            with s_["trava"]:
                s_["sock"].sendall(pacote)
        except OSError:
            sessoes_controle.pop(sessao, None)
            return jsonify({"erro": "sessão encerrada"}), 410
    return jsonify({"ok": True})


# ---------- Acesso remoto: o programa da Casa Conectada nos computadores e celulares ("agentes") ----------
import queue  # noqa: E402
try:
    import agente as agente_mod  # noqa: E402
except ImportError:
    # o agente.py sumiu (antivírus, cópia pela metade...)
    print("Falta o arquivo agente.py. Buscando de novo no PC principal...")
    if "agente.py" not in consertar_arquivos_faltando():
        print("\nNão deu pra buscar sozinho. Abra o site do PC principal e entre em /consertar")
        raise
    print("Pronto, o agente.py voltou.")
    import agente as agente_mod  # noqa: E402

ARQ_AGENTES = PASTA_DADOS / "agentes.json"  # id do aparelho -> {"token": hash, "so": ..., "desde": ...}
ARQ_ACESSO_REMOTO = PASTA_DADOS / "acesso_remoto.json"  # deste computador: {"sem_pedir": bool}
# computador/celular: (lado maior, bits por segundo, quadros por segundo)
QUALIDADES_AGENTE = {"fluida": (960, 2_500_000, 30), "rapida": (1280, 4_000_000, 30),
                     "normal": (1600, 6_000_000, 30), "alta": (1920, 10_000_000, 30)}
agentes_vivos = {}  # id do aparelho -> AgenteVivo
codigos_pareamento = {}  # "123456" -> {"id", "nome", "tipo", "expira", "por"}
tentativas_codigo = {}
trava_agentes = threading.Lock()


class FilaVideo:
    """Imita um socket pra quem assiste o vídeo de um agente. Se quem assiste ficar pra trás
    (internet lenta), joga fora o atrasado e recomeça do próximo quadro inteiro."""

    def __init__(self, pedir_chave):
        self.q = queue.Queue()
        self.bytes = 0
        self.pulando = False
        self.pedir_chave = pedir_chave
        self.trava = threading.Lock()

    def colocar(self, pacote):
        if pacote is None:
            self.q.put(None)
            return
        inteiro = bool(pacote[0] & 0xE0)  # sessão, configuração ou quadro-chave
        with self.trava:
            if self.bytes > 6_000_000:
                while True:
                    try:
                        if self.q.get_nowait() is None:
                            self.q.put(None)
                            break
                    except queue.Empty:
                        break
                self.bytes, self.pulando = 0, True
                try:
                    self.pedir_chave()
                except (OSError, ConnectionError):
                    pass
            if self.pulando:
                if not inteiro:
                    return
                self.pulando = False
            self.bytes += len(pacote)
        self.q.put(pacote)

    def recv(self, _n=0, espera=None):
        try:
            b = self.q.get(timeout=espera)
        except queue.Empty:
            return None
        if b is None:
            self.q.put(None)
            return b""
        with self.trava:
            self.bytes -= len(b)
        return b

    def settimeout(self, _t):
        pass


class AgenteVivo:
    def __init__(self, ws, id_aparelho, ola, ip):
        self.ws, self.id, self.ola, self.ip = ws, id_aparelho, ola, ip
        self.desde = self.visto = time.time()
        self.pendentes = {}  # sessão -> {"evento", "resposta", "fila"}
        self.filas = {}  # sessão -> FilaVideo
        self.respostas = {}  # pedido -> {"evento", "msg"}
        self.status = {}
        self.ultimo_fim = ""
        self.trava = threading.Lock()

    def enviar(self, obj):
        self.ws.enviar_json(obj)

    def perguntar(self, msg, espera=8):
        pedido = secrets.token_hex(6)
        caixa = {"evento": threading.Event(), "msg": None}
        self.respostas[pedido] = caixa
        try:
            self.enviar({**msg, "pedido": pedido})
            caixa["evento"].wait(espera)
        finally:
            self.respostas.pop(pedido, None)
        return caixa["msg"]

    def tratar(self, msg):
        t = msg.get("t")
        sessao = str(msg.get("sessao", ""))
        if t in ("aceito", "recusado"):
            p = self.pendentes.pop(sessao, None)
            if p is None:
                if t == "aceito":
                    self.enviar({"t": "parar", "sessao": sessao})
                return
            if t == "aceito":
                with self.trava:
                    for sid, fila in list(self.filas.items()):  # um de cada vez: a sessão velha acaba
                        fila.colocar(None)
                        self.filas.pop(sid, None)
                    self.filas[sessao] = p["fila"]
            p["resposta"] = msg
            p["evento"].set()
        elif t == "fim":
            self.ultimo_fim = str(msg.get("motivo", ""))[:200]
            fila = self.filas.pop(sessao, None)
            if fila:
                fila.colocar(None)
            diag_tela_servidor(sessao=sessao, modo="agente", aparelho=self.id, motivo=self.ultimo_fim)
        elif t == "sessao_info":
            diag_tela_servidor(sessao=sessao, modo="agente", aparelho=self.id,
                               **{k: msg.get(k) for k in ("codificador", "tela", "video")})
        elif t == "status":
            self.status = {k: v for k, v in msg.items() if k != "t"}
        elif msg.get("pedido") in self.respostas:
            caixa = self.respostas[msg["pedido"]]
            caixa["msg"] = msg
            caixa["evento"].set()


def prova_da_casa(nonce):
    return hmac.new(_K_MAC, b"agente:" + str(nonce).encode(), hashlib.sha256).hexdigest()


def _hash_token(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def autenticar_agente(ola, nonce, ip_remoto):
    """Devolve (aparelho, token_novo, erro, esquecer)."""
    ip = ip_valido(str(ola.get("ip", ""))) or (ip_remoto if ip_remoto and not ip_remoto.startswith("127.") else "")
    so = str(ola.get("so", ""))[:20]
    modelo = str(ola.get("modelo", ""))[:60]
    if ola.get("casa"):  # outro servidor da casa (ou este mesmo): prova com a chave da casa
        if not hmac.compare_digest(str(ola["casa"]), prova_da_casa(nonce)):
            return None, "", "chave da casa diferente", False
        host = re.sub(r"[^\w\-. ]", "", str(ola.get("host", "")))[:40] or "computador"
        with trava_arquivos:
            lista = ler_json(ARQ_DISPOSITIVOS, [])
            d = next((x for x in lista if x.get("agente_host") == host), None)
            if d is None and ip:
                d = next((x for x in lista if x.get("ip") == ip and x.get("tipo") in ("notebook", "servidor")), None)
            if d is None:
                d = {"id": "pc-" + secrets.token_hex(4), "nome": f"Notebook {host}"[:40], "tipo": "notebook",
                     "ip": ip or "127.0.0.1", "mac": ""}
                lista.append(d)
            d.update(agente="casa", agente_host=host, so=so, modelo=modelo or d.get("modelo", ""))
            if ip:
                d["ip"] = ip
            salvar_json(ARQ_DISPOSITIVOS, lista)
        return d, "", "", False
    agentes = ler_json(ARQ_AGENTES, {})
    if ola.get("token"):
        id_ = str(ola.get("id", ""))
        reg = agentes.get(id_)
        if not reg or not hmac.compare_digest(reg.get("token", ""), _hash_token(ola["token"])):
            return None, "", "Este aparelho foi tirado do site. Adicione de novo em Acesso remoto.", True
        d = achar_dispositivo(id_)
        if d is None:
            return None, "", "O aparelho foi apagado do site. Adicione de novo em Acesso remoto.", True
        with trava_arquivos:
            lista = ler_json(ARQ_DISPOSITIVOS, [])
            for x in lista:
                if x.get("id") == id_:
                    x.update(so=so, modelo=modelo or x.get("modelo", ""), agente="app")
                    if ip:
                        x["ip"] = ip
                    d = x
            salvar_json(ARQ_DISPOSITIVOS, lista)
        return d, "", "", False
    codigo = re.sub(r"\D", "", str(ola.get("codigo", "")))
    agora = time.time()
    tentativas = [t for t in tentativas_codigo.get(ip_remoto, []) if agora - t < 600]
    if len(tentativas) >= 10:
        return None, "", "Muitas tentativas. Espere 10 minutos.", False
    tentativas_codigo[ip_remoto] = tentativas + [agora]
    c = codigos_pareamento.get(codigo)
    if not c or c["expira"] < agora:
        return None, "", "Código errado ou vencido. Gere outro no site (Acesso remoto > Adicionar aparelho).", False
    codigos_pareamento.pop(codigo, None)
    token = secrets.token_urlsafe(32)
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        d = next((x for x in lista if c.get("id") and x.get("id") == c["id"]), None)
        if d is None:
            d = {"id": secrets.token_hex(4), "nome": (c.get("nome") or modelo or "Aparelho")[:40],
                 "tipo": c.get("tipo") or ("celular" if so == "android" else "notebook"), "ip": ip or "", "mac": ""}
            lista.append(d)
        d.update(agente="app", so=so, modelo=modelo or d.get("modelo", ""))
        if ip:
            d["ip"] = ip
        salvar_json(ARQ_DISPOSITIVOS, lista)
        agentes = ler_json(ARQ_AGENTES, {})
        agentes[d["id"]] = {"token": _hash_token(token), "so": so, "modelo": modelo, "desde": int(agora)}
        salvar_json(ARQ_AGENTES, agentes)
    registrar("site", c.get("por", ""), f"Acesso remoto: {d['nome']} foi adicionado", True)
    return d, token, "", False


def atender_agente(ws, ip_remoto):
    ws.sock.settimeout(20)
    nonce = secrets.token_hex(16)
    ws.enviar_json({"t": "desafio", "nonce": nonce, "servidor": socket.gethostname()})
    _op, dados = ws.receber()
    ola = json.loads(dados)
    aparelho, token, erro, esquecer = autenticar_agente(ola, nonce, ip_remoto)
    if aparelho is None:
        ws.enviar_json({"t": "recusado", "erro": erro, "esquecer": esquecer})
        return
    ag = AgenteVivo(ws, aparelho["id"], ola, ip_remoto)
    with trava_agentes:
        antigo = agentes_vivos.get(aparelho["id"])
        agentes_vivos[aparelho["id"]] = ag
    if antigo:
        antigo.ws.fechar()
    resposta = {"t": "bem_vindo", "id": aparelho["id"], "nome": aparelho["nome"]}
    if token:
        resposta["token"] = token
    ws.enviar_json(resposta)
    ws.sock.settimeout(90)
    try:
        while True:
            op, dados = ws.receber()
            ag.visto = time.time()
            if op == 2:
                if dados[:1] == b"\x01" and len(dados) > 9:
                    fila = ag.filas.get(dados[1:9].hex())
                    if fila:
                        fila.colocar(dados[9:])
                continue
            try:
                msg = json.loads(dados)
            except ValueError:
                continue
            if isinstance(msg, dict):
                ag.tratar(msg)
    finally:
        with trava_agentes:
            if agentes_vivos.get(aparelho["id"]) is ag:
                del agentes_vivos[aparelho["id"]]
        for fila in list(ag.filas.values()):
            fila.colocar(None)
        for p in list(ag.pendentes.values()):
            p["resposta"] = {"t": "recusado", "motivo": "O aparelho desconectou."}
            p["evento"].set()


@app.route("/api/agente", websocket=True)  # o Werkzeug só deixa WebSocket entrar em rota marcada
def rota_agente():
    """O programa da Casa Conectada nos aparelhos liga aqui (WebSocket) e fica esperando pedidos."""
    sock = request.environ.get("werkzeug.socket")
    chave = request.headers.get("Sec-WebSocket-Key", "")
    if sock is None or not chave or "websocket" not in request.headers.get("Upgrade", "").lower():
        return jsonify({"erro": "Aqui é só pro programa da Casa Conectada (WebSocket)."}), 400
    sock.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Accept: {agente_mod.aceite_ws(chave)}\r\n\r\n").encode())
    ws = agente_mod.ConexaoWS(sock)
    ip = request.headers.get("CF-Connecting-IP") or request.remote_addr or ""
    try:
        atender_agente(ws, ip)
    except (ConnectionError, OSError, ValueError):
        pass
    finally:
        ws.fechar()

    class FimWS(app.response_class):
        def __call__(self, *a, **k):
            raise ConnectionError("WebSocket terminou")  # o servidor do Flask entende e só fecha
    return FimWS()


def nome_de_usuario(usuario):
    info = ler_usuarios().get(usuario) or {}
    return (info.get("nome") or usuario or "Alguém")[:40]


def ajustar_ponto(x, y, w, h, real):
    """Ponto mandado pelo site (no tamanho que o navegador viu) -> no tamanho real do vídeo."""
    w, h = max(1, int(w)), max(1, int(h))
    x, y = max(0, min(w - 1, int(x))), max(0, min(h - 1, int(y)))
    if real and (w, h) != tuple(real):
        if 0 <= w - real[0] < 16 and 0 <= h - real[1] < 16:
            x, y = min(x, real[0] - 1), min(y, real[1] - 1)
        else:
            x, y = min(real[0] - 1, round(x * real[0] / w)), min(real[1] - 1, round(y * real[1] / h))
        w, h = real
    return x, y, w, h


def abrir_agente(aparelho, qualidade, sessao, usuario, monitor=0):
    ag = agentes_vivos.get(aparelho["id"])
    if ag is None:
        return None, ("Esse aparelho está sem o programa da Casa Conectada ligado "
                      "(ou está desligado / fora da rede)."), 502
    tamanho, taxa, fps = QUALIDADES_AGENTE.get(qualidade, QUALIDADES_AGENTE["rapida"])
    t0 = time.time()
    fila = FilaVideo(lambda: ag.enviar({"t": "idr"}))
    espera = {"evento": threading.Event(), "resposta": None, "fila": fila}
    ag.pendentes[sessao] = espera
    try:
        ag.enviar({"t": "iniciar", "sessao": sessao, "quem": nome_de_usuario(usuario), "tamanho": tamanho,
                   "taxa": taxa, "fps": fps, "monitor": int(monitor or 0)})
    except (OSError, ConnectionError):
        ag.pendentes.pop(sessao, None)
        return None, "O aparelho acabou de desconectar.", 502
    if not espera["evento"].wait(45):
        ag.pendentes.pop(sessao, None)
        return None, "Ninguém aceitou o acesso no aparelho a tempo (o pedido aparece na tela dele).", 504
    resposta = espera["resposta"] or {}
    if resposta.get("t") != "aceito":
        return None, str(resposta.get("motivo") or "O acesso foi recusado no aparelho."), 403
    t_aceito = time.time() - t0
    primeiro = fila.recv(espera=15)
    if not primeiro:
        ag.filas.pop(sessao, None)
        try:
            ag.enviar({"t": "parar", "sessao": sessao})
        except (OSError, ConnectionError):
            pass
        return None, "O aparelho aceitou, mas não mandou a imagem. " + ag.ultimo_fim, 502
    tam = None
    if primeiro[0] & 0x80 and len(primeiro) >= 12:
        tam = (int.from_bytes(primeiro[4:8], "big"), int.from_bytes(primeiro[8:12], "big"))
    avisos = deque(maxlen=20)
    sessoes_controle[sessao] = {"agente": ag, "trava": threading.Lock(), "aparelho": aparelho["id"], "tam": tam,
                                "avisos": avisos}

    def fechar():
        sessoes_controle.pop(sessao, None)
        f = ag.filas.pop(sessao, None)
        if f:
            f.colocar(None)
        try:
            ag.enviar({"t": "parar", "sessao": sessao})
        except (OSError, ConnectionError):
            pass
    return {"sock": fila, "primeiro": b"h264" + primeiro, "fechar": fechar, "controle": True, "tam": tam,
            "avisos": avisos, "tempos": {"aceito": round(t_aceito, 2), "primeiro": round(time.time() - t0, 2)}}, "", 200


def abrir_fonte(aparelho, tamanho, taxa, opcoes, com_controle, sessao, formato="pacotes", qualidade="rapida",
                usuario="", monitor=0):
    """Vídeo ao vivo de qualquer aparelho: TV pelo ADB (scrcpy) ou computador/celular pelo programa da casa."""
    if aparelho.get("agente"):
        if formato == "cru":
            return None, "Recarregue a página (o site está numa versão antiga).", 400
        return abrir_agente(aparelho, qualidade, sessao, usuario, monitor)
    return abrir_scrcpy(aparelho, tamanho, taxa, opcoes, com_controle, sessao, formato=formato)


TIPOS_EVENTO_AGENTE = {"down", "move", "up", "mouse", "roda", "pctecla", "texto", "atalho", "tecla", "keycode"}


def eventos_para_agente(eventos, real):
    lista = []
    for e in eventos[:80]:
        if not isinstance(e, dict) or e.get("t") not in TIPOS_EVENTO_AGENTE:
            continue
        try:
            t = e["t"]
            if t in ("down", "move", "up", "mouse"):
                x, y, w, h = ajustar_ponto(e["x"], e["y"], e["w"], e["h"], real)
                ev = {"t": t, "x": x, "y": y, "w": w, "h": h}
                if t == "mouse":
                    ev.update(a=str(e.get("a", "move"))[:5], b=int(e.get("b", 0)))
            elif t == "roda":
                ev = {"t": t, "dy": max(-2400, min(2400, int(e.get("dy", 0)))), "dx": max(-2400, min(2400, int(e.get("dx", 0))))}
            elif t == "pctecla":
                ev = {"t": t, "code": str(e.get("code", ""))[:30], "key": str(e.get("key", ""))[:8], "down": bool(e.get("down"))}
            elif t == "texto":
                ev = {"t": t, "v": str(e.get("v", ""))[:500]}
            elif t == "atalho":
                ev = {"t": t, "nome": str(e.get("nome", ""))[:30]}
            else:
                ev = {"t": t, "k": str(e.get("k", ""))[:30]}
            lista.append(ev)
        except (KeyError, ValueError, TypeError):
            continue
    return lista


def alvos_do_agente():
    """Pra quais servidores da casa o programa deste computador liga (ele mesmo + os outros)."""
    eu = ip_da_rede()
    alvos = [f"http://127.0.0.1:{PORTA}"]
    cfg = config_atualiza()
    for url in (cfg.get("hub_url", ""), cfg.get("origem", "")):
        url = (url or "").rstrip("/")
        if url and eu not in url and url not in alvos:
            alvos.append(url)
    for ip in list(contatos_sync):
        url = f"http://{ip}:{PORTA}"
        if ip != eu and url not in alvos:
            alvos.append(url)
    return alvos


conexoes_agente_local = {}


def preparar_video_aqui():
    """Garante o componente de vídeo (o Python do Windows 7 vem sem). Tenta a internet e depois os servidores da casa."""
    import componentes
    componentes.preparar_video(PASTA_DADOS / "componentes",
                               [u + "/api/componentes/video" for u in alvos_do_agente() if "127.0.0.1" not in u])


@app.route("/api/componentes/video")
def rota_componente_video():
    """Entrega pro notebook antigo da casa o componente de vídeo oficial (só na rede de casa; ele confere o sha256)."""
    import componentes
    try:
        return send_file(componentes.guardar_para_a_casa(PASTA_DADOS / "componentes"), mimetype="application/octet-stream")
    except (RuntimeError, OSError) as erro:
        return jsonify({"erro": str(erro)}), 502


def laco_agente_local():
    """Este computador também aparece no Acesso remoto (mostra a tela dele quando alguém pede e o dono deixa)."""
    time.sleep(4)
    if sys.platform == "win32":
        def adiantar():  # já deixa pronto, pra não fazer ninguém esperar na hora do acesso
            try:
                preparar_video_aqui()
            except Exception as erro:
                print("Ver a tela deste computador pelo site:", erro)
        threading.Thread(target=adiantar, daemon=True).start()

    def sem_pedir():
        return bool(ler_json(ARQ_ACESSO_REMOTO, {}).get("sem_pedir"))

    def ao_config(msg):
        if "sem_pedir" in msg:
            salvar_json(ARQ_ACESSO_REMOTO, {"sem_pedir": bool(msg["sem_pedir"])})
    while True:
        try:
            info = agente_mod.info_deste_computador()
            info["ip"] = ip_da_rede()
            for url in alvos_do_agente():
                if url not in conexoes_agente_local:
                    c = agente_mod.ConexaoAgente(url, {"tipo": "casa", "prova": prova_da_casa}, info,
                                                 {"sem_pedir": sem_pedir, "ao_config": ao_config,
                                                  "preparar_video": preparar_video_aqui})
                    conexoes_agente_local[url] = c
                    threading.Thread(target=c.rodar_para_sempre, daemon=True).start()
        except Exception as erro:
            print("Acesso remoto (este computador):", erro)
        time.sleep(60)


def aparelho_remoto_info(d):
    ag = agentes_vivos.get(d["id"])
    via = "agente" if d.get("agente") else ("adb" if d.get("tipo") in ("tv", "celular") and d.get("so") not in ("ios", "android") else "")
    online = bool(ag) if via == "agente" else (aparelho_respondendo(d) if via == "adb" else False)
    info = {"id": d["id"], "nome": d.get("nome", ""), "tipo": d.get("tipo", "outro"), "ip": d.get("ip", ""),
            "so": d.get("so") or ("android" if via == "adb" else ""), "modelo": d.get("modelo", ""), "via": via,
            "online": online, "agente": d.get("agente", ""), "sem_pedir": bool(d.get("sem_pedir"))}
    if ag:
        info["recursos"] = ag.ola.get("recursos", [])
        info["monitores"] = ag.ola.get("monitores", [])
        info["status"] = ag.status
        info["versao"] = ag.ola.get("versao", "")
    elif via == "adb":
        info["recursos"] = ["tela", "toque", "teclas", "texto", "arquivos"]
    return info


@app.route("/api/remoto/aparelhos")
@exige_admin
def remoto_aparelhos():
    lista = listar_dispositivos_salvos()
    with ThreadPoolExecutor(max_workers=8) as pool:
        infos = list(pool.map(aparelho_remoto_info, lista))
    return jsonify({"aparelhos": infos, "endereco": f"{ip_da_rede()}:{PORTA}",
                    "fora": estado_tunel.get("url", "") if tunel_rodando() else "",
                    "apk": (PASTA_SITE / "casa-acesso.apk").is_file()})


@app.route("/api/remoto/parear", methods=["POST"])
@exige_admin
def remoto_parear():
    d = request.get_json(silent=True) or {}
    id_ = str(d.get("id", ""))
    if id_ and achar_dispositivo(id_) is None:
        return jsonify({"erro": "Aparelho não encontrado."}), 404
    nome = str(d.get("nome", "")).strip()[:40]
    tipo = str(d.get("tipo", "celular"))
    if tipo not in TIPOS:
        tipo = "celular"
    agora = time.time()
    for k in [k for k, v in codigos_pareamento.items() if v["expira"] < agora]:
        codigos_pareamento.pop(k, None)
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    codigos_pareamento[codigo] = {"id": id_, "nome": nome, "tipo": tipo, "expira": agora + 900, "por": request.usuario}
    return jsonify({"codigo": codigo, "expira_em": 900, "endereco": f"{ip_da_rede()}:{PORTA}",
                    "fora": estado_tunel.get("url", "") if tunel_rodando() else ""})


@app.route("/api/remoto/<id_disp>/esquecer", methods=["POST"])
@exige_admin
def remoto_esquecer(id_disp):
    with trava_arquivos:
        agentes = ler_json(ARQ_AGENTES, {})
        agentes.pop(id_disp, None)
        salvar_json(ARQ_AGENTES, agentes)
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        for x in lista:
            if x.get("id") == id_disp:
                for k in ("agente", "agente_host", "sem_pedir"):
                    x.pop(k, None)
        salvar_json(ARQ_DISPOSITIVOS, lista)
    ag = agentes_vivos.pop(id_disp, None)
    if ag:
        ag.ws.fechar()
    registrar("site", request.usuario, f"Acesso remoto: tirou o aparelho {id_disp}", True)
    return jsonify({"ok": True})


@app.route("/api/remoto/<id_disp>/sem-pedir", methods=["POST"])
@exige_admin
def remoto_sem_pedir(id_disp):
    """Só pros computadores da casa (com o Casa Conectada): entrar sem precisar aceitar na tela."""
    ligado = bool((request.get_json(silent=True) or {}).get("ligado"))
    d = achar_dispositivo(id_disp)
    if d is None or d.get("agente") != "casa":
        return jsonify({"erro": "Isso só vale pros computadores da casa. No celular, quem decide é o dono."}), 400
    ag = agentes_vivos.get(id_disp)
    if ag is None:
        return jsonify({"erro": "O computador está desligado ou sem o Casa Conectada aberto."}), 502
    ag.enviar({"t": "config", "sem_pedir": ligado})
    with trava_arquivos:
        lista = ler_json(ARQ_DISPOSITIVOS, [])
        for x in lista:
            if x.get("id") == id_disp:
                x["sem_pedir"] = ligado
        salvar_json(ARQ_DISPOSITIVOS, lista)
    registrar("site", request.usuario, f"Acesso remoto sem pedir em {d['nome']}: {'ligado' if ligado else 'desligado'}", True)
    return jsonify({"ok": True})


@app.route("/api/remoto/<id_disp>/area", methods=["GET", "POST"])
@exige_admin
def remoto_area(id_disp):
    """Área de transferência (copiar e colar) entre o site e o aparelho."""
    d = achar_dispositivo(id_disp)
    if d is None:
        return jsonify({"erro": "Aparelho não encontrado."}), 404
    ag = agentes_vivos.get(id_disp)
    if request.method == "GET":
        if ag is None:
            return jsonify({"erro": "Pra pegar o que está copiado, o aparelho precisa do programa da Casa Conectada."}), 400
        r = ag.perguntar({"t": "copiar"})
        if r is None:
            return jsonify({"erro": "O aparelho não respondeu."}), 504
        return jsonify({"texto": r.get("texto", "")})
    dados = request.get_json(silent=True) or {}
    texto = str(dados.get("texto", ""))[:100000]
    if ag is not None:
        r = ag.perguntar({"t": "colar", "texto": texto, "e_colar": bool(dados.get("colar"))})
        if not r or not r.get("ok"):
            return jsonify({"erro": "Não consegui colocar o texto no aparelho."}), 502
        return jsonify({"ok": True})
    for sessao, s_ in list(sessoes_controle.items()):  # TV com a tela ao vivo aberta: manda pela área de transferência do scrcpy
        if s_.get("aparelho") == id_disp and not s_.get("agente"):
            t = texto.encode("utf-8")[:260000]
            pacote = struct.pack(">BQBI", 9, 0, 1 if dados.get("colar") else 0, len(t)) + t
            try:
                with s_["trava"]:
                    s_["sock"].sendall(pacote)
                return jsonify({"ok": True})
            except OSError:
                pass
    ok, saida, codigo = adb_executar(d, ["shell", "input", "text", texto[:300].replace(" ", "%s")])
    return (jsonify({"ok": True}), 200) if ok else (jsonify({"erro": saida}), codigo)


@app.route("/api/remoto/<id_disp>/arquivo", methods=["POST"])
@exige_admin
def remoto_arquivo(id_disp):
    """Manda um arquivo do site pro aparelho (vai pra pasta Downloads dele)."""
    d = achar_dispositivo(id_disp)
    arq = request.files.get("arquivo")
    if d is None or arq is None:
        return jsonify({"erro": "Faltou o aparelho ou o arquivo."}), 400
    nome = agente_mod.nome_seguro(arq.filename or "arquivo")
    ag = agentes_vivos.get(id_disp)
    if ag is not None:
        fid = secrets.token_hex(8)
        try:
            ag.enviar({"t": "arquivo", "id": fid, "nome": nome})
            total = 0
            while True:
                pedaco = arq.stream.read(256 * 1024)
                if not pedaco:
                    break
                total += len(pedaco)
                ag.ws.enviar_bin(b"\x02" + bytes.fromhex(fid) + pedaco)
            r = ag.perguntar({"t": "arquivo_fim", "id": fid}, espera=30)
        except (OSError, ConnectionError):
            return jsonify({"erro": "O aparelho desconectou no meio do envio."}), 502
        if not r or not r.get("ok"):
            return jsonify({"erro": "O aparelho não confirmou que recebeu."}), 502
        registrar("site", request.usuario, f"Mandou o arquivo {nome} para {d['nome']}", True)
        return jsonify({"ok": True, "caminho": r.get("caminho", ""), "tamanho": total})
    if d.get("tipo") not in ("tv", "celular"):
        return jsonify({"erro": "Esse aparelho não está conectado."}), 502
    pasta = PASTA_DADOS / "envios_tmp"
    pasta.mkdir(exist_ok=True)
    tmp = pasta / f"{secrets.token_hex(6)}-{secure_filename(nome) or 'arquivo'}"
    try:
        arq.save(tmp)
        ok, saida, codigo = adb_executar(d, ["push", str(tmp), f"/sdcard/Download/{nome}"], limite=600)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if not ok:
        return jsonify({"erro": "A TV não recebeu: " + str(saida)[:150]}), codigo
    registrar("site", request.usuario, f"Mandou o arquivo {nome} para {d['nome']}", True)
    return jsonify({"ok": True, "caminho": f"Download/{nome}"})


@app.route("/casa-acesso.apk")
def baixar_app_acesso():
    """O app de Android do acesso remoto (fica na pasta do site)."""
    caminho = PASTA_SITE / "casa-acesso.apk"
    if not caminho.is_file():
        return jsonify({"erro": "O app ainda não está no servidor."}), 404
    return send_file(caminho, as_attachment=True, download_name="casa-acesso.apk",
                     mimetype="application/vnd.android.package-archive")


@app.route("/baixar/agente.py")
def baixar_agente():
    """O programa de acesso remoto pra rodar em outro computador (é o mesmo código aberto do GitHub)."""
    return send_file(PASTA / "agente.py", as_attachment=True, download_name="agente.py", mimetype="text/x-python")


@app.route("/api/remoto/<id_disp>/monitores")
@exige_admin
def remoto_monitores(id_disp):
    ag = agentes_vivos.get(id_disp)
    if ag is None:
        return jsonify({"lista": []})
    r = ag.perguntar({"t": "monitores"}, espera=5)
    return jsonify({"lista": (r or {}).get("lista") or ag.ola.get("monitores", [])})


# ---------- Teste da tela ao vivo (o Claude pede criando o arquivo teste_tela.pedido na pasta de dados) ----------
ARQ_PEDIDO_TESTE = PASTA_DADOS / "teste_tela.pedido"


def teste_tela_ao_vivo():
    """Mede, na TV de verdade, quanto cada parte da tela ao vivo demora. Não toca em nada na TV
    (só passa o 'ponteiro' por cima, sem clicar). Resultado em teste_tela.json."""
    r = {"inicio": time.time(), "passos": []}

    def anotar(*coisas):
        r["passos"].append(f"{time.time() - r['inicio']:.2f}s " + " ".join(str(c) for c in coisas))
    lista = ler_json(ARQ_DISPOSITIVOS, [])
    pedido = {}
    try:
        pedido = json.loads(ARQ_PEDIDO_TESTE.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        pass
    if pedido.get("agente"):  # mede a captura + vídeo deste computador (não mexe em nada nele)
        r["agentes_vivos"] = {k: {"ip": v.ip, "so": v.ola.get("so"), "desde": round(time.time() - v.desde)} for k, v in agentes_vivos.items()}
        r["conexoes_locais"] = {u: c.estado for u, c in conexoes_agente_local.items()}
        try:
            import av
            tela = (agente_mod.TelaReal or agente_mod.TelaTeste)(0)
            ow, oh = agente_mod.tamanho_saida(tela.w, tela.h, int(pedido.get("tamanho", 1280)))
            cod = agente_mod.Codificador(ow, oh, 30, 4_000_000)
            r["tela"], r["video"], r["codificador"] = [tela.w, tela.h], [ow, oh], cod.nome
            tempos, tamanhos = [], []
            fim = time.time() + float(pedido.get("segundos", 3))
            while time.time() < fim:
                t0 = time.time()
                bruto = tela.capturar()
                t1 = time.time()
                q = agente_mod.quadro_de_bgra(av, bruto, tela.w, tela.h, ow, oh)
                t2 = time.time()
                pk = cod.codificar(q, not tempos)
                t3 = time.time()
                tempos.append((t1 - t0, t2 - t1, t3 - t2))
                tamanhos.append(sum(len(d) for d, _k in pk))
            tela.fechar()
            n = len(tempos)
            r["quadros"] = n
            r["qps_max"] = round(n / sum(sum(t) for t in tempos), 1)
            r["ms_captura_conversao_codificacao"] = [round(sum(t[i] for t in tempos) / n * 1000, 1) for i in range(3)]
            r["kb_por_quadro"] = round(sum(tamanhos) / n / 1024, 1)
            r["monitores"] = agente_mod.listar_monitores()
        except Exception as e:
            import traceback
            r["erro_agente"] = repr(e)
            r["rastro"] = traceback.format_exc()[-1200:]
        return r
    tvs = [d for d in lista if d.get("tipo") == "tv" and d.get("serial")]
    tv = next((d for d in tvs if pedido.get("tv", "quarto") in d.get("nome", "").lower()), tvs[0] if tvs else None)
    if tv is None:
        r["erro"] = "sem TV"
        return r
    r["tv"] = tv["nome"]
    r["python"] = sys.version
    r["av"] = tem_av()
    r["av_erro"] = estado_av.get("erro", "")
    dec_av = None
    if r["av"]:
        import av
        dec_av = av.CodecContext.create("h264", "r")
        r["decod_av_ms"] = []
    for _ in range(3):
        t = time.time()
        ok, saida, _c = adb_executar(tv, ["shell", "echo ok"])
        anotar("echo", ok, f"{time.time() - t:.3f}s", str(saida)[:60])
    exe = achar_ffmpeg()
    if exe:
        t = time.time()
        subprocess.run([exe, "-version"], capture_output=True, timeout=60, creationflags=SEM_JANELA)
        anotar("ffmpeg -version", f"{time.time() - t:.2f}s")
    if pedido.get("encoders"):
        ok, saida, _c = adb_executar(tv, ["shell", f"CLASSPATH={JAR_TV} app_process / com.genymobile.scrcpy.Server "
                                                   f"{VERSAO_SCRCPY} list_encoders=true log_level=info"], limite=20)
        r["encoders"] = str(saida)[-3000:]
    tamanho = int(pedido.get("tamanho", 720))
    sessao = "teste" + secrets.token_hex(4)
    t = time.time()
    s, erro, _c = abrir_scrcpy(tv, tamanho, 2_000_000, pedido.get("codec", "i-frame-interval:int=1"), True, sessao,
                               formato="pacotes", nivel_log=pedido.get("log", "verbose"), encoder=pedido.get("encoder"))
    anotar("abrir_scrcpy", f"{time.time() - t:.2f}s", erro or "", s and s.get("tempos"))
    if s is None:
        return r
    r["inicio_hex"] = s["primeiro"][:64].hex()
    buf = bytearray(s["primeiro"])
    pacotes = []  # (t, tipo, tamanho, info)
    tam = None
    ff = None
    saidas = []
    if exe and pedido.get("ffmpeg", True):
        ff = subprocess.Popen([exe, "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay", "-threads", "1",
                               "-probesize", "32", "-analyzeduration", "1", "-f", "h264", "-i", "pipe:0",
                               "-fps_mode", "passthrough", "-q:v", "5", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=SEM_JANELA, bufsize=0)
        anotar("ffmpeg aberto")

        def ler_ff():
            b = b""
            while True:
                try:
                    p = os.read(ff.stdout.fileno(), 262144)
                except OSError:
                    break
                if not p:
                    break
                b += p
                while True:
                    a = b.find(b"\xff\xd8")
                    z = b.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                    if a < 0 or z < 0:
                        break
                    saidas.append((time.time(), z + 2 - a))
                    b = b[z + 2:]
        threading.Thread(target=ler_ff, daemon=True).start()
    aud = bool(pedido.get("aud", True))
    s["sock"].settimeout(0.5)
    fim = time.time() + float(pedido.get("segundos", 10))
    codec = None
    cfg_av = b""
    toques = 0
    while time.time() < fim:
        # processa o que já chegou
        while True:
            if codec is None:
                if len(buf) < 4:
                    break
                codec = bytes(buf[:4])
                del buf[:4]
                anotar("codec", codec)
                continue
            if len(buf) < 12:
                break
            if buf[0] & 0x80:  # pacote de sessão: tamanho do vídeo
                tam = (struct.unpack(">I", buf[4:8])[0], struct.unpack(">I", buf[8:12])[0])
                anotar("sessão", tam, "byte3", buf[3])
                del buf[:12]
                continue
            pts = struct.unpack(">Q", bytes(buf[:8]))[0]
            n = struct.unpack(">I", buf[8:12])[0]
            if n > 8_000_000:
                anotar("tamanho estranho", buf[:12].hex())
                fim = 0
                break
            if len(buf) < 12 + n:
                break
            dados = bytes(buf[12:12 + n])
            del buf[:12 + n]
            config, chave = bool(pts & (1 << 62)), bool(pts & (1 << 61))
            pacotes.append((time.time(), "config" if config else ("chave" if chave else "p"), n))
            if config:
                anotar("config", dados[:40].hex(), "sps", tamanho_sps(dados))
                cfg_av = dados
            elif dec_av is not None and len(r["decod_av_ms"]) < 200:
                t1 = time.time()
                try:
                    saiu = len(dec_av.decode(av.Packet((cfg_av + dados) if cfg_av else dados)))
                except Exception as e:
                    saiu = repr(e)[:60]
                cfg_av = b""
                r["decod_av_ms"].append((round((time.time() - t1) * 1000, 1), saiu))
            if ff:
                try:
                    ff.stdin.write(dados + (b"\x00\x00\x00\x01\x09\xf0" if aud else b""))
                except OSError:
                    pass
        if tam and toques == 0 and len(pacotes) > 3:
            pac = struct.pack(">BBqiiHHHii", 2, 7, -1, tam[0] // 2, tam[1] // 2, tam[0], tam[1], 0, 0, 0)
            s_ = sessoes_controle.get(sessao)
            if s_:
                s_["sock"].sendall(pac)
            toques = 1
            anotar("ponteiro (tamanho certo)", tam)
        elif tam and toques == 1 and len(pacotes) > 12:
            pac = struct.pack(">BBqiiHHHii", 2, 7, -1, tam[0] // 2, tam[1] // 2, tam[0], tam[1] + 12, 0, 0, 0)
            s_ = sessoes_controle.get(sessao)
            if s_:
                s_["sock"].sendall(pac)
            toques = 2
            anotar("ponteiro (tamanho ERRADO de propósito)", (tam[0], tam[1] + 12))
        try:
            p = s["sock"].recv(262144)
            if not p:
                anotar("vídeo acabou")
                break
            buf += p
        except socket.timeout:
            pass
        except OSError as e:
            anotar("erro vídeo", e)
            break
    time.sleep(0.8)
    if ff:
        try:
            ff.stdin.close()
        except OSError:
            pass
        time.sleep(0.5)
        try:
            ff.kill()
        except OSError:
            pass
    s["fechar"]()
    time.sleep(0.5)
    t0 = r["inicio"]
    r["pacotes"] = [(round(a - t0, 3), b, c) for a, b, c in pacotes]
    r["jpegs"] = [(round(a - t0, 3), c) for a, c in saidas]
    midia = [p for p in pacotes if p[1] != "config"]
    if len(midia) > 1:
        r["qps_tv"] = round((len(midia) - 1) / (midia[-1][0] - midia[0][0]), 2)
        intervalos = [midia[i + 1][0] - midia[i][0] for i in range(len(midia) - 1)]
        r["maior_intervalo_s"] = round(max(intervalos), 3)
    if saidas and midia:
        atrasos = [saidas[i][0] - midia[i][0] for i in range(min(len(saidas), len(midia)))]
        r["atraso_ffmpeg_s"] = {"primeiro": round(atrasos[0], 3), "medio": round(sum(atrasos) / len(atrasos), 3),
                                "max": round(max(atrasos), 3), "saidas": len(saidas), "entradas": len(midia)}
    r["avisos_tv"] = list(s["avisos"])[-40:]
    return r


def laco_teste_tela():
    while True:
        time.sleep(2)
        if not ARQ_PEDIDO_TESTE.exists():
            continue
        try:
            r = teste_tela_ao_vivo()
        except Exception as erro:
            import traceback
            r = {"erro": repr(erro), "rastro": traceback.format_exc()[-1500:]}
        try:
            ARQ_PEDIDO_TESTE.unlink()
        except OSError:
            pass
        salvar_json(PASTA_DADOS / "teste_tela.json", r)


# ---------- Tempo de TV, limite de uso, alarme na TV e relatório da semana ----------
ARQ_USO_TV = PASTA_DADOS / "uso_tv.json"   # {"dias": {"2026-12-11": {id: minutos}}, "limites": {id: minutos}, ...}
ARQ_ALARMES = PASTA_DADOS / "alarmes.json"  # [{id, tv, hora, dias, volume, ativo, ultima}]
PASSO_USO_MIN = 3
estado_uso_tv = {"agora": {}}  # id -> {"ligada": bool, "app": "...", "quando": t}


def ler_uso_tv():
    with trava_arquivos:
        d = ler_json(ARQ_USO_TV, {})
    if not isinstance(d, dict):
        d = {}
    for k in ("dias", "limites", "avisados"):
        if not isinstance(d.get(k), dict):
            d[k] = {}
    return d


def salvar_uso_tv(d):
    hoje = datetime.now().date()
    d["dias"] = {dia: v for dia, v in d["dias"].items()
                 if (hoje - datetime.strptime(dia, "%Y-%m-%d").date()).days <= 35}
    with trava_arquivos:
        salvar_json(ARQ_USO_TV, d, carimbar=False)


def olhar_tv(aparelho):
    """Tela ligada? Qual app? (rápido, pelo ADB)"""
    ok, saida, _ = adb_executar(aparelho, ["shell", "dumpsys power | grep -m1 -E 'mWakefulness='; "
                                                    "dumpsys activity activities | grep -m1 -E 'mResumedActivity|topResumedActivity'"],
                                limite=10)
    if not ok:
        return None
    ligada = "Awake" in saida
    m = re.search(r"\s([a-zA-Z0-9_.]+)/", saida)
    return {"ligada": ligada, "app": m.group(1) if m else "", "quando": time.time()}


def tocar_volume(aparelho, nivel):
    nivel = max(0, min(30, int(nivel)))
    adb_executar(aparelho, ["shell", f"cmd media_session volume --stream 3 --set {nivel} 2>/dev/null || "
                                     f"media volume --stream 3 --set {nivel}"], limite=10)


def disparar_alarme(alarme):
    aparelhos = listar_dispositivos_salvos()
    tv = next((d for d in aparelhos if d["id"] == alarme.get("tv")), None)
    if tv is None:
        return
    alvo_volume = max(1, min(30, int(alarme.get("volume", 10) or 10)))
    executar_passo({"tipo": "acordar", "dispositivo_id": tv["id"]}, aparelhos, "alarme", "alarme")
    time.sleep(6)
    tocar_volume(tv, 3)
    clima = cache_clima.get("dados") or {}
    partes = [f"Bom dia! São {datetime.now().strftime('%H:%M')}."]
    if clima.get("temp") is not None:
        partes.append(f"{clima.get('icone', '')} {clima.get('temp')}°, {str(clima.get('texto', '')).lower()}"
                      f" (máx. {clima.get('max')}°" + (f", chuva {clima.get('chuva')}%" if clima.get("chuva") is not None else "") + ").")
    if alarme.get("app"):
        executar_passo({"tipo": "app", "dispositivo_id": tv["id"], "pacote": alarme["app"]}, aparelhos, "alarme", "alarme")
        time.sleep(4)
    mostrar_mensagem(tv, " ".join(partes))
    fala = texto_para_falar(" ".join(partes))
    threading.Thread(target=gerar_voz, args=(fala,), daemon=True).start()  # já prepara a voz
    for nivel in range(4, alvo_volume + 1):  # sobe o volume devagar, pra acordar sem susto
        time.sleep(3)
        tocar_volume(tv, nivel)
    time.sleep(1)
    falar_na_tv(tv, fala, pode_cast=True)  # fala já com o volume no ponto
    registrar("alarme", "alarme", f"Alarme das {alarme.get('hora')} na {tv['nome']}", True)


def verificar_alarmes(agora):
    chave = agora.strftime("%Y-%m-%d %H:%M")
    with trava_arquivos:
        alarmes = [a for a in ler_json(ARQ_ALARMES, []) if isinstance(a, dict)]
        vencidos = [a for a in alarmes if a.get("ativo", True) and a.get("hora") == agora.strftime("%H:%M")
                    and agora.weekday() in a.get("dias", []) and a.get("ultima") != chave]
        for a in vencidos:
            a["ultima"] = chave
        if vencidos:
            salvar_json(ARQ_ALARMES, alarmes, carimbar=False)
    for a in vencidos:
        threading.Thread(target=disparar_alarme, args=(a,), daemon=True).start()


def nome_app_bonito(pacote):
    for nome, pacotes in APPS_POR_NOME.items():
        if pacote in pacotes:
            return NOME_BONITO_APP.get(nome, nome.title())
    return pacote.split(".")[-1].title() if pacote else ""


def relatorio_semana():
    hoje = datetime.now().date()
    uso = ler_uso_tv()
    nomes = {d["id"]: d["nome"] for d in listar_dispositivos_salvos()}
    total = {}
    for dia, v in uso["dias"].items():
        if (hoje - datetime.strptime(dia, "%Y-%m-%d").date()).days < 7:
            for i, m in v.items():
                total[i] = total.get(i, 0) + m
    linhas = ["📊 Resumo da semana da casa"]
    for i, m in sorted(total.items(), key=lambda x: -x[1]):
        linhas.append(f"📺 {nomes.get(i, 'TV')}: {m // 60}h{m % 60:02d} ligada (média {m // 7 // 60}h{m // 7 % 60:02d} por dia)")
    semana = time.time() - 7 * 86400
    quedas = [q for q in ler_json(ARQ_QUEDAS, []) if isinstance(q, dict) and q.get("de", 0) >= semana]
    minutos_fora = int(sum(max(0, q.get("ate", 0) - q.get("de", 0)) for q in quedas) // 60)
    linhas.append(f"🌐 Internet: {len(quedas)} queda(s)" + (f", {minutos_fora} min fora do ar" if quedas else ""))
    testes = [t for t in ler_json(ARQ_INTERNET, []) if isinstance(t, dict) and t.get("t", 0) >= semana and t.get("baixa")]
    if testes:
        linhas.append(f"⚡ Velocidade média: {round(sum(t['baixa'] for t in testes) / len(testes))} Mbps")
    return "\n".join(linhas)


def laco_uso_tv():
    """A cada 3 minutos: anota quanto tempo cada TV ficou ligada, aplica o limite e manda o resumo de domingo."""
    time.sleep(40)
    while True:
        agora = datetime.now()
        try:
            if not principal_cuida_dos_horarios():
                uso = ler_uso_tv()
                dia = agora.strftime("%Y-%m-%d")
                hoje = uso["dias"].setdefault(dia, {})
                for tv in [d for d in listar_dispositivos_salvos() if d.get("tipo") == "tv"]:
                    info = olhar_tv(tv)
                    if info is None:
                        estado_uso_tv["agora"][tv["id"]] = {"ligada": False, "app": "", "quando": time.time(), "fora": True}
                        continue
                    estado_uso_tv["agora"][tv["id"]] = info
                    if not info["ligada"]:
                        continue
                    hoje[tv["id"]] = hoje.get(tv["id"], 0) + PASSO_USO_MIN
                    limite = int(uso["limites"].get(tv["id"], 0) or 0)
                    if limite and hoje[tv["id"]] >= limite:
                        mostrar_mensagem(tv, f"⏳ O tempo de TV de hoje acabou ({limite // 60}h{limite % 60:02d}). Até amanhã!")
                        time.sleep(8)
                        executar_passo({"tipo": "comando", "dispositivo_id": tv["id"], "comando": "SLEEP", "repetir": 1},
                                       listar_dispositivos_salvos(), "limite", "limite")
                        if uso["avisados"].get(tv["id"]) != dia:
                            uso["avisados"][tv["id"]] = dia
                            notificar(f"⏳ {tv['nome']} chegou no limite de uso de hoje e foi desligada.", "info", "admin", "dispositivos")
                if agora.weekday() == 6 and agora.hour >= 20 and uso.get("relatorio") != dia:
                    uso["relatorio"] = dia
                    notificar(relatorio_semana(), "info", "admin", "")
                salvar_uso_tv(uso)
                contar_energia()
        except Exception as erro:  # nunca derruba o servidor
            print("Uso da TV:", erro)
        time.sleep(PASSO_USO_MIN * 60)


def laco_alarmes():
    while True:
        try:
            if not principal_cuida_dos_horarios():
                verificar_alarmes(datetime.now())
        except Exception as erro:
            print("Alarme:", erro)
        time.sleep(20)


@app.route("/api/dispositivos/<id_disp>/uso")
@exige_login
def rota_uso_tv(id_disp):
    uso = ler_uso_tv()
    dias = sorted(uso["dias"].items())[-7:]
    alarmes = [a for a in ler_json(ARQ_ALARMES, []) if isinstance(a, dict) and a.get("tv") == id_disp]
    agora = estado_uso_tv["agora"].get(id_disp) or {}
    return jsonify({
        "hoje": uso["dias"].get(datetime.now().strftime("%Y-%m-%d"), {}).get(id_disp, 0),
        "semana": [{"dia": d, "minutos": v.get(id_disp, 0)} for d, v in dias],
        "limite": int(uso["limites"].get(id_disp, 0) or 0),
        "agora": {"ligada": agora.get("ligada"), "app": nome_app_bonito(agora.get("app", "")), "pacote": agora.get("app", "")},
        "alarmes": alarmes,
    })


@app.route("/api/dispositivos/<id_disp>/limite", methods=["POST"])
@exige_admin
def rota_limite_tv(id_disp):
    try:
        minutos = max(0, min(24 * 60, int((request.get_json(silent=True) or {}).get("minutos", 0))))
    except (TypeError, ValueError):
        return jsonify({"erro": "tempo inválido"}), 400
    uso = ler_uso_tv()
    if minutos:
        uso["limites"][id_disp] = minutos
    else:
        uso["limites"].pop(id_disp, None)
    salvar_uso_tv(uso)
    registrar("site", request.usuario, f"Limite de TV: {minutos} min por dia" if minutos else "Tirou o limite de TV", True)
    return jsonify({"ok": True})


@app.route("/api/alarmes", methods=["POST"])
@exige_admin
def rota_alarmes():
    d = request.get_json(silent=True) or {}
    with trava_arquivos:
        alarmes = [a for a in ler_json(ARQ_ALARMES, []) if isinstance(a, dict)]
        if d.get("acao") == "apagar":
            alarmes = [a for a in alarmes if a.get("id") != d.get("id")]
        else:
            hora = str(d.get("hora", ""))
            dias = [int(x) for x in d.get("dias", []) if str(x).isdigit() and 0 <= int(x) <= 6]
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora) or not dias:
                return jsonify({"erro": "Escolha a hora e pelo menos um dia."}), 400
            if not achar_dispositivo(d.get("tv")):
                return jsonify({"erro": "TV não encontrada"}), 404
            try:
                volume = max(1, min(30, int(d.get("volume", 10))))
            except (TypeError, ValueError):
                volume = 10
            alarmes.append({"id": secrets.token_hex(4), "tv": d["tv"], "hora": hora, "dias": sorted(set(dias)),
                            "volume": volume, "app": str(d.get("app", ""))[:100], "ativo": True})
        salvar_json(ARQ_ALARMES, alarmes, carimbar=False)
    registrar("site", request.usuario, "Mudou os alarmes da TV", True)
    return jsonify({"ok": True})


@app.route("/api/alarmes/testar", methods=["POST"])
@exige_admin
def testar_alarme():
    d = request.get_json(silent=True) or {}
    if not achar_dispositivo(d.get("tv")):
        return jsonify({"erro": "TV não encontrada"}), 404
    threading.Thread(target=disparar_alarme, args=({"tv": d["tv"], "hora": "teste", "volume": 6},), daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/tocar", methods=["POST"])
@exige_login
def tocar_celular(id_disp):
    """Achar o celular: acorda a tela, sobe o volume e toca o toque do celular."""
    aparelho = achar_dispositivo(id_disp)
    if aparelho is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    comando = ("input keyevent WAKEUP; "
               "for s in 2 3 4; do cmd media_session volume --stream $s --set 15 2>/dev/null || media volume --stream $s --set 15; done; "
               "f=$(ls /product/media/audio/ringtones/*.ogg /system/media/audio/ringtones/*.ogg 2>/dev/null | head -1); "
               "am start -a android.intent.action.VIEW -d \"file://$f\" -t audio/ogg >/dev/null 2>&1; echo \"$f\"")
    ok, saida, codigo = adb_executar(aparelho, ["shell", comando], limite=15)
    if not ok:
        return jsonify({"erro": saida or "O celular não respondeu"}), codigo
    mostrar_mensagem(aparelho, f"📣 {request.usuario} está procurando este celular!")
    registrar("site", request.usuario, f"Tocou o celular {aparelho['nome']} pra achar", True)
    return jsonify({"ok": True, "som": bool(saida.strip())})


# ---------- Lembretes, modo cinema e busca de filmes ----------
ARQ_LEMBRETES = PASTA_DADOS / "lembretes.json"  # [{id, quando, texto, usuario, onde, repetir}]
DIAS_SEMANA_PT = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
EXT_VIDEO = {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".webm": "video/webm", ".mov": "video/mp4", ".m4v": "video/mp4",
             ".avi": "video/x-msvideo"}
EXT_AUDIO = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav"}
EXT_FOTO = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
serializador_arquivo_tv = URLSafeTimedSerializer(_segredo, salt="casa-arquivo-tv")
PACOTES_FILME = ["org.jellyfin.androidtv", "org.jellyfin.mobile"]


REPETIR = {"diario": "todo dia", "uteis": "de segunda a sexta", "semanal": "toda semana", "mensal": "todo mês", "anual": "todo ano"}
ANTES = {0: "", 10: "10 minutos antes", 60: "1 hora antes", 1440: "1 dia antes"}


def criar_lembrete(texto, quando_txt, onde, repetir, usuario, antes=0, todos=False):
    try:
        quando = datetime.strptime(str(quando_txt).strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return False, "Data/hora inválida: use AAAA-MM-DD HH:MM."
    texto = " ".join(str(texto).split())[:200]
    if not texto:
        return False, "Escreva o que é pra lembrar."
    if quando < datetime.now() - timedelta(minutes=1):
        return False, "Esse horário já passou."
    onde = str(onde or "celular")
    if onde not in ("celular", "casa") and not achar_dispositivo(onde):
        return False, "Aparelho não encontrado."
    try:
        antes = int(antes or 0)
    except (TypeError, ValueError):
        antes = 0
    item = {"id": secrets.token_hex(3), "quando": quando.timestamp(), "texto": texto, "usuario": usuario, "dia": quando.day,
            "onde": onde, "repetir": repetir if repetir in REPETIR else "", "antes": antes if antes in ANTES else 0, "todos": bool(todos)}
    if item["antes"] and quando - timedelta(minutes=item["antes"]) <= datetime.now():
        item["avisado"] = True  # já passou da hora do aviso adiantado
    with trava_arquivos:
        lista = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict)]
        lista.append(item)
        salvar_json(ARQ_LEMBRETES, lista[-200:])
    registrar("lembrete", usuario, f"Lembrete para {quando:%d/%m %H:%M}: {texto[:60]}", True)
    return True, item


def proxima_vez(l, agora):
    """Quando esse lembrete repetido toca de novo (depois de 'agora'), ou None se é de uma vez só."""
    rep, q = l.get("repetir"), datetime.fromtimestamp(l["quando"])
    if rep not in REPETIR:
        return None
    dia = int(l.get("dia") or q.day)
    while q.timestamp() <= agora:
        if rep in ("diario", "uteis"):
            q += timedelta(days=1)
            while rep == "uteis" and q.weekday() > 4:
                q += timedelta(days=1)
        elif rep == "semanal":
            q += timedelta(days=7)
        else:  # dia 31 num mês de 30 cai no último dia, e depois volta pro 31
            ano, mes = (q.year + 1, q.month) if rep == "anual" else (q.year + q.month // 12, q.month % 12 + 1)
            ultimo = (datetime(ano + mes // 12, mes % 12 + 1, 1) - timedelta(days=1)).day
            q = q.replace(year=ano, month=mes, day=min(dia, ultimo))
    return q.timestamp()


def onde_do_lembrete(l):
    if l["onde"] == "celular":
        return "no celular"
    if l["onde"] == "casa":
        return "na casa toda"
    d = achar_dispositivo(l["onde"]) or {}
    return ("na " if d.get("tipo") == "tv" else "em ") + (d.get("nome") or "um aparelho que saiu da lista")


def descrever_lembrete(l):
    quando = datetime.fromtimestamp(l["quando"])
    rep = f" ({REPETIR[l['repetir']]})" if l.get("repetir") in REPETIR else ""
    return f"[{l['id']}] {quando:%d/%m %H:%M}{rep} {onde_do_lembrete(l)}: {l['texto']}"


def disparar_lembrete(l, adiantado=False):
    fala = l["texto"]
    if adiantado:
        fala = {10: "Daqui a 10 minutos: ", 60: "Daqui a 1 hora: ", 1440: "Amanhã: "}.get(l.get("antes"), "") + fala
    texto, para = "⏰ Lembrete: " + fala, "todos" if l.get("todos") else (l.get("usuario") or "admin")
    onde = l.get("onde", "celular")
    if onde == "celular" or onde == "casa":
        notificar(texto, "lembrete", para, "assistente")
        if onde == "celular":
            return
    alvos = [d for d in listar_dispositivos_salvos() if d["id"] == onde
             or (onde == "casa" and d.get("tipo") in ("tv", "notebook", "servidor"))]
    if not alvos:
        notificar(texto, "lembrete", para, "assistente") if onde != "casa" else None
    for d in alvos:
        threading.Thread(target=_lembrete_no_aparelho, args=(d, texto, fala, para, onde == "casa"), daemon=True).start()


def _lembrete_no_aparelho(d, texto, fala, para, calado):
    if d.get("tipo") in ("notebook", "servidor"):
        ok, erro = pedir_acao_pc(d, "mensagem", texto, "")
        erro = "o computador não respondeu" if erro == "sem_agente" else erro
    else:
        if calado and not (estado_uso_tv["agora"].get(d["id"]) or {}).get("ligada"):
            return  # na casa toda: não acorda TV desligada
        gerar_voz(texto_para_falar("Lembrete: " + fala))  # prepara a voz antes, pra falar junto com o aviso
        ok, erro, _ = mostrar_mensagem(d, texto)
        falar_na_tv(d, texto_para_falar("Lembrete: " + fala))
    if not ok and not calado:
        notificar(texto + f" (não consegui mostrar em {d['nome']}: {erro})", "lembrete", para, "assistente")


VERSAO_APP_AVISOS = 3  # versão do tv-avisos.apk que vem junto com o site


def atualizar_apps_das_tvs():
    """Quando o site traz uma versão nova do app de avisos (ex: com voz), atualiza nas TVs que já têm o app."""
    time.sleep(60)
    while True:
        if ARQ_APK_AVISOS.is_file():
            _atualizar_apps_uma_vez()
        time.sleep(30 * 60)  # TV que estava desligada é atualizada quando ligar


def _atualizar_apps_uma_vez():
    for tv in [d for d in listar_dispositivos_salvos() if d.get("tipo") == "tv"]:
        try:
            ok, saida, _ = adb_executar(tv, ["shell", f"dumpsys package {PACOTE_AVISOS_TV} | grep -m1 versionCode"], limite=15)
            m = re.search(r"versionCode=(\d+)", saida or "")
            if not ok or not m or int(m.group(1)) >= VERSAO_APP_AVISOS:
                continue  # sem o app (não instala sozinho) ou já atualizado
            ok, saida, _ = adb_executar(tv, ["install", "-r", str(ARQ_APK_AVISOS)], limite=120)
            if ok and "Success" in (saida or ""):
                adb_executar(tv, ["shell", f"am start -n {PACOTE_AVISOS_TV}/.Inicio --es token {token_avisos_tv()}"])
                registrar("servidor", "servidor", f"Atualizou o app de avisos na {tv['nome']} (agora com voz)", True)
            else:
                notificar(f"Não consegui atualizar o app de avisos na {tv['nome']}. Se aparecer um aviso do Play Protect "
                          "na TV, aceite e clique em Reinstalar no controle dela.", "falha", "admin", "dispositivos")
        except Exception as erro:
            print("Atualizar app da TV:", erro)


def verificar_lembretes(agora):
    """Tira da lista o que venceu (ou marca a próxima vez). Devolve [(lembrete, é o aviso adiantado?)] pra tocar."""
    tocar = []
    with trava_arquivos:
        lista, novos, mudou = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict)], [], False
        for l in lista:
            quando = float(l.get("quando", 0) or 0)
            if quando <= agora:
                mudou = True
                if agora - quando < 6 * 3600:  # não toca lembrete muito velho (servidor estava desligado)
                    tocar.append((dict(l), False))
                prox = proxima_vez(l, agora)
                if prox:
                    l["quando"] = prox
                    l.pop("avisado", None)
                    novos.append(l)
                continue
            if l.get("antes") and not l.get("avisado") and quando - l["antes"] * 60 <= agora:
                mudou = l["avisado"] = True
                tocar.append((dict(l), True))
            novos.append(l)
        if mudou:
            salvar_json(ARQ_LEMBRETES, novos)
    return tocar


def laco_lembretes():
    while True:
        time.sleep(15)
        try:
            if principal_cuida_dos_horarios():
                continue  # os lembretes agora existem nos dois servidores: só um pode tocar
            for l, adiantado in verificar_lembretes(time.time()):
                threading.Thread(target=disparar_lembrete, args=(l, adiantado), daemon=True).start()
        except Exception as erro:
            print("Lembrete:", erro)


cache_voz = {}  # chave -> WAV (as últimas frases faladas)
serializador_voz = URLSafeTimedSerializer(_segredo, salt="casa-voz")
MODELOS_VOZ = ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview"]


def gerar_voz(texto):
    """Voz natural do Gemini (WAV). Devolve a chave no cache ou "" se não deu."""
    texto = str(texto).strip()[:400]
    if not texto or not ler_chave_gemini():
        return ""
    chave = hashlib.sha256(texto.encode()).hexdigest()[:16]
    if chave in cache_voz:
        return chave
    corpo = json.dumps({
        "contents": [{"parts": [{"text": texto}]}],  # só o texto (instrução junto ela lia em voz alta)
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}},
    }).encode()
    for modelo in MODELOS_VOZ:
        try:
            pedido = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                                            data=corpo, headers={"content-type": "application/json",
                                                                 "x-goog-api-key": ler_chave_gemini()})
            with urllib.request.urlopen(pedido, timeout=30) as r:
                d = json.load(r)
            parte = next(p_ for p_ in d["candidates"][0]["content"]["parts"] if p_.get("inlineData"))["inlineData"]
            audio = base64.b64decode(parte["data"])
            if not audio.startswith(b"RIFF"):  # PCM cru (16 bits, 24 kHz, mono): põe o cabeçalho WAV
                taxa = int((re.search(r"rate=(\d+)", parte.get("mimeType", "")) or [0, 24000])[1])
                audio = (b"RIFF" + struct.pack("<I", 36 + len(audio)) + b"WAVEfmt " +
                         struct.pack("<IHHIIHH", 16, 1, 1, taxa, taxa * 2, 2, 16) + b"data" + struct.pack("<I", len(audio)) + audio)
            if len(cache_voz) > 30:
                cache_voz.pop(next(iter(cache_voz)))
            cache_voz[chave] = audio
            return chave
        except Exception as erro:  # tenta o próximo modelo; sem voz natural, a TV usa a voz dela
            print("Voz do Gemini:", erro)
    return ""


@app.route("/voz/<token>")
def audio_da_voz(token):
    try:
        chave = serializador_voz.loads(token, max_age=900).get("h", "")
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    if chave not in cache_voz:
        return jsonify({"erro": "áudio não encontrado"}), 404
    return app.response_class(cache_voz[chave], mimetype="audio/wav")


def texto_para_falar(texto):
    """Tira emoji e símbolos que a voz leria esquisito."""
    t = str(texto).replace("°", " graus").replace("%", " por cento").replace("máx.", "máxima de")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s,.!?:;()'-]", " ", t)).strip()


def mostrar_e_falar(aparelho, texto):
    """Mostra o aviso e fala junto (a voz é preparada antes, aí sai quase ao mesmo tempo)."""
    fala = texto_para_falar(texto)
    gerar_voz(fala)
    resultado = mostrar_mensagem(aparelho, texto)
    time.sleep(0.8)
    falou = falar_na_tv(aparelho, fala)
    return resultado, falou


def falar_na_tv(aparelho, texto, pode_cast=False):
    """Fala pela caixa de som da TV: voz natural do Gemini tocada pelo app de avisos (ou a voz da própria TV)."""
    chave = gerar_voz(texto)
    url = f"http://{ip_da_rede()}:{PORTA}/voz/" + serializador_voz.dumps({"h": chave}) if chave else ""
    try:
        corpo = json.dumps({"token": token_avisos_tv(), "falar": str(texto)[:300], "url": url}, ensure_ascii=True).encode()
        pedido = urllib.request.Request(f"http://{aparelho['ip']}:7979/falar", data=corpo,
                                        headers={"content-type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=4) as r:
            if r.status == 200:
                return True
    except Exception:
        pass
    if pode_cast and url:  # sem o app: toca o áudio pelo Chromecast da TV
        return cast_midia(aparelho["ip"], url, "audio/wav", "Casa Conectada")[0]
    return False


def modo_cinema(tv_id, usuario):
    aparelhos = listar_dispositivos_salvos()
    tv = next((d for d in aparelhos if d["id"] == tv_id), None)
    if tv is None:
        return False, "TV não encontrada"
    for outra in [d for d in aparelhos if d.get("tipo") == "tv" and d["id"] != tv_id]:
        threading.Thread(target=tocar_volume, args=(outra, 2), daemon=True).start()  # abaixa as outras TVs
    ok, apps, _ = listar_apps(tv)
    pacote = next((p for p in PACOTES_FILME if ok and p in {a["pacote"] for a in apps}), "")
    mostrar_mensagem(tv, "🎬 Sessão de cinema começando! Pega a pipoca 🍿")
    if pacote:
        time.sleep(3)
        executar_passo({"tipo": "app", "dispositivo_id": tv_id, "pacote": pacote}, aparelhos, "cinema", usuario)
    registrar("cinema", usuario, f"Modo cinema na {tv['nome']}", True)
    return True, "Modo cinema ligado" + (" e abri o Jellyfin." if pacote else ".")


def buscar_arquivos(termo, limite=30):
    termo_n = sem_acento(termo).strip()
    palavras = [p for p in re.split(r"\W+", termo_n) if p]
    if not palavras:
        return []
    base = PASTA_COMPARTILHADA.resolve()
    achados = []
    for raiz, pastas, arquivos in os.walk(base):
        pastas[:] = [p for p in pastas if not p.startswith(".")]
        for nome in arquivos:
            n = sem_acento(nome)
            if all(p in n for p in palavras):
                caminho = Path(raiz) / nome
                ext = caminho.suffix.lower()
                tipo = "video" if ext in EXT_VIDEO else "audio" if ext in EXT_AUDIO else "foto" if ext in EXT_FOTO else "outro"
                try:
                    tamanho = caminho.stat().st_size
                except OSError:
                    continue
                achados.append({"nome": nome, "caminho": relativo_a_base(caminho), "tipo": tipo, "tamanho": tamanho})
                if len(achados) >= 200:
                    break
    ordem = {"video": 0, "audio": 1, "foto": 2, "outro": 3}
    achados.sort(key=lambda a: (ordem[a["tipo"]], len(a["nome"])))
    return achados[:limite]


def tocar_arquivo_na_tv(tv, relativo):
    caminho = caminho_seguro(relativo)
    if caminho is None or not caminho.is_file():
        return False, "Arquivo não encontrado"
    ext = caminho.suffix.lower()
    tipo = EXT_VIDEO.get(ext) or EXT_AUDIO.get(ext) or EXT_FOTO.get(ext)
    if not tipo:
        return False, "Esse tipo de arquivo não dá pra passar na TV."
    url = f"http://{ip_da_rede()}:{PORTA}/arquivo-tv/" + serializador_arquivo_tv.dumps({"c": relativo})
    return cast_midia(tv["ip"], url, tipo, caminho.stem)


def cast_midia(ip, url, tipo, titulo):
    """Manda um vídeo/música/foto pro Chromecast da TV e deixa tocando."""
    contexto = ssl.create_default_context()
    contexto.check_hostname = False
    contexto.verify_mode = ssl.CERT_NONE
    try:
        s = contexto.wrap_socket(socket.create_connection((ip, 8009), timeout=4))
    except OSError:
        return False, "A TV não aceitou a transmissão (Chromecast desligado?)"
    s.settimeout(8)

    def mandar(destino, ns, carga):
        s.sendall(_cast_pacote("sender-0", destino, ns, carga))
    try:
        mandar("receiver-0", NS_CONEXAO, {"type": "CONNECT"})
        mandar("receiver-0", NS_RECEPTOR, {"type": "LAUNCH", "appId": APP_MIDIA_PADRAO, "requestId": 1})
        transporte, fim = None, time.time() + 15
        while not transporte and time.time() < fim:
            ns, d = _cast_ler(s)
            if ns == NS_BATIDA and d.get("type") == "PING":
                mandar("receiver-0", NS_BATIDA, {"type": "PONG"})
            for a in (d.get("status") or {}).get("applications") or []:
                if a.get("appId") == APP_MIDIA_PADRAO and a.get("transportId"):
                    transporte = a["transportId"]
        if not transporte:
            return False, "A TV não abriu o receptor de mídia"
        mandar(transporte, NS_CONEXAO, {"type": "CONNECT"})
        mandar(transporte, NS_MIDIA, {"type": "LOAD", "requestId": 2, "autoplay": True,
                                      "media": {"contentId": url, "contentType": tipo, "streamType": "BUFFERED",
                                                "metadata": {"metadataType": 0, "title": titulo}}})
        time.sleep(2)
        return True, ""
    except (OSError, ValueError, struct.error) as erro:
        return False, f"Falhou ao transmitir: {erro}"
    finally:
        try:
            s.close()
        except OSError:
            pass


@app.route("/arquivo-tv/<token>")
def arquivo_para_tv(token):
    """Link temporário (12 h) que a TV usa pra tocar um arquivo da pasta compartilhada."""
    try:
        relativo = serializador_arquivo_tv.loads(token, max_age=12 * 3600).get("c", "")
    except (BadSignature, SignatureExpired):
        return jsonify({"erro": "link expirado"}), 403
    caminho = caminho_seguro(relativo)
    if caminho is None or not caminho.is_file():
        return jsonify({"erro": "arquivo não encontrado"}), 404
    ext = caminho.suffix.lower()
    tipo = EXT_VIDEO.get(ext) or EXT_AUDIO.get(ext) or EXT_FOTO.get(ext) or "application/octet-stream"
    return send_file(caminho, mimetype=tipo, conditional=True)


@app.route("/api/busca")
@exige_login
def rota_busca():
    termo = str(request.args.get("q", ""))[:80]
    return jsonify({"itens": buscar_arquivos(termo)})


@app.route("/api/dispositivos/<id_disp>/passar-arquivo", methods=["POST"])
@exige_login
def rota_passar_arquivo(id_disp):
    tv = achar_dispositivo(id_disp)
    if tv is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    relativo = str((request.get_json(silent=True) or {}).get("caminho", ""))
    ok, erro = tocar_arquivo_na_tv(tv, relativo)
    registrar("site", request.usuario, f"Passou {relativo[-60:]} na {tv['nome']}", ok, erro)
    return (jsonify({"ok": True}) if ok else (jsonify({"erro": erro}), 502))


@app.route("/api/dispositivos/<id_disp>/falar", methods=["POST"])
@exige_login
def rota_falar_na_tv(id_disp):
    tv = achar_dispositivo(id_disp)
    if tv is None:
        return jsonify({"erro": "dispositivo não cadastrado"}), 404
    texto = str((request.get_json(silent=True) or {}).get("texto", "")).strip()[:300]
    if not texto:
        return jsonify({"erro": "Escreva o que falar."}), 400
    if (request.get_json(silent=True) or {}).get("mostrar"):
        (ok, erro, codigo), falou = mostrar_e_falar(tv, texto)
        if not ok:
            return jsonify({"erro": erro}), codigo
        registrar("site", request.usuario, f"Mostrou e falou na {tv['nome']}: {texto[:60]}", True)
        return jsonify({"ok": True, "falou": falou})
    if not falar_na_tv(tv, texto_para_falar(texto)):
        return jsonify({"erro": "A TV ainda não tem a voz: reinstale o app de avisos nela (painel 📲 Avisos)."}), 409
    registrar("site", request.usuario, f"Falou na {tv['nome']}: {texto[:60]}", True)
    return jsonify({"ok": True})


@app.route("/api/dispositivos/<id_disp>/cinema", methods=["POST"])
@exige_login
def rota_cinema(id_disp):
    ok, msg = modo_cinema(id_disp, request.usuario)
    return jsonify({"ok": True, "mensagem": msg}) if ok else (jsonify({"erro": msg}), 404)


@app.route("/api/lembretes", methods=["GET", "POST"])
@exige_login
def rota_lembretes():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        if d.get("acao") == "apagar":
            with trava_arquivos:
                lista = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict)
                         and not (l.get("id") == d.get("id") and (l.get("usuario") == request.usuario or request.papel == "admin"))]
                salvar_json(ARQ_LEMBRETES, lista)
        else:
            ok, r = criar_lembrete(d.get("texto", ""), d.get("quando", ""), d.get("onde", "celular"), d.get("repetir", ""),
                                   request.usuario, d.get("antes"), d.get("todos"))
            if not ok:
                return jsonify({"erro": r}), 400
    itens = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict)
             and (l.get("usuario") == request.usuario or request.papel == "admin" or l.get("todos"))]
    itens.sort(key=lambda l: l["quando"])
    return jsonify({"itens": [dict(l, descricao=descrever_lembrete(l), lugar=onde_do_lembrete(l), repete=REPETIR.get(l.get("repetir"), ""),
                                   aviso=ANTES.get(l.get("antes") or 0, ""),
                                   meu=l.get("usuario") == request.usuario or request.papel == "admin") for l in itens]})


# ---------- Conta de luz: quanto cada aparelho gasta, pelo tempo ligado ----------
ARQ_ENERGIA = PASTA_DADOS / "energia.json"  # [{"id": "2026-12-26", "min": {aparelho: minutos}}, {"id": "config", "tarifa", "watts"}]
WATTS_PADRAO = {"tv": 110, "notebook": 60, "servidor": 35, "celular": 0, "outro": 0}
TARIFA_PADRAO = 0.90  # só um chute: a pessoa põe o valor da conta dela
_ultima_conta = [0.0]


def ler_energia():
    return [e for e in ler_json(ARQ_ENERGIA, []) if isinstance(e, dict) and e.get("id")]


def contar_energia():
    """Soma os minutos desde a última olhada. A TV conta com a tela acesa; o resto, respondendo na rede."""
    agora, antes = time.time(), _ultima_conta[0]
    _ultima_conta[0] = agora
    minutos = (agora - antes) / 60 if antes else 0
    if not 0 < minutos < 15:  # primeira vez, ou o servidor ficou suspenso
        return
    lista = listar_dispositivos_salvos()
    if not lista:
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        ligados = [d["id"] for d, r in zip(lista, pool.map(
            lambda d: bool((estado_uso_tv["agora"].get(d["id"]) or {}).get("ligada")) if d.get("tipo") == "tv" else aparelho_respondendo(d), lista)) if r]
    hoje = datetime.now().strftime("%Y-%m-%d")
    limite = (datetime.now() - timedelta(days=65)).strftime("%Y-%m-%d")
    with trava_arquivos:
        itens = [e for e in ler_energia() if e["id"] == "config" or e["id"] >= limite]
        dia = next((e for e in itens if e["id"] == hoje), None)
        if dia is None:
            dia = {"id": hoje, "min": {}}
            itens.append(dia)
        for i in ligados:
            dia["min"][i] = round(dia["min"].get(i, 0) + minutos, 1)
        salvar_json(ARQ_ENERGIA, itens)


@app.route("/api/energia", methods=["GET", "POST"])
@exige_login
def rota_energia():
    if request.method == "POST":
        if request.papel != "admin":
            return jsonify({"erro": "Só o administrador pode fazer isso."}), 403
        d = request.get_json(silent=True) or {}
        with trava_arquivos:
            itens = ler_energia()
            cfg = next((e for e in itens if e["id"] == "config"), None)
            if cfg is None:
                cfg = {"id": "config"}
                itens.append(cfg)
            try:
                if "tarifa" in d:
                    valor = float(str(d["tarifa"]).replace(",", "."))
                    if not 0.05 <= valor <= 5:
                        raise ValueError
                    cfg["tarifa"] = round(valor, 5)
                if d.get("aparelho"):
                    w = int(float(str(d.get("watts", 0)).replace(",", ".")))
                    if not 0 <= w <= 10000 or not achar_dispositivo(d["aparelho"]):
                        raise ValueError
                    cfg["watts"] = dict(cfg.get("watts") or {}, **{d["aparelho"]: w})
            except (TypeError, ValueError, OverflowError):
                return jsonify({"erro": "Valor inválido."}), 400
            salvar_json(ARQ_ENERGIA, itens)
    itens = ler_energia()
    cfg = next((e for e in itens if e["id"] == "config"), {})
    tarifa, watts = float(cfg.get("tarifa") or TARIFA_PADRAO), cfg.get("watts") or {}
    agora = datetime.now()
    dias = sorted((e for e in itens if e["id"].startswith(agora.strftime("%Y-%m-"))), key=lambda e: e["id"])
    dias_no_mes = ((agora.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
    saida, total = [], 0.0
    for a in listar_dispositivos_salvos():
        w = int(watts.get(a["id"], WATTS_PADRAO.get(a.get("tipo"), 0)))
        horas = sum(float((e.get("min") or {}).get(a["id"], 0)) for e in dias) / 60
        kwh = horas * w / 1000
        total += kwh * tarifa
        saida.append({"id": a["id"], "nome": a["nome"], "tipo": a.get("tipo"), "watts": w, "chute": a["id"] not in watts,
                      "horas": round(horas, 1), "kwh": round(kwh, 2), "reais": round(kwh * tarifa, 2)})
    saida.sort(key=lambda i: -i["reais"])
    return jsonify({"itens": saida, "tarifa": tarifa, "tarifa_chute": "tarifa" not in cfg, "total": round(total, 2), "dias": len(dias),
                    "previsao": round(total / len(dias) * dias_no_mes, 2) if len(dias) >= 3 else None})


# ---------- Modo visita: um link que vale por algumas horas e só mexe nas TVs escolhidas ----------
ARQ_VISITAS = PASTA_DADOS / "visitas.json"  # [{"id", "nome", "tvs", "expira", "criado_por"}]
serializador_visita = URLSafeTimedSerializer(_segredo, salt="casa-visita")
HORAS_VISITA = (1, 3, 6, 12, 24, 72)
COMANDOS_VISITA = {"BACK", "HOME", "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT", "DPAD_CENTER", "VOLUME_UP", "VOLUME_DOWN", "MUTE",
                   "MEDIA_PLAY_PAUSE", "MEDIA_REWIND", "MEDIA_FAST_FORWARD", "WAKEUP", "SLEEP"}


def visitas_valendo():
    return [v for v in ler_json(ARQ_VISITAS, []) if isinstance(v, dict) and float(v.get("expira", 0) or 0) > time.time()]


@app.route("/visita")
def pagina_visita():
    resposta = send_from_directory(PASTA_SITE, "visita.html", max_age=0)
    resposta.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resposta


@app.route("/api/visitas", methods=["GET", "POST"])
@exige_admin
def rota_visitas():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        tvs = {a["id"] for a in listar_dispositivos_salvos() if a.get("tipo") == "tv"}
        escolhidas = [i for i in d.get("tvs", []) if i in tvs] if isinstance(d.get("tvs"), list) else []
        if not escolhidas:
            return jsonify({"erro": "Escolha pelo menos uma TV."}), 400
        if d.get("horas") not in HORAS_VISITA:
            return jsonify({"erro": "Escolha por quanto tempo."}), 400
        nome = re.sub(r"[\x00-\x1f<>]", "", str(d.get("nome") or "")).strip()[:30] or "Visita"
        nova = {"id": secrets.token_hex(8), "nome": nome, "tvs": escolhidas, "expira": time.time() + d["horas"] * 3600, "criado_por": request.usuario}
        with trava_arquivos:
            salvar_json(ARQ_VISITAS, (visitas_valendo() + [nova])[-20:])
        registrar("site", request.usuario, f"Criou um link de visita para {nome} ({d['horas']} h)", True)
    nomes = {a["id"]: a["nome"] for a in listar_dispositivos_salvos()}
    fora = estado_tunel.get("url") or ler_json(ARQ_TUNEL, {}).get("endereco_fixo", "")
    return jsonify({"itens": [{"id": v["id"], "nome": v["nome"], "expira": v["expira"], "tvs": [nomes.get(i, "?") for i in v["tvs"]],
                               "caminho": "/visita#" + serializador_visita.dumps(v["id"])} for v in visitas_valendo()],
                    "em_casa": f"http://{ip_da_rede()}:{PORTA}", "de_fora": str(fora or "").rstrip("/")})


@app.route("/api/visitas/<id_v>", methods=["DELETE"])
@exige_admin
def apagar_visita(id_v):
    with trava_arquivos:
        salvar_json(ARQ_VISITAS, [v for v in visitas_valendo() if v["id"] != id_v])
    return jsonify({"ok": True})


def exige_visita(funcao):
    @wraps(funcao)
    def interna(*args, **kwargs):
        try:
            id_v = serializador_visita.loads(request.headers.get("X-Visita", ""), max_age=max(HORAS_VISITA) * 3600)
        except BadSignature:
            id_v = None
        request.visita = next((v for v in visitas_valendo() if v["id"] == id_v), None)
        if request.visita is None:
            return jsonify({"erro": "Este link não vale mais. Peça outro pra quem mora aqui."}), 401
        return funcao(*args, **kwargs)
    return interna


@app.route("/api/visita")
@exige_visita
def ver_visita():
    tvs = [a for a in listar_dispositivos_salvos() if a["id"] in request.visita["tvs"] and a.get("tipo") == "tv"]
    return jsonify({"nome": request.visita["nome"], "expira": request.visita["expira"], "tvs": [{"id": a["id"], "nome": a["nome"]} for a in tvs]})


def _tv_da_visita(id_tv):
    return next((a for a in listar_dispositivos_salvos() if a["id"] == id_tv and id_tv in request.visita["tvs"] and a.get("tipo") == "tv"), None)


@app.route("/api/visita/apps/<id_tv>")
@exige_visita
def apps_da_visita(id_tv):
    tv = _tv_da_visita(id_tv)
    if tv is None:
        return jsonify({"erro": "TV não encontrada"}), 404
    ok, apps, codigo = listar_apps(tv)
    if not ok:
        return jsonify({"erro": apps}), codigo
    return jsonify({"apps": [a for a in apps if a["pacote"] in APPS_CONHECIDOS or not re.search(r"settings|vending|casaconectada|packageinstaller", a["pacote"])]})


@app.route("/api/visita/comando", methods=["POST"])
@exige_visita
def comando_da_visita():
    d = request.get_json(silent=True) or {}
    if _tv_da_visita(d.get("tv")) is None:
        return jsonify({"erro": "TV não encontrada"}), 404
    if d.get("comando") in COMANDOS_VISITA:
        passo = {"tipo": "comando", "comando": d["comando"], "repetir": 1}
    elif PACOTE_RE.match(str(d.get("pacote", ""))) and not re.search(r"settings|vending|packageinstaller", str(d["pacote"])):
        passo = {"tipo": "app", "pacote": d["pacote"]}
    elif d.get("texto"):
        passo = {"tipo": "texto", "texto": str(d["texto"])[:100]}
    else:
        return jsonify({"erro": "Isso a visita não pode fazer."}), 403
    ok, _d, erro, codigo = executar_passo(dict(passo, dispositivo_id=d["tv"]), listar_dispositivos_salvos(), "visita", request.visita["nome"])
    return jsonify({"ok": True}) if ok else (jsonify({"erro": erro}), codigo)


# ---------- Modo jogo: abre a Steam, segura os avisos e põe a TV na entrada do computador ----------
ARQ_JOGO = PASTA_DADOS / "jogo.json"  # [{"id": "config", "pc", "tv", "hdmi", "tela_cheia"}, {"id": "agora", "usuario", "desde", "ate"}]


def ler_jogo():
    itens = {i.get("id"): i for i in ler_json(ARQ_JOGO, []) if isinstance(i, dict)}
    agora = itens.get("agora")
    return itens.get("config") or {}, agora if agora and float(agora.get("ate", 0) or 0) > time.time() else None


def jogando(usuario):
    agora = ler_jogo()[1]
    return bool(agora and agora.get("usuario") == usuario)


def _gravar_jogo(cfg, agora):
    with trava_arquivos:
        salvar_json(ARQ_JOGO, ([dict(cfg, id="config")] if cfg else []) + ([dict(agora, id="agora")] if agora else []))


def _tv_do_jogo(cfg, usuario, ligar):
    aparelhos = listar_dispositivos_salvos()
    tv = next((a for a in aparelhos if a["id"] == cfg.get("tv")), None)
    if tv is None:
        return
    if ligar:
        executar_passo({"tipo": "acordar", "dispositivo_id": tv["id"]}, aparelhos, "jogo", usuario)
        time.sleep(4)
    tecla = f"TV_INPUT_HDMI_{cfg['hdmi']}" if ligar and cfg.get("hdmi") else ("" if ligar else "HOME")
    if tecla:
        executar_passo({"tipo": "comando", "dispositivo_id": tv["id"], "comando": tecla, "repetir": 1}, aparelhos, "jogo", usuario)


def modo_jogo(ligar, usuario):
    cfg, _ = ler_jogo()
    pc = achar_dispositivo(cfg.get("pc", ""))
    if pc is None:
        return False, "Escolha primeiro qual é o computador dos jogos."
    if not ligar:
        _gravar_jogo(cfg, None)
        if cfg.get("tela_cheia"):
            pedir_acao_pc(pc, "steam_sair", "", usuario)
        threading.Thread(target=_tv_do_jogo, args=(cfg, usuario, False), daemon=True).start()
        registrar("jogo", usuario, "Modo jogo desligado", True)
        return True, "Modo jogo desligado. Os avisos voltaram."
    ok, r = pedir_acao_pc(pc, "steam" if cfg.get("tela_cheia") else "steam_janela", "", usuario)
    if not ok:
        return False, f"{pc['nome']} não respondeu. Ele está ligado?" if r == "sem_agente" else str(r)
    _gravar_jogo(cfg, {"usuario": usuario, "desde": time.time(), "ate": time.time() + 6 * 3600})
    threading.Thread(target=_tv_do_jogo, args=(cfg, usuario, True), daemon=True).start()
    registrar("jogo", usuario, f"Modo jogo em {pc['nome']}", True)
    return True, "Bom jogo! Os avisos comuns ficam quietos por até 6 horas."


@app.route("/api/jogo", methods=["GET", "POST"])
@exige_admin
def rota_jogo():
    msg = ""
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        if d.get("acao") == "salvar":
            tipos = {a["id"]: a.get("tipo") for a in listar_dispositivos_salvos()}
            if tipos.get(d.get("pc")) not in ("notebook", "servidor"):
                return jsonify({"erro": "Escolha o computador dos jogos."}), 400
            cfg = {"pc": d["pc"], "tv": d.get("tv") if tipos.get(d.get("tv")) == "tv" else "",
                   "hdmi": d.get("hdmi") if d.get("hdmi") in (1, 2, 3, 4) else 0, "tela_cheia": bool(d.get("tela_cheia"))}
            _gravar_jogo(cfg, ler_jogo()[1])
        elif d.get("acao") in ("ligar", "parar"):
            ok, msg = modo_jogo(d["acao"] == "ligar", request.usuario)
            if not ok:
                return jsonify({"erro": msg}), 502
        else:
            return jsonify({"erro": "ação desconhecida"}), 400
    cfg, agora = ler_jogo()
    return jsonify({"config": cfg, "ligado": bool(agora), "desde": (agora or {}).get("desde"), "mensagem": msg})


# ---------- Descanso de tela: a casa, o relógio e o tempo quando o computador fica parado ----------
ARQ_DESCANSO = PASTA_DADOS / "descanso.json"  # {"minutos": 5} (só deste computador; 0 = desligado)
MINUTOS_DESCANSO = (0, 3, 5, 10, 20, 30, 60)


def minutos_do_descanso():
    padrao = 5 if sys.platform == "win32" and sys.getwindowsversion()[:2] == (6, 1) else 0  # o notebook antigo já vem ligado
    valor = ler_json(ARQ_DESCANSO, {}).get("minutos", padrao)
    return valor if valor in MINUTOS_DESCANSO else padrao


def dados_do_descanso():
    lista = listar_dispositivos_salvos()[:8]
    with ThreadPoolExecutor(max_workers=8) as pool:
        ligados = list(pool.map(aparelho_respondendo, lista)) if lista else []
    clima = cache_clima.get("dados") or {}
    if time.time() - cache_clima["t"] > 25 * 60 and ler_json(ARQ_CLIMA, {}).get("lat"):
        with app.test_request_context("/api/clima"):
            clima = rota_clima.__wrapped__().get_json()
    amanha = time.time() + 36 * 3600
    lembretes = sorted((l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict) and l.get("todos") and l.get("quando", 0) < amanha),
                       key=lambda l: l["quando"])[:3]  # só os da casa toda: a tela fica à vista de qualquer um
    return {"janelas": [(d["nome"], bool(r)) for d, r in zip(lista, ligados)],
            "clima": f"{clima['temp']}°  {clima.get('texto', '')}" if clima.get("temp") is not None else "",
            "lembretes": [f"{datetime.fromtimestamp(l['quando']):%H:%M}  {l['texto'][:60]}" for l in lembretes]}


def mudar_descanso(texto):
    if sys.platform != "win32":
        return False, "Só funciona em computador com Windows."
    import descanso
    if texto == "ver":
        return descanso.mostrar_agora()
    if not str(texto).isdigit() or int(texto) not in MINUTOS_DESCANSO:
        return False, "Tempo inválido."
    salvar_json(ARQ_DESCANSO, {"minutos": int(texto)})
    return True, int(texto)


def laco_descanso():
    if sys.platform != "win32":
        return
    try:
        import descanso
        descanso.vigiar(minutos_do_descanso, dados_do_descanso)
    except Exception as erro:  # é só o enfeite: nunca derruba o servidor
        print("Descanso de tela:", erro)


# ---------- O programa Acesso abrindo junto com o Windows (só se a pessoa ligar a opção) ----------
CHAVE_INICIO = r"Software\Microsoft\Windows\CurrentVersion\Run"


def exe_do_acesso():
    exe = Path(os.environ.get("LOCALAPPDATA", "")) / "CasaConectadaAcesso" / "CasaConectadaAcesso.exe"
    return exe if exe.is_file() else None


def acesso_inicia_com_windows():
    """True/False, ou None se o programa não está instalado neste computador."""
    if sys.platform != "win32" or not exe_do_acesso():
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_INICIO) as k:
            return bool(winreg.QueryValueEx(k, "CasaConectadaAcesso")[0])
    except OSError:
        return False


def acesso_com_windows(ligar):
    exe = exe_do_acesso() if sys.platform == "win32" else None
    if not exe:
        return False, "O programa Casa Conectada Acesso não está instalado neste computador."
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_INICIO, 0, winreg.KEY_SET_VALUE) as k:
            if ligar:
                winreg.SetValueEx(k, "CasaConectadaAcesso", 0, winreg.REG_SZ, f'"{exe}" --segundo-plano')
            else:
                try:
                    winreg.DeleteValue(k, "CasaConectadaAcesso")
                except FileNotFoundError:
                    pass
    except OSError as erro:
        return False, f"O Windows não deixou: {erro}"
    return True, "ok"


# ---------- Controle remoto com botões no Telegram ----------
BOTOES_CONTROLE = [
    [("🔉", "VOLUME_DOWN"), ("🔇", "MUTE"), ("🔊", "VOLUME_UP")],
    [("⬆️", "DPAD_UP")],
    [("⬅️", "DPAD_LEFT"), ("OK", "DPAD_CENTER"), ("➡️", "DPAD_RIGHT")],
    [("⬇️", "DPAD_DOWN")],
    [("◀ Voltar", "BACK"), ("⌂ Início", "HOME"), ("⏯", "MEDIA_PLAY_PAUSE")],
    [("☀️ Ligar", "WAKEUP"), ("⏻ Desligar", "SLEEP")],
]


def teclado_controle(id_disp):
    return {"inline_keyboard": [[{"text": t, "callback_data": f"c:{id_disp}:{c}"} for t, c in linha]
                                for linha in BOTOES_CONTROLE]}


def telegram_controle(chat_id, texto):
    controlaveis = [d for d in listar_dispositivos_salvos() if d.get("tipo") in ("tv", "celular")]
    if not controlaveis:
        return telegram_enviar(chat_id, "Nenhuma TV cadastrada.")
    pedido = sem_acento(texto[9:])
    escolhida = next((d for d in controlaveis if pedido and sem_acento(d["nome"]).find(pedido.strip()) >= 0), None)
    if escolhida is None and len(controlaveis) == 1:
        escolhida = controlaveis[0]
    if escolhida is None:
        telegram_api("sendMessage", {"chat_id": chat_id, "text": "Qual aparelho?", "reply_markup": {"inline_keyboard": [
            [{"text": ("📺 " if d.get("tipo") == "tv" else "📱 ") + d["nome"], "callback_data": f"e:{d['id']}"}]
            for d in controlaveis]}})
        return
    telegram_api("sendMessage", {"chat_id": chat_id, "text": f"🎮 Controle: {escolhida['nome']}",
                                 "reply_markup": teclado_controle(escolhida["id"])})


# ---------- Casa Conectada Acesso: avisa no Telegram quem entrou, com botão pra encerrar ----------
ARQ_ACESSO_IDS = PASTA_DADOS / "acesso_ids.json"  # aparelhos do aplicativo Acesso guardados no site: [{"id", "nome"}]


def config_do_acesso():
    """O programa Casa Conectada Acesso instalado neste computador (só leitura). Sem ele, ou no modo serviço, devolve {}."""
    base = os.environ.get("APPDATA")
    try:
        cfg = json.loads((Path(base) / "CasaConectadaAcesso" / "config.json").read_text(encoding="utf-8")) if base else {}
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def aparelhos_do_acesso():
    """Os guardados no site, mais este computador e os favoritos/recentes do programa daqui. Nunca devolve senha nem chave."""
    cfg, vistos, lista = config_do_acesso(), set(), []

    def por(item, origem):
        if not isinstance(item, dict):
            return
        id_ = str(item.get("id", ""))
        if re.fullmatch(r"[0-9]{9}", id_) and id_ not in vistos:
            vistos.add(id_)
            lista.append({"id": id_, "nome": str(item.get("nome") or "")[:40], "origem": origem})
    guardados = ler_json(ARQ_ACESSO_IDS, [])
    for i in guardados if isinstance(guardados, list) else []:
        por(i, "site")
    por(cfg, "este")
    for chave in ("catalogo", "recentes"):
        for i in cfg.get(chave) if isinstance(cfg.get(chave), list) else []:
            por(i, "programa")
    return lista[:60]


@app.route("/api/acesso/aparelhos", methods=["GET", "POST"])
@exige_admin
def rota_aparelhos_acesso():
    """Aba Remoto: os aparelhos do aplicativo Acesso (pelo ID)."""
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        id_ = re.sub(r"[^0-9]", "", str(d.get("id", "")))
        if len(id_) != 9:
            return jsonify({"erro": "O ID tem 9 números."}), 400
        with trava_arquivos:
            guardados = ler_json(ARQ_ACESSO_IDS, [])
            guardados = [i for i in guardados if isinstance(i, dict) and i.get("id") != id_] if isinstance(guardados, list) else []
            if d.get("acao") != "tirar":
                nome = re.sub(r"[\x00-\x1f<>]", "", str(d.get("nome") or "")).strip()[:40]
                guardados.insert(0, {"id": id_, "nome": nome})
            salvar_json(ARQ_ACESSO_IDS, guardados[:40])
    return jsonify({"aparelhos": aparelhos_do_acesso()})


acessos_avisados = {}  # código curto -> {"sessao", "chave", "porta", "pc", "quem", "t"}
_avisos_acesso = []


@app.route("/api/acesso/evento", methods=["POST"])
def rota_evento_acesso():
    """O programa Casa Conectada Acesso, rodando neste mesmo computador, conta que alguém entrou."""
    if request.remote_addr != "127.0.0.1" or "Cf-Connecting-Ip" in request.headers or "X-Forwarded-For" in request.headers:
        return jsonify({"erro": "só deste computador"}), 403
    agora = time.time()
    _avisos_acesso[:] = [t for t in _avisos_acesso if agora - t < 60]
    if len(_avisos_acesso) >= 10:
        return jsonify({"erro": "avisos demais"}), 429
    _avisos_acesso.append(agora)
    d = request.get_json(silent=True) or {}
    limpar = lambda v, n: re.sub(r"[\x00-\x1f<>]", "", str(v or ""))[:n]
    pc, quem, como = limpar(d.get("pc"), 40) or "o computador", limpar(d.get("quem"), 40) or "Alguém", limpar(d.get("como"), 40)
    for k in [k for k, v in acessos_avisados.items() if agora - v["t"] > 12 * 3600]:
        acessos_avisados.pop(k, None)
    codigo = secrets.token_hex(4)
    try:
        porta = int(d.get("porta", 47821))
    except (TypeError, ValueError):
        porta = 47821
    acessos_avisados[codigo] = {"sessao": limpar(d.get("sessao"), 80), "chave": limpar(d.get("chave"), 80),
                                "porta": porta if 1024 < porta < 65536 else 47821, "pc": pc, "quem": quem, "t": agora}
    texto = f"🖥️ {quem} entrou no {pc} pelo Casa Conectada Acesso" + (f" ({como})" if como else "") + \
        f" às {datetime.now().strftime('%H:%M')}. Se não foi você que deixou, encerre:"
    registrar("acesso", quem, f"Entrou no {pc} pelo Acesso", True)
    cfg = config_telegram()
    usuarios = ler_usuarios()
    for chat_id, info in (cfg["chats"].items() if cfg["token"] else []):
        if (usuarios.get(info.get("usuario")) or {}).get("papel") == "admin":
            threading.Thread(target=lambda c=chat_id: telegram_api("sendMessage", {
                "chat_id": c, "text": texto,
                "reply_markup": {"inline_keyboard": [[{"text": "⛔ Encerrar o acesso", "callback_data": "acf:" + codigo}]]}}),
                daemon=True).start()
    return jsonify({"ok": True})


def encerrar_acesso_remoto(codigo, usuario):
    a = acessos_avisados.get(codigo)
    if not a:
        return "Esse acesso já acabou (ou o aviso é antigo)."
    try:
        corpo = json.dumps({"sessao": a["sessao"], "chave": a["chave"]}).encode()
        pedido = urllib.request.Request(f"http://127.0.0.1:{a['porta']}/api/fim-externo", data=corpo,
                                        headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=5) as r:
            r.read()
    except urllib.error.HTTPError as erro:
        acessos_avisados.pop(codigo, None)
        return "Esse acesso já tinha acabado." if erro.code == 404 else f"O programa recusou ({erro.code})."
    except OSError:
        return "O programa Acesso não respondeu."
    acessos_avisados.pop(codigo, None)
    registrar("telegram", usuario, f"Encerrou o acesso de {a['quem']} no {a['pc']}", True)
    return f"Acesso de {a['quem']} encerrado."


def telegram_botao(consulta, token):
    chat_id = ((consulta.get("message") or {}).get("chat") or {}).get("id")
    info = config_telegram()["chats"].get(str(chat_id))
    resposta = ""
    try:
        if not info or info.get("usuario") not in ler_usuarios():
            resposta = "Você não está ligado ao bot."
        elif str(consulta.get("data", "")).startswith("acf:"):
            if (ler_usuarios().get(info["usuario"]) or {}).get("papel") != "admin":
                resposta = "Só o administrador pode encerrar."
            else:
                resposta = encerrar_acesso_remoto(str(consulta["data"])[4:], info["usuario"])
        else:
            partes = str(consulta.get("data", "")).split(":")
            aparelhos = listar_dispositivos_salvos()
            alvo = next((d for d in aparelhos if len(partes) > 1 and d["id"] == partes[1]), None)
            if alvo is None:
                resposta = "Aparelho não encontrado."
            elif partes[0] == "e":
                telegram_api("sendMessage", {"chat_id": chat_id, "text": f"🎮 Controle: {alvo['nome']}",
                                             "reply_markup": teclado_controle(alvo["id"])}, token=token)
            elif partes[0] == "c" and len(partes) == 3 and partes[2] in TECLAS:
                passo = ({"tipo": "acordar", "dispositivo_id": alvo["id"]} if partes[2] == "WAKEUP" else
                         {"tipo": "comando", "dispositivo_id": alvo["id"], "comando": partes[2], "repetir": 1})
                ok, _d, erro, _c = executar_passo(passo, aparelhos, "telegram", info["usuario"])
                resposta = "✓" if ok else ("Não deu: " + str(erro))[:190]
    except Exception as erro:
        resposta = f"Erro: {erro}"[:190]
    try:
        telegram_api("answerCallbackQuery", {"callback_query_id": consulta.get("id"), "text": resposta}, token=token)
    except Exception:
        pass


# ---------- Atalho da Siri, cenas prontas e túnel que se religa sozinho ----------
ARQ_ATALHOS = PASTA_DADOS / "atalhos.json"  # {sha256(chave): usuario}
uso_atalho = {}


def _hash_chave(chave):
    return hashlib.sha256(("casa-atalho:" + chave).encode()).hexdigest()


@app.route("/api/eu/atalho", methods=["POST"])
@exige_login
def criar_chave_atalho():
    """Gera a chave do atalho da Siri (a antiga para de funcionar)."""
    chave = secrets.token_urlsafe(18)
    with trava_arquivos:
        atalhos = {h: u for h, u in ler_json(ARQ_ATALHOS, {}).items() if u != request.usuario}
        atalhos[_hash_chave(chave)] = request.usuario
        salvar_json(ARQ_ATALHOS, atalhos, carimbar=False)
    registrar("site", request.usuario, "Criou a chave do atalho da Siri", True)
    return jsonify({"chave": chave, "casa": f"http://{ip_da_rede()}:{PORTA}/api/atalho",
                    "fora": (estado_tunel.get("url") + "/api/atalho") if estado_tunel.get("url") else ""})


@app.route("/api/atalho", methods=["POST", "GET"])
def rota_atalho():
    """Usado pelo atalho da Siri/Atalhos do iPhone: manda a frase e recebe a resposta pra falar."""
    dados = request.get_json(silent=True) or {}
    dados = {str(k).strip().lower(): v for k, v in dados.items()} if isinstance(dados, dict) else {}  # o iPhone põe maiúscula
    chave = str(dados.get("chave") or request.values.get("chave") or "").strip()
    texto = str(dados.get("texto") or request.values.get("texto") or "").strip()[:300]
    usuario = ler_json(ARQ_ATALHOS, {}).get(_hash_chave(chave)) if chave else None
    if not usuario or usuario not in ler_usuarios():
        time.sleep(1)
        return jsonify({"resposta": "Chave do atalho inválida. Gere outra no site, em Mais, sua conta."}), 403
    agora = time.time()
    recentes = [t for t in uso_atalho.get(usuario, []) if agora - t < 60]
    if len(recentes) >= 15:
        return jsonify({"resposta": "Calma, muitos pedidos em um minuto."}), 429
    uso_atalho[usuario] = recentes + [agora]
    registrar("siri", usuario, f"Atalho da Siri: {texto[:80] or '(vazio)'}", True)
    if not texto:
        return jsonify({"resposta": "Não ouvi o pedido. Tente de novo."})
    aparelhos = listar_dispositivos_salvos()
    if ia_configurada():
        try:
            resposta, _acoes = conversar_ia([{"role": "user", "content": texto}], usuario)
            return jsonify({"resposta": texto_para_falar(resposta)})
        except ErroIA:
            pass
    passos, cena, resposta = entender_comando(texto, aparelhos, listar_cenas_salvas())
    if cena is not None:
        iniciar_cena(cena, "siri", usuario)
    for passo in passos or []:
        executar_passo(passo, aparelhos, "siri", usuario)
    return jsonify({"resposta": resposta})


def _tv_principal(tvs):
    return next((t for t in tvs if "sala" in sem_acento(t["nome"])), tvs[0])


MODELOS_CENA = {
    "dormir": "Hora de dormir",
    "sair": "Saí de casa",
    "cinema": "Cinema",
    "bomdia": "Bom dia",
}


@app.route("/api/cenas/prontas", methods=["POST"])
@exige_admin
def criar_cena_pronta():
    modelo = str((request.get_json(silent=True) or {}).get("modelo", ""))
    aparelhos = listar_dispositivos_salvos()
    tvs = [d for d in aparelhos if d.get("tipo") == "tv"]
    if modelo not in MODELOS_CENA:
        return jsonify({"erro": "Modelo desconhecido."}), 400
    if not tvs:
        return jsonify({"erro": "Cadastre uma TV primeiro."}), 400
    principal = _tv_principal(tvs)
    if modelo == "dormir":
        passos = [{"tipo": "mensagem", "dispositivo_id": t["id"], "texto": "Boa noite! 🌙 A TV desliga em 30 segundos."} for t in tvs]
        passos += [{"tipo": "esperar", "segundos": 30}]
        passos += [{"tipo": "comando", "dispositivo_id": t["id"], "comando": "SLEEP", "repetir": 1} for t in tvs]
    elif modelo == "sair":
        passos = [{"tipo": "comando", "dispositivo_id": t["id"], "comando": "SLEEP", "repetir": 1} for t in tvs]
    elif modelo == "cinema":
        passos = [{"tipo": "comando", "dispositivo_id": t["id"], "comando": "VOLUME_DOWN", "repetir": 10}
                  for t in tvs if t["id"] != principal["id"]]
        passos += [{"tipo": "acordar", "dispositivo_id": principal["id"]}, {"tipo": "esperar", "segundos": 5},
                   {"tipo": "mensagem", "dispositivo_id": principal["id"], "texto": "🎬 Sessão de cinema começando! Pega a pipoca 🍿"}]
    else:
        passos = [{"tipo": "acordar", "dispositivo_id": principal["id"]}, {"tipo": "esperar", "segundos": 8},
                  {"tipo": "comando", "dispositivo_id": principal["id"], "comando": "VOLUME_DOWN", "repetir": 10},
                  {"tipo": "comando", "dispositivo_id": principal["id"], "comando": "VOLUME_UP", "repetir": 5},
                  {"tipo": "mensagem", "dispositivo_id": principal["id"], "texto": "Bom dia! ☀️ Tenha um ótimo dia."}]
    passos, erro = validar_passos(passos[:20], aparelhos)
    if passos is None:
        return jsonify({"erro": erro}), 400
    nome = MODELOS_CENA[modelo]
    with trava_arquivos:
        cenas = ler_json(ARQ_CENAS, [])
        if any(c["nome"].lower() == nome.lower() for c in cenas):
            return jsonify({"erro": f"A cena \"{nome}\" já existe."}), 409
        if len(cenas) >= 30:
            return jsonify({"erro": "Limite de 30 cenas."}), 400
        nova = {"id": secrets.token_hex(4), "nome": nome, "passos": passos}
        cenas.append(nova)
        salvar_json(ARQ_CENAS, cenas)
    registrar("site", request.usuario, f"Criou a cena pronta \"{nome}\"", True)
    return jsonify(nova), 201


def laco_tunel():
    """Se o acesso de fora estiver ligado e o túnel cair, liga de novo (e o link novo vai pro Telegram)."""
    time.sleep(90)
    while True:
        try:
            if ler_json(ARQ_TUNEL, {}).get("ligado") and not tunel_rodando():
                estado_tunel.update(url="", pid_externo=None)
                ligar_tunel()
        except Exception as erro:
            print("Túnel:", erro)
        time.sleep(60)


# ---------- Ferramentas extras da IA: clima, notícias, cotação, pesquisa, ver a tela, histórico, rede ----------
CODIGOS_CLIMA_TXT = {k: v[1] for k, v in CODIGOS_CLIMA.items()}


def _limpar_html(t):
    return re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", " ", t or ""))).strip()


def ferramenta_clima(cidade="", dias=1):
    try:
        dias = max(1, min(7, int(dias or 1)))
    except (TypeError, ValueError):
        dias = 1
    if cidade:
        g = _buscar_json_fora("https://geocoding-api.open-meteo.com/v1/search?count=1&language=pt&name="
                              + urllib.parse.quote(str(cidade)[:60]))
        if not g.get("results"):
            return f"Não achei a cidade {cidade}."
        r0 = g["results"][0]
        lat, lon, nome = r0["latitude"], r0["longitude"], f"{r0['name']}, {r0.get('admin1', '')}"
    else:
        cfg = ler_json(ARQ_CLIMA, {})
        if not cfg.get("lat"):
            return "A cidade da casa não está configurada (no site, toque no clima do Início)."
        lat, lon, nome = cfg["lat"], cfg["lon"], cfg.get("nome", "casa")
    d = _buscar_json_fora(f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&timezone=auto"
                          "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
                          "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"
                          f"&forecast_days={dias}")
    a = d["current"]
    linhas = [f"{nome} agora: {round(a['temperature_2m'])}°C (sensação {round(a['apparent_temperature'])}°C), "
              f"{CODIGOS_CLIMA_TXT.get(int(a.get('weather_code', 0)), '')}, umidade {a.get('relative_humidity_2m')}%, "
              f"vento {round(a.get('wind_speed_10m', 0))} km/h."]
    dd = d["daily"]
    for i, dia in enumerate(dd["time"]):
        linhas.append(f"{dia}: mín {round(dd['temperature_2m_min'][i])}°, máx {round(dd['temperature_2m_max'][i])}°, "
                      f"chuva {dd['precipitation_probability_max'][i]}%, {CODIGOS_CLIMA_TXT.get(int(dd['weather_code'][i]), '')}")
    return "\n".join(linhas)


def ferramenta_noticias(assunto=""):
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(assunto) if assunto else
           "https://news.google.com/rss?") + ("&" if assunto else "") + "hl=pt-BR&gl=BR&ceid=BR:pt-419"
    pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pedido, timeout=12) as r:
        xml = r.read(600_000).decode("utf-8", "replace")
    itens = re.findall(r"<item>(.*?)</item>", xml, re.S)[:8]
    saida = []
    for it in itens:
        titulo = _limpar_html((re.search(r"<title>(.*?)</title>", it, re.S) or [None, ""])[1])
        data = (re.search(r"<pubDate>(.*?)</pubDate>", it, re.S) or [None, ""])[1][:16]
        saida.append(f"- {titulo} ({data})")
    return ("Manchetes (Google Notícias):\n" + "\n".join(saida)) if saida else "Não achei notícias sobre isso."


def ferramenta_cotacao(moedas="USD,EUR,BTC"):
    pares = ",".join(f"{m.strip().upper()}-BRL" for m in str(moedas or "USD").split(",")[:6] if m.strip())
    d = _buscar_json_fora("https://economia.awesomeapi.com.br/json/last/" + pares)
    if not isinstance(d, dict) or d.get("status"):
        return "O serviço de cotação não respondeu agora."
    return "\n".join(f"{v.get('name')}: R$ {float(v.get('bid', 0)):.2f} (variação {v.get('pctChange')}% hoje)" for v in d.values())


def ferramenta_pesquisar(pergunta):
    """Pesquisa na internet (DuckDuckGo, e Bing se não der) e devolve os resumos dos resultados."""
    q = urllib.parse.quote(str(pergunta)[:200])
    cab = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
           "Accept-Language": "pt-BR,pt;q=0.9"}
    resultados = []
    try:
        with urllib.request.urlopen(urllib.request.Request("https://html.duckduckgo.com/html/?kl=br-pt&q=" + q, headers=cab), timeout=12) as r:
            h = r.read(800_000).decode("utf-8", "replace")
        for bloco in re.findall(r'class="result__body.*?(?=class="result__body|$)', h, re.S)[:8]:
            t = re.search(r'class="result__a"[^>]*>(.*?)</a>', bloco, re.S)
            sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', bloco, re.S)
            if t:
                resultados.append(f"- {_limpar_html(t.group(1))}: {_limpar_html(sn.group(1) if sn else '')}")
    except Exception:
        pass
    if not resultados:
        try:
            with urllib.request.urlopen(urllib.request.Request(f"https://www.bing.com/search?setlang=pt-br&cc=BR&q={q}", headers=cab),
                                        timeout=12) as r:
                h = r.read(1_500_000).decode("utf-8", "replace")
            for bloco in re.findall(r'<li class="b_algo".*?</li>', h, re.S)[:8]:
                t = re.search(r"<h2.*?>(.*?)</h2>", bloco, re.S)
                p = re.search(r"<p[^>]*>(.*?)</p>", bloco, re.S)
                if t:
                    resultados.append(f"- {_limpar_html(t.group(1))}: {_limpar_html(p.group(1) if p else '')}")
        except Exception:
            pass
    if not resultados:
        return "A pesquisa na internet não respondeu agora."
    return "Resultados da pesquisa (resuma com suas palavras, diga que pode não estar 100% atualizado):\n" + "\n".join(resultados)


def capturar_tela(aparelho):
    """Print da tela pelo ADB (PNG). Devolve bytes ou None."""
    alvo = aparelho["ip"] + ":5555"
    try:
        with trava_do_aparelho(alvo):
            if alvo not in conexoes and not conectar(alvo)[0]:
                return None
            r = subprocess.run([ADB, "-s", alvo, "exec-out", "screencap", "-p"], timeout=15, capture_output=True,
                               creationflags=SEM_JANELA)
            if r.stdout.startswith(b"\x89PNG"):
                return r.stdout
            subprocess.run([ADB, "-s", alvo, "shell", "screencap -p /data/local/tmp/casa_tela.png"], timeout=15,
                           capture_output=True, creationflags=SEM_JANELA)
            r = subprocess.run([ADB, "-s", alvo, "exec-out", "cat /data/local/tmp/casa_tela.png"], timeout=15,
                               capture_output=True, creationflags=SEM_JANELA)
            return r.stdout if r.stdout.startswith(b"\x89PNG") else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def gemini_ver_imagem(imagem, pergunta, tipo="image/jpeg"):
    if not ler_chave_gemini():
        raise ErroIA("Pra entender imagens precisa da chave do Gemini.")
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(imagem)).convert("RGB")
        img.thumbnail((1280, 1280))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        imagem, tipo = buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    corpo = json.dumps({"contents": [{"role": "user", "parts": [
        {"inline_data": {"mime_type": tipo, "data": base64.b64encode(imagem).decode("ascii")}},
        {"text": pergunta + "\nResponda em português do Brasil, curto e direto."}]}],
        "generationConfig": {"maxOutputTokens": 600}}).encode()
    ultimo = ErroIA("Não consegui analisar a imagem.")
    for modelo in MODELOS_GEMINI:
        try:
            pedido = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                                            data=corpo, headers={"content-type": "application/json",
                                                                 "x-goog-api-key": ler_chave_gemini()})
            with urllib.request.urlopen(pedido, timeout=40) as r:
                d = json.load(r)
            partes = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            return "".join(p_.get("text", "") for p_ in partes if not p_.get("thought")).strip() or "Não consegui descrever."
        except urllib.error.HTTPError as erro:
            ultimo = ErroIA("A IA está no limite de uso grátis agora." if erro.code == 429 else f"Erro {erro.code} ao ver a imagem.")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError):
            ultimo = ErroIA("Não consegui falar com a IA.")
    raise ultimo


def ferramenta_historico(n=15):
    linhas = []
    try:
        with open(ARQ_HISTORICO, encoding="utf-8") as f:
            ultimas = f.readlines()[-int(n or 15):]
        for l in ultimas:
            try:
                e = json.loads(l)
            except ValueError:
                continue
            linhas.append(f"{datetime.fromtimestamp(e.get('t', 0)):%d/%m %H:%M} {e.get('usuario', '')}: {e.get('acao', '')}"
                          + ("" if e.get("ok", True) else f" (falhou: {e.get('erro', '')})"))
    except OSError:
        pass
    return "\n".join(linhas) or "Histórico vazio."


def ferramenta_rede():
    with trava_rede:
        itens = list(estado_rede.get("itens") or [])
        quando = estado_rede.get("quando", 0)
    if not itens:
        return "Ainda não varri a rede (acontece a cada 3 minutos)."
    linhas = [f"Aparelhos no Wi-Fi ({len(itens)}), visto às {datetime.fromtimestamp(quando):%H:%M}:"]
    for i in itens:
        nome = i.get("apelido") or i.get("cadastrado") or i.get("nome") or i.get("fabricante") or "desconhecido"
        extra = (" (roteador)" if i.get("roteador") else "") + (" (este servidor)" if i.get("este") else "") + \
            (f" (de {i.get('dono_nome')})" if i.get("dono_nome") else "")
        linhas.append(f"- {nome}{extra} · {i.get('ip')} · {i.get('fabricante', '')}")
    return "\n".join(linhas)


FERRAMENTAS += [
    {"name": "clima", "description": "Tempo agora e previsão (até 7 dias) de qualquer cidade. Sem cidade = cidade da casa.",
     "input_schema": {"type": "object", "properties": {"cidade": {"type": "string"}, "dias": {"type": "integer"}}}},
    {"name": "noticias", "description": "Manchetes recentes do Google Notícias sobre um assunto (futebol, política, um famoso...). "
                                         "Sem assunto = principais notícias do Brasil.",
     "input_schema": {"type": "object", "properties": {"assunto": {"type": "string"}}}},
    {"name": "cotacao", "description": "Cotação em reais agora: dólar (USD), euro (EUR), bitcoin (BTC) etc.",
     "input_schema": {"type": "object", "properties": {"moedas": {"type": "string", "description": "ex: USD,EUR"}}}},
    {"name": "pesquisar_web", "description": "Pesquisa na internet qualquer coisa atual que você não saiba (resultados, preços, "
                                             "horários, lançamentos, fatos recentes).",
     "input_schema": {"type": "object", "properties": {"pergunta": {"type": "string"}}, "required": ["pergunta"]}},
    {"name": "ver_tela", "description": "Tira um print da tela de uma TV/celular e olha o que está passando (descreve, lê textos, "
                                        "diz o filme/app).",
     "input_schema": {"type": "object", "properties": {"dispositivo_id": {"type": "string"},
                                                       "pergunta": {"type": "string", "description": "o que quer saber da tela"}},
                      "required": ["dispositivo_id"]}},
    {"name": "ver_historico", "description": "Últimas coisas que aconteceram na casa (quem mexeu em quê, falhas, alarmes).",
     "input_schema": {"type": "object", "properties": {"quantas": {"type": "integer"}}}},
    {"name": "lista_compras", "description": "A lista de compras da casa: ver o que falta, pôr itens, marcar como comprado.",
     "input_schema": {"type": "object", "properties": {"acao": {"type": "string", "enum": ["ver", "por", "comprado"]},
                                                       "itens": {"type": "array", "items": {"type": "string"}}}, "required": ["acao"]}},
    {"name": "conta_de_luz", "description": "Estimativa de quanto cada aparelho gastou de luz neste mês, em horas e reais.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "ver_rede", "description": "Lista os aparelhos conectados no Wi-Fi agora (celulares, PCs, TVs, desconhecidos).",
     "input_schema": {"type": "object", "properties": {}}},
]


def executar_ferramenta_extra(nome, entrada, dispositivos, acoes):
    """Ferramentas que só leem informação. Devolve (texto, ok) ou None se não for uma delas."""
    try:
        if nome == "clima":
            return ferramenta_clima(entrada.get("cidade", ""), entrada.get("dias", 1)), True
        if nome == "noticias":
            return ferramenta_noticias(entrada.get("assunto", "")), True
        if nome == "cotacao":
            return ferramenta_cotacao(entrada.get("moedas", "USD,EUR,BTC")), True
        if nome == "pesquisar_web":
            return ferramenta_pesquisar(entrada.get("pergunta", "")), True
        if nome == "ver_historico":
            return ferramenta_historico(min(40, int(entrada.get("quantas", 15) or 15))), True
        if nome == "ver_rede":
            return ferramenta_rede(), True
        if nome == "conta_de_luz":
            with app.test_request_context("/api/energia"):
                e = rota_energia.__wrapped__().get_json()
            return (f"Estimativa do mês até agora: R$ {e['total']:.2f} ({e['dias']} dias medidos, R$ {e['tarifa']:.2f} o kWh). "
                    + "; ".join(f"{i['nome']}: {i['horas']} h, R$ {i['reais']:.2f}" for i in e["itens"] if i["reais"])), True
        if nome == "lista_compras":
            itens = entrada.get("itens") if isinstance(entrada.get("itens"), list) else []
            if entrada.get("acao") == "por" and itens:
                return "Postos na lista: " + ", ".join(adicionar_compras(itens, "assistente")), True
            if entrada.get("acao") == "comprado" and itens:
                nomes = {str(i).strip().lower() for i in itens}
                with trava_arquivos:
                    lista = ler_compras()
                    for c in lista:
                        if c["texto"].lower() in nomes:
                            c["feito"] = True
                    salvar_json(ARQ_COMPRAS, lista)
            falta = [c["texto"] for c in ler_compras() if not c.get("feito")]
            return ("Falta comprar: " + ", ".join(falta)) if falta else "A lista de compras está vazia.", True
        if nome == "ver_tela":
            aparelho = next((d for d in dispositivos if d["id"] == entrada.get("dispositivo_id")), None)
            if aparelho is None:
                return "Aparelho não encontrado.", False
            png = capturar_tela(aparelho)
            if not png:
                return "Não consegui tirar o print dessa tela.", False
            pergunta = entrada.get("pergunta") or "Descreva o que está passando nesta tela de TV (app, filme, programa, textos)."
            texto = gemini_ver_imagem(png, pergunta + " Se a imagem estiver toda preta, diga que a tela está preta "
                                                     "(TV em espera ou vídeo protegido).", "image/png")
            acoes.append({"ok": True, "descricao": f"Olhou a tela de {aparelho['nome']}"})
            return texto, True
    except ErroIA as erro:
        return str(erro), False
    except Exception as erro:  # serviço de fora fora do ar etc.
        return f"Não deu pra buscar isso agora ({erro.__class__.__name__}).", False
    return None


# ---------- Bot do Telegram ----------
# Você cria o bot no @BotFather, cola o token no site e manda /start CODIGO pro bot.
# Depois é só escrever pra ele ("desliga a TV da sala") de qualquer lugar.
ARQ_TELEGRAM = PASTA_DADOS / "telegram.json"  # {"token": "...", "chats": {"id": {"usuario": "...", "nome": "..."}}}
estado_telegram = {"rodando": False, "erro": "", "bot": "", "codigo": "", "codigo_usuario": "", "codigo_expira": 0.0,
                   "tentativas": 0}
historico_telegram = {}  # chat_id -> últimas mensagens (pra IA lembrar do assunto)
TOKEN_TELEGRAM_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")


def config_telegram():
    with trava_arquivos:
        cfg = ler_json(ARQ_TELEGRAM, {})
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("token", "")
    cfg.setdefault("chats", {})
    return cfg


def salvar_config_telegram(cfg):
    with trava_arquivos:
        salvar_json(ARQ_TELEGRAM, cfg, carimbar=False)


def telegram_api(metodo, dados=None, limite=20, token=None):
    token = token or config_telegram()["token"]
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{metodo}",
        data=json.dumps(dados or {}).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(pedido, timeout=limite) as resposta:
        corpo = json.load(resposta)
    if not corpo.get("ok"):
        raise ValueError(corpo.get("description") or "o Telegram recusou")
    return corpo.get("result")


def telegram_enviar(chat_id, texto):
    try:
        telegram_api("sendMessage", {"chat_id": chat_id, "text": str(texto)[:4000]})
    except Exception as erro:  # nunca derruba nada
        print("Telegram: não consegui mandar mensagem:", erro)


def avisar_telegram(texto, para="admin", tipo="info"):
    """Manda os avisos do site também pro Telegram de quem pode ver."""
    cfg = config_telegram()
    if not cfg["token"] or not cfg["chats"]:
        return
    usuarios = ler_usuarios()
    for chat_id, info in cfg["chats"].items():
        u = info.get("usuario")
        papel = (usuarios.get(u) or {}).get("papel")
        if tipo not in ("alerta", "lembrete", "seguranca") and jogando(u):
            continue
        if papel and (para == "todos" or para == u or (para == "admin" and papel == "admin")):
            telegram_enviar(chat_id, "🔔 " + texto)


def responder_telegram(chat_id, texto, nome):
    cfg = config_telegram()
    info = cfg["chats"].get(str(chat_id))
    t = texto.strip()
    if t.startswith("/start"):
        codigo = t[6:].strip()
        if info:
            return f"Oi, {nome}! Já estou ligado na sua casa. Pode mandar o que quer fazer, ex: \"desliga a TV da sala\"."
        if not codigo:
            return "Oi! Pra me ligar na sua casa, abra o site do Casa Conectada > Bot do Telegram e mande aqui: /start CODIGO"
        estado_telegram["tentativas"] += 1
        if estado_telegram["tentativas"] > 10:
            return "Muitas tentativas. Gere um código novo no site."
        if (not estado_telegram["codigo"] or time.time() > estado_telegram["codigo_expira"]
                or not hmac.compare_digest(codigo, estado_telegram["codigo"])):
            return "Código errado ou vencido. Gere um novo no site (vale 10 minutos)."
        usuario = estado_telegram["codigo_usuario"]
        cfg["chats"][str(chat_id)] = {"usuario": usuario, "nome": nome[:60]}
        salvar_config_telegram(cfg)
        estado_telegram.update(codigo="", codigo_usuario="", tentativas=0)
        registrar("telegram", usuario, f"Ligou o Telegram de {nome} ao bot", True)
        return (f"Pronto, {nome}! Agora você controla a casa por aqui (como {usuario}).\n"
                "Exemplos: \"desliga a TV da sala\", \"aumenta o volume do quarto\", "
                "\"avisa na TV da sala que o jantar está pronto\", \"me lembra às 20h do remédio\".\n"
                "/controle abre o controle remoto com botões, /lembretes mostra seus lembretes, /tvs os aparelhos, "
                "/sair desliga você do bot.")
    if not info:
        return "Ainda não te conheço. Abra o site do Casa Conectada > Bot do Telegram e mande aqui: /start CODIGO"
    usuario = info["usuario"]
    if usuario not in ler_usuarios():
        return "O seu usuário do site não existe mais. Peça pra ligarem o bot de novo."
    if t in ("/sair", "/stop"):
        cfg["chats"].pop(str(chat_id), None)
        salvar_config_telegram(cfg)
        historico_telegram.pop(chat_id, None)
        return "Desliguei você do bot. Pra voltar, gere um código no site."
    if t.startswith("/controle"):
        telegram_controle(chat_id, t)
        return ""
    if t in ("/link", "/endereco"):
        url = estado_tunel.get("url") or ""
        casa = f"http://{ip_da_rede()}:{PORTA}"
        return (f"🏠 Em casa (Wi-Fi): {casa}\n" + (f"🌍 De qualquer lugar (seguro, com microfone): {url}" if url else
                "🌍 O acesso de fora está desligado (ligue no site, em Mais › Acesso de fora)."))
    if t in ("/lembretes",):
        itens = [l for l in ler_json(ARQ_LEMBRETES, []) if isinstance(l, dict) and l.get("usuario") == usuario]
        return "Seus lembretes:\n" + "\n".join(descrever_lembrete(l) for l in sorted(itens, key=lambda l: l["quando"])) \
            if itens else "Você não tem lembretes. Ex: \"me lembra amanhã às 7 de levar o carregador\"."
    if t in ("/tvs", "/aparelhos"):
        linhas = [f"{ICONES_TEXTO.get(d.get('tipo'), '🔌')} {d['nome']}" for d in listar_dispositivos_salvos()]
        return "Aparelhos da casa:\n" + ("\n".join(linhas) or "(nenhum)")
    if t in ("/ajuda", "/help"):
        return ("Escreva ou mande áudio do seu jeito, ex: \"desliga a TV da sala\", \"abaixa o som\", "
                "\"me lembra amanhã às 7 de levar o carregador\", \"passa o filme Vingadores na sala\".\n"
                "/controle controle remoto com botões · /lembretes seus lembretes · /link endereço do site · /tvs aparelhos · "
                "/sair sair do bot.")
    if t.startswith("/"):
        return "Não conheço esse comando. Mande /ajuda."
    if not chat_liberado("telegram:" + usuario):
        return "Calma! Muitas mensagens em 1 minuto."
    if ia_configurada():
        conversa = historico_telegram.setdefault(chat_id, [])
        conversa.append({"role": "user", "content": t[:2000]})
        del conversa[:-10]
        while conversa and conversa[0]["role"] != "user":
            conversa.pop(0)
        try:
            resposta, _acoes = conversar_ia([dict(m) for m in conversa], usuario)
            conversa.append({"role": "assistant", "content": resposta})
            return resposta
        except ErroIA as erro:
            conversa.pop()
            aviso_ia = f" (A IA não respondeu: {erro})"
    else:
        aviso_ia = ""
    aparelhos = listar_dispositivos_salvos()
    passos, cena, resposta = entender_comando(t, aparelhos, listar_cenas_salvas())
    if passos is None and cena is None:
        return resposta + aviso_ia
    if cena is not None:
        return resposta if iniciar_cena(cena, "telegram", usuario) else f"A cena \"{cena['nome']}\" já está rodando."
    erros = []
    for passo in passos:
        ok, _desc, erro, _codigo = executar_passo(passo, aparelhos, "telegram", usuario)
        if not ok:
            erros.append(erro)
    return ("Não consegui: " + "; ".join(erros)) if erros else resposta


ICONES_TEXTO = {"tv": "📺", "notebook": "💻", "celular": "📱", "servidor": "🖥️"}


LANCADOR_WIN7 = """@echo off
title Casa Conectada - servidor (deixe esta janela aberta)
cd /d "%~dp0app\\servidor"
set "ADB_PATH=%~dp0app\\platform-tools\\adb.exe"
netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo O servidor ja esta ligado.
  timeout /t 4 >nul
  exit /b
)
:ligar
echo Ligando o servidor... deixe esta janela aberta.
echo Para desligar, feche a janela.
echo.
"%~dp0python\\python.exe" -X utf8 servidor.py
if errorlevel 3 if not errorlevel 4 (
  echo.
  echo Atualizacao instalada! Religando o servidor...
  timeout /t 3 >nul
  goto ligar
)
if errorlevel 1 (
  echo.
  echo O servidor caiu. Religando em 10 segundos... ^(feche esta janela pra desligar de vez^)
  timeout /t 10 >nul
  goto ligar
)
echo.
echo O servidor parou. Se apareceu erro acima, tire um print e mande pro Claude.
pause
"""


def area_de_trabalho():
    """A pasta da Área de Trabalho, perguntando pro Windows (pode estar no OneDrive e ter nome em português)."""
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                        "Write-Output (New-Object -ComObject WScript.Shell).SpecialFolders.Item('Desktop')"],
                       capture_output=True, timeout=90, creationflags=SEM_JANELA)
    texto = r.stdout.decode("utf-8", "replace").strip().lstrip("\ufeff")
    return Path(texto) if texto and Path(texto).is_dir() else None


def criar_atalho_na_mesa(alvo, pasta, icone):
    """Cria (ou refaz) o atalho CASA CONECTADA com o ícone da casinha. Devolve a Área de Trabalho, ou None se não deu."""
    mesa = area_de_trabalho()
    if mesa is None:
        return None
    atalho = mesa / "CASA CONECTADA.lnk"
    ps = ("$a=(New-Object -ComObject WScript.Shell).CreateShortcut($env:CC_ATALHO);$a.TargetPath=$env:CC_ALVO;"
          "$a.WorkingDirectory=$env:CC_BASE;$a.IconLocation=$env:CC_ICONE;$a.Save()")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=90, creationflags=SEM_JANELA,
                       env=dict(os.environ, CC_ATALHO=str(atalho), CC_ALVO=str(alvo), CC_BASE=str(pasta), CC_ICONE=str(icone)))
    if r.returncode != 0 or not atalho.is_file():
        print("Não consegui criar o atalho novo:", r.stderr.decode("utf-8", "replace")[-200:])
        return None
    return mesa


def arrumar_atalho_pc():
    """No PC principal: deixa um atalho só na Área de Trabalho (a casinha). O .bat de engrenagem vai pra pasta "atalhos".
    Ele só sai da mesa quando o servidor for aberto pela casinha: o cmd se perde se o .bat que está rodando some."""
    if sys.platform != "win32" or PASTA_APP.name == "app":
        return
    try:
        icone = next((i for i in (PASTA_APP / "icone.ico", PASTA_SITE / "icone.ico") if i.is_file()), None)
        mesa = area_de_trabalho()
        if mesa is None or icone is None:
            return
        velho, pasta = mesa / "CASA CONECTADA.bat", mesa / "atalhos"
        if not velho.is_file():
            return
        texto = velho.read_bytes()
        marca = b'set "CASA_LANCADOR=atalhos"'
        if b"python\\meusite" not in texto or b'set "CASA_RELIGA=1"' not in texto:
            return  # não é o nosso
        novo = pasta / "CASA CONECTADA.bat"
        if os.environ.get("CASA_LANCADOR") == "atalhos":
            os.replace(velho, PASTA_APP / "CASA CONECTADA.da-mesa.bat.txt")  # guarda uma cópia, não apaga
            print("Pronto: agora só tem a casinha na Área de Trabalho.")
            return
        if novo.is_file() and marca in novo.read_bytes():
            return  # já está pronto, só falta abrirem por ela
        pasta.mkdir(exist_ok=True)
        if novo.is_file():
            shutil.copy2(novo, pasta / "CASA CONECTADA.antigo.bat.txt")
        novo.write_bytes(texto.replace(b'set "CASA_RELIGA=1"', b'set "CASA_RELIGA=1"\r\n' + marca))
        if criar_atalho_na_mesa(novo, pasta, icone):
            print("Atalho da casinha arrumado. Feche esta janela e abra por ele: a engrenagem some sozinha.")
    except Exception as erro:  # é só o atalho: nunca derruba o servidor
        print("Não consegui arrumar o atalho:", erro)


def arrumar_atalho_win7():
    """Só no pacote do Windows 7: atalho CASA CONECTADA com a casinha, que religa o servidor se ele cair.
    Não mexe no .bat antigo de CasaConectadaApp: ele pode estar rodando agora, e o cmd se perde se o arquivo muda no meio."""
    base = PASTA_APP.parent
    if sys.platform != "win32" or PASTA_APP.name != "app" or not (base / "python" / "python.exe").is_file():
        return
    marca = base / "atalho-novo.txt"
    if marca.exists():
        return
    try:
        lancador, icone = base / "Ligar Casa Conectada.bat", base / "icone.ico"
        lancador.write_bytes(LANCADOR_WIN7.replace("\n", "\r\n").encode("ascii"))
        shutil.copy2(PASTA_SITE / "icone.ico", icone)
        mesa = criar_atalho_na_mesa(lancador, base, icone)
        if mesa is None:
            return
        velho = mesa / "CASA CONECTADA.bat"  # o de engrenagem: guarda, não apaga (só se for o que o instalador fez)
        if velho.is_file() and "CasaConectadaApp" in velho.read_text(encoding="cp1252", errors="replace"):
            os.replace(velho, base / "atalho-antigo.bat.txt")
        marca.write_text("ok", encoding="utf-8")
        print("Atalho CASA CONECTADA da Área de Trabalho atualizado (com a casinha).")
    except Exception as erro:  # é só o atalho: nunca derruba o servidor
        print("Não consegui arrumar o atalho:", erro)


def laco_codigo_novo():
    """Quando o servidor.py muda (atualização feita pelo Claude ou à mão), religa sozinho com o código novo.
    Só funciona quando foi ligado pelo atalho CASA CONECTADA (ele religa quando o servidor sai com código 3)."""
    if not os.environ.get("CASA_RELIGA"):
        return
    import py_compile
    arquivo = Path(__file__).resolve()
    try:
        visto = arquivo.stat().st_mtime
    except OSError:
        return
    while True:
        time.sleep(5)
        try:
            agora = arquivo.stat().st_mtime
        except OSError:
            continue
        if agora == visto:
            continue
        time.sleep(3)  # espera terminar de gravar
        try:
            agora = arquivo.stat().st_mtime
            py_compile.compile(str(arquivo), doraise=True)
            teste = subprocess.run([sys.executable, str(arquivo), "--checar"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=90, creationflags=SEM_JANELA,
                                   env=dict(os.environ, CASA_RELIGA=""))
            if teste.returncode != 0:
                raise ValueError((teste.stdout + teste.stderr).strip()[-300:])
        except (OSError, ValueError, subprocess.TimeoutExpired, py_compile.PyCompileError) as erro:
            print("Código novo com erro, continuo no antigo:", erro)
            visto = agora
            continue
        print("\nO servidor.py mudou: religando com o código novo...")
        registrar("servidor", "servidor", "Religou sozinho com o código novo", True)
        reiniciar_servidor()
        return


def telegram_ouvir(chat_id, audio, token):
    """Baixa o áudio que mandaram no Telegram e transcreve. Devolve o texto (ou "" se não deu)."""
    try:
        if int(audio.get("file_size") or 0) > 15 * 1024 * 1024 or int(audio.get("duration") or 0) > 300:
            telegram_enviar(chat_id, "Áudio muito grande. Mande até 5 minutos.")
            return ""
        telegram_api("sendChatAction", {"chat_id": chat_id, "action": "typing"}, token=token)
        info = telegram_api("getFile", {"file_id": audio["file_id"]}, token=token)
        with urllib.request.urlopen(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=60) as r:
            dados = r.read(16 * 1024 * 1024)
        texto = transcrever_audio(dados, audio.get("mime_type") or "audio/ogg")
    except ErroIA as erro:
        telegram_enviar(chat_id, str(erro))
        return ""
    except Exception as erro:  # nunca derruba o laço
        telegram_enviar(chat_id, f"Não consegui ouvir o áudio ({erro.__class__.__name__}).")
        return ""
    if not texto:
        telegram_enviar(chat_id, "Não entendi nada no áudio. Tenta de novo?")
        return ""
    telegram_enviar(chat_id, f"🎤 Você disse: \"{texto}\"")
    return texto


def telegram_foto(chat_id, msg, token):
    """Mandaram uma foto: a IA olha e responde (a legenda vira a pergunta)."""
    try:
        telegram_api("sendChatAction", {"chat_id": chat_id, "action": "typing"}, token=token)
        maior = max(msg["photo"], key=lambda f: f.get("file_size", 0))
        info = telegram_api("getFile", {"file_id": maior["file_id"]}, token=token)
        with urllib.request.urlopen(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=60) as r:
            dados = r.read(10 * 1024 * 1024)
        pergunta = msg.get("caption") or "O que tem nesta imagem? Se for um problema, um texto ou uma conta, ajude."
        telegram_enviar(chat_id, gemini_ver_imagem(dados, pergunta))
    except ErroIA as erro:
        telegram_enviar(chat_id, str(erro))
    except Exception as erro:
        telegram_enviar(chat_id, f"Não consegui ver a foto ({erro.__class__.__name__}).")


def laco_telegram():
    """Fica perguntando ao Telegram se chegou mensagem (long polling). Não precisa abrir porta no roteador."""
    deslocamento = 0
    token_atual = ""
    while True:
        cfg = config_telegram()
        token = cfg["token"]
        if not token:
            estado_telegram.update(rodando=False, erro="", bot="")
            time.sleep(5)
            continue
        try:
            if token != token_atual:
                eu = telegram_api("getMe", token=token)
                estado_telegram["bot"] = eu.get("username", "")
                token_atual = token
                deslocamento = 0
            estado_telegram.update(rodando=True, erro="")
            novidades = telegram_api("getUpdates", {"offset": deslocamento, "timeout": 50,
                                                    "allowed_updates": ["message", "callback_query"]}, limite=65, token=token)
            for u in novidades or []:
                deslocamento = max(deslocamento, u.get("update_id", 0) + 1)
                if u.get("callback_query"):
                    telegram_botao(u["callback_query"], token)
                    continue
                msg = u.get("message") or {}
                texto = msg.get("text")
                chat = msg.get("chat") or {}
                if chat.get("type") != "private":
                    continue
                if msg.get("photo") and str(chat.get("id")) in config_telegram()["chats"]:
                    threading.Thread(target=telegram_foto, args=(chat["id"], msg, token), daemon=True).start()
                    continue
                audio = msg.get("voice") or msg.get("audio")
                if not texto and audio and str(chat.get("id")) in config_telegram()["chats"]:
                    texto = telegram_ouvir(chat["id"], audio, token)
                if not texto:
                    continue
                nome = (msg.get("from") or {}).get("first_name") or "você"
                try:
                    telegram_api("sendChatAction", {"chat_id": chat["id"], "action": "typing"}, token=token)
                except Exception:
                    pass
                try:
                    resposta = responder_telegram(chat["id"], texto, nome)
                except Exception as erro:  # nunca derruba o laço
                    resposta = f"Deu um erro aqui: {erro}"
                if resposta:
                    telegram_enviar(chat["id"], resposta)
        except urllib.error.HTTPError as erro:
            estado_telegram.update(rodando=False, erro=("Token recusado pelo Telegram. Confira e cole de novo."
                                                         if erro.code in (401, 404) else f"O Telegram respondeu {erro.code}."))
            token_atual = ""
            time.sleep(30 if erro.code in (401, 404) else 10)
        except Exception as erro:
            estado_telegram.update(rodando=False, erro=f"Sem conexão com o Telegram ({erro.__class__.__name__}).")
            time.sleep(10)


@app.route("/api/servidor/reiniciar", methods=["POST"])
@exige_admin
def rota_reiniciar_servidor():
    """Religa o servidor (o atalho CASA CONECTADA liga de novo sozinho). Serve pra carregar código novo."""
    if not os.environ.get("CASA_RELIGA"):
        return jsonify({"erro": "Este servidor não foi ligado pelo atalho CASA CONECTADA novo, então não volta sozinho. "
                                "Feche a janela dele e abra o atalho de novo."}), 409
    registrar("site", request.usuario, "Reiniciou o servidor", True)
    reiniciar_servidor()
    return jsonify({"ok": True})


@app.route("/api/telegram", methods=["GET", "POST"])
@exige_admin
def rota_telegram():
    cfg = config_telegram()
    if request.method == "POST":
        dados = request.get_json(silent=True) or {}
        acao = dados.get("acao")
        if acao == "token":
            token = re.sub(r"\s+", "", str(dados.get("token", "")))  # o celular às vezes põe espaço depois dos dois-pontos
            if token and not TOKEN_TELEGRAM_RE.match(token):
                return jsonify({"erro": "Esse token não parece certo. Ele é tipo 123456789:ABC... (copie do @BotFather)."}), 400
            if token:
                try:
                    telegram_api("getMe", token=token)
                except urllib.error.HTTPError:
                    return jsonify({"erro": "O Telegram recusou esse token."}), 400
                except Exception:
                    return jsonify({"erro": "Não consegui falar com o Telegram. O PC está com internet?"}), 502
            cfg["token"] = token
            if not token:
                cfg["chats"] = {}
            salvar_config_telegram(cfg)
            registrar("site", request.usuario, "Configurou o bot do Telegram" if token else "Desligou o bot do Telegram", True)
        elif acao == "codigo":
            estado_telegram.update(codigo=f"{secrets.randbelow(1000000):06d}", codigo_usuario=request.usuario,
                                   codigo_expira=time.time() + 600, tentativas=0)
        elif acao == "remover":
            cfg["chats"].pop(str(dados.get("chat", "")), None)
            salvar_config_telegram(cfg)
        else:
            return jsonify({"erro": "ação desconhecida"}), 400
        time.sleep(0.5)
        cfg = config_telegram()
    codigo = estado_telegram["codigo"] if time.time() < estado_telegram["codigo_expira"] else ""
    return jsonify({
        "configurado": bool(cfg["token"]),
        "rodando": estado_telegram["rodando"],
        "erro": estado_telegram["erro"],
        "bot": estado_telegram["bot"],
        "codigo": codigo if estado_telegram["codigo_usuario"] == request.usuario else "",
        "chats": [{"id": k, "nome": v.get("nome", ""), "usuario": v.get("usuario", "")} for k, v in cfg["chats"].items()],
    })


def procurar_no_inicio():
    """Ao ligar o servidor, confere se alguma TV mudou de IP e corrige sozinho."""
    try:
        _encontrados, atualizados, _sem_par = procurar_tvs()
        for a in atualizados:
            print("IP atualizado:", a)
            registrar("servidor", "servidor", f"IP atualizado: {a}", True)
    except Exception as erro:  # nunca derruba o servidor
        print("Não consegui procurar as TVs:", erro)


if __name__ == "__main__" and "--procurar" in sys.argv:
    preparar_pastas()
    print("Procurando TVs na rede (uns 10 segundos)...")
    achadas, mudancas, sem_par = procurar_tvs()
    if not achadas:
        print("Nenhuma TV com a depuração (ADB) ligada foi encontrada.")
    for e in achadas:
        nome = e.get("nome") or "(não cadastrada)"
        extra = "" if e["autorizado"] else "  <- aceite a permissão que apareceu na TV e rode de novo"
        print(f"  {e['ip']:15}  {nome:20}  {e['modelo']}{extra}")
    if any(not e.get("cadastrado") for e in achadas) and sem_par:
        print("Achei TV que o site não reconheceu. Abra o site > Aparelhos > Procurar TVs e diga qual é:",
              ", ".join(d["nome"] for d in sem_par))
    for a in mudancas:
        print("IP atualizado no site:", a)
    if achadas and not mudancas:
        print("Os IPs do site já estavam certos.")
    sys.exit(0)

def checar_codigo():
    """Confere se tudo que o início do servidor usa existe (pra não religar com código quebrado)."""
    fonte = Path(__file__).read_text(encoding="utf-8")
    bloco = fonte[fonte.rindex('if __name__ == "__main__":'):]
    faltando = [n for n in re.findall(r"target=([A-Za-z_]\w*)", bloco) if n not in globals()]
    if faltando:
        print("Falta no código:", ", ".join(faltando))
        sys.exit(1)
    with app.test_client() as c:
        if c.get("/").status_code >= 500:
            print("A página inicial deu erro")
            sys.exit(1)
    print("Código OK")
    sys.exit(0)


if __name__ == "__main__":
    if "--checar" in sys.argv:
        checar_codigo()
    if "--tirar-codigo" in sys.argv:
        tirar_codigo_pelo_terminal(sys.argv[-1])
        sys.exit(0)
    print(f"Dados e arquivos em: {PASTA_DADOS}")
    if ler_chave_ia():
        print("IA: Claude (Anthropic)")
    elif ler_chave_gemini():
        print("IA: Google Gemini")
    else:
        print(f"IA desligada: cole a chave do Gemini em {ARQ_CHAVE_GEMINI}")
    print(f"No PC:             http://localhost:{PORTA}")
    print(f"Em outro aparelho: http://{ip_da_rede()}:{PORTA}  (mesma rede wi-fi)")
    threading.Thread(target=laco_agendador, daemon=True).start()
    threading.Thread(target=procurar_no_inicio, daemon=True).start()
    try:
        nova = publicar_se_mudou()
        if nova:
            print(f"Versão {nova['versao']} publicada para os outros servidores da casa.")
    except Exception as erro:
        print("Não consegui publicar a versão:", erro)
    cfg_atualiza = config_atualiza()
    print(f"Versão deste servidor: {nome_versao(versao_local())}"
          + ("  (fonte das atualizações)" if cfg_atualiza["publica"] else "  (recebe atualizações)")
          + ("  · servidor principal da casa" if cfg_atualiza["hub"] else ""))
    threading.Thread(target=laco_atualizacoes, daemon=True).start()
    threading.Thread(target=laco_sync, daemon=True).start()
    threading.Thread(target=ler_temperaturas, daemon=True).start()  # já deixa a temperatura pronta
    threading.Thread(target=laco_presenca, daemon=True).start()
    threading.Thread(target=laco_backup, daemon=True).start()
    threading.Thread(target=laco_alertas, daemon=True).start()
    threading.Thread(target=laco_internet, daemon=True).start()
    threading.Thread(target=laco_lista_anuncios, daemon=True).start()
    threading.Thread(target=laco_timers, daemon=True).start()
    threading.Thread(target=laco_conexao, daemon=True).start()
    threading.Thread(target=laco_telegram, daemon=True).start()
    threading.Thread(target=laco_uso_tv, daemon=True).start()
    threading.Thread(target=laco_alarmes, daemon=True).start()
    threading.Thread(target=laco_lembretes, daemon=True).start()
    threading.Thread(target=atualizar_apps_das_tvs, daemon=True).start()
    threading.Thread(target=laco_codigo_novo, daemon=True).start()
    threading.Thread(target=arrumar_atalho_win7, daemon=True).start()
    threading.Thread(target=arrumar_atalho_pc, daemon=True).start()
    threading.Thread(target=laco_tunel, daemon=True).start()
    threading.Thread(target=laco_descanso, daemon=True).start()
    threading.Thread(target=laco_tvs, daemon=True).start()
    threading.Thread(target=laco_teste_tela, daemon=True).start()
    if sys.platform == "win32" or os.environ.get("CASA_AGENTE_TESTE"):
        threading.Thread(target=laco_agente_local, daemon=True).start()
    if not achar_ffmpeg():  # pra tela ao vivo no iPhone
        threading.Thread(target=instalar_ffmpeg, daemon=True).start()
    if not tem_av():  # decodificador sem atraso pra tela ao vivo no celular
        threading.Thread(target=instalar_av, daemon=True).start()
    if config_bloqueador()["ligado"]:
        threading.Thread(target=ligar_bloqueador, daemon=True).start()
    if sys.platform == "win32" and achar_cloudflared():
        try:  # túneis velhos que ficaram rodando de religamentos antigos (menos o atual)
            manter = ler_json(ARQ_TUNEL, {}).get("pid") or 0
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Get-Process cloudflared -ErrorAction SilentlyContinue | Where-Object {{ $_.Id -ne {int(manter)} }} | "
                            "Stop-Process -Force"], capture_output=True, timeout=20, creationflags=SEM_JANELA)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    if ler_json(ARQ_TUNEL, {}).get("ligado"):
        ligar_tunel()
    app.run(host="0.0.0.0", port=PORTA, threaded=True)
