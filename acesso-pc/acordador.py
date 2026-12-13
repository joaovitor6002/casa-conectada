"""Casa Conectada Acordador: deixa um aparelho que fica sempre ligado em casa (Orange Pi, Raspberry, um PC velho)
ligar os outros computadores pela rede (Wake-on-LAN) quando você pede pelo app de acesso.

Não precisa instalar nada além do Python 3.9+:   python3 acordador.py
(junto com agente.py e rede.py na mesma pasta, ou rodando de dentro do repositório).

Ele ganha um ID (como o programa do computador), aparece como "Ligado" no app e, quando você aperta "Ligar" num
aparelho desligado, manda o "sinal de ligar" (pacote mágico) pra rede da casa. Não vê tela nem mexe em nada.
"""
import json
import os
import secrets
import socket
import sys
import threading
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
for _p in (AQUI, os.path.join(AQUI, "..", "servidor")):
    if os.path.isfile(os.path.join(_p, "agente.py")) and _p not in sys.path:
        sys.path.insert(0, _p)
import agente as ag  # noqa: E402  (só o WebSocket)
import rede  # noqa: E402

VERSAO = "1.0"
SINAL = os.environ.get("CASA_SINAL", "https://0.peerjs.com")
PREFIXO = "cc-"


def ler_config():
    pasta = os.path.join(os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config"), "CasaConectadaAcordador")
    os.makedirs(pasta, exist_ok=True)
    arq = os.path.join(pasta, "config.json")
    try:
        with open(arq, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not str(cfg.get("id", "")).isdigit() or len(str(cfg["id"])) != 9:
        cfg["id"] = str(100_000_000 + secrets.randbelow(900_000_000))
    cfg.setdefault("nome", "Acordador " + socket.gethostname())
    with open(arq, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return cfg


def rodar(cfg):
    limitador = rede.Limitador()
    macs = [p["mac"] for p in rede.placas_de_rede()][:4]
    espera = 2
    while True:
        try:
            url = SINAL.replace("wss://", "https://").replace("ws://", "http://")
            ws = ag.conectar_ws(url, f"/peerjs?key=peerjs&id={PREFIXO}{cfg['id']}&token={secrets.token_hex(6)}&version=1.5.4")
            vivo = threading.Event()

            def batimento():
                while not vivo.wait(5):
                    try:
                        ws.enviar_json({"type": "HEARTBEAT"})
                    except (OSError, ConnectionError):
                        ws.fechar()
                        break
            threading.Thread(target=batimento, daemon=True).start()
            try:
                while True:
                    _op, dados = ws.receber()
                    try:
                        m = json.loads(dados)
                    except ValueError:
                        continue
                    t, origem, p = m.get("type"), m.get("src", ""), m.get("payload") or {}
                    meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
                    if t == "OPEN":
                        espera = 2
                        print(time.strftime("%H:%M:%S"), "Pronto. ID:", cfg["id"][:3], cfg["id"][3:6], cfg["id"][6:], flush=True)
                    elif t == "ID-TAKEN":
                        raise ConnectionError("ID ocupado (já tem outro acordador com esse ID aberto?)")
                    elif t == "OFFER" and meta.get("t") == "ping":
                        ws.enviar_json({"type": "ANSWER", "dst": origem, "payload": {
                            "sdp": {"type": "answer", "sdp": "v=0\r\n"}, "type": "media", "browser": "casaconectada",
                            "connectionId": str(p.get("connectionId", ""))[:40],
                            "metadata": {"t": "pong", "nome": cfg["nome"], "versao": "acordador-" + VERSAO, "so": sys.platform,
                                         "macs": macs, "acordador": True, "so_acordador": True}}})
                    elif t == "OFFER" and meta.get("t") == "acordar":
                        alvos = [x for x in (meta.get("macs") or [])[:4] if rede.mac_normal(x)]
                        if alvos and limitador.pode():
                            n = rede.mandar_pacote_magico(alvos)
                            print(time.strftime("%H:%M:%S"), "Sinal de ligar pra", ", ".join(alvos), f"({n} pacotes)", flush=True)
            finally:
                vivo.set()
                ws.fechar()
        except Exception as e:
            print(time.strftime("%H:%M:%S"), "Sem conexão com o ponto de encontro:", e, flush=True)
        time.sleep(espera)
        espera = min(30, espera * 2)


if __name__ == "__main__":
    c = ler_config()
    print(f"Casa Conectada Acordador {VERSAO} - adicione o ID {c['id']} nos Favoritos do app pra ele ajudar a ligar os outros.", flush=True)
    rodar(c)
