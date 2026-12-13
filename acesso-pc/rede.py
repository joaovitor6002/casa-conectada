"""Coisas de rede que o programa e o acordador usam: o "pacote mágico" pra ligar um computador (Wake-on-LAN),
os endereços físicos (MAC) deste aparelho e o IP dele na rede de casa. Só usa a biblioteca padrão do Python."""
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time

MAC_RE = re.compile(r"^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$", re.I)


def mac_normal(mac):
    mac = str(mac or "").strip().lower().replace("-", ":")
    return mac if MAC_RE.match(mac) and mac not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff") else ""


def ip_local():
    """O IP deste aparelho na rede de casa (não manda nada pela internet: só escolhe a rota)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def _sem_janela():
    return 0x08000000 if sys.platform == "win32" else 0


def placas_de_rede():
    """Lista as placas de rede físicas: [{"nome", "mac", "tipo": "cabo"|"wifi"|"?", "ligada"}]."""
    placas = []
    if sys.platform == "win32":
        try:
            cmd = ("Get-NetAdapter -Physical | Select-Object Name,InterfaceDescription,MacAddress,MediaType,"
                   "PhysicalMediaType,Status | ConvertTo-Json -Compress")
            saida = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                                   capture_output=True, text=True, timeout=20, creationflags=_sem_janela()).stdout
            dados = json.loads(saida or "[]")
            if isinstance(dados, dict):
                dados = [dados]
            for d in dados:
                mac = mac_normal(d.get("MacAddress"))
                if not mac:
                    continue
                meio = f"{d.get('MediaType', '')} {d.get('PhysicalMediaType', '')}".lower()
                tipo = "wifi" if ("802.11" in meio or "wireless" in meio or "wi-fi" in meio) else ("cabo" if "802.3" in meio else "?")
                placas.append({"nome": str(d.get("Name") or d.get("InterfaceDescription") or "")[:60], "mac": mac,
                               "tipo": tipo, "ligada": str(d.get("Status", "")).lower() == "up"})
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    else:
        base = "/sys/class/net"
        for nome in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if nome == "lo" or not os.path.exists(os.path.join(base, nome, "device")):
                continue  # só as placas de verdade
            try:
                mac = mac_normal(open(os.path.join(base, nome, "address")).read())
                estado = open(os.path.join(base, nome, "operstate")).read().strip()
            except OSError:
                continue
            if mac:
                tipo = "wifi" if os.path.exists(os.path.join(base, nome, "wireless")) else "cabo"
                placas.append({"nome": nome, "mac": mac, "tipo": tipo, "ligada": estado == "up"})
    if not placas:  # último recurso
        import uuid
        n = uuid.getnode()
        if not (n >> 40) & 1:  # (se o bit de "inventado" estiver ligado, não é uma placa de verdade)
            placas.append({"nome": "", "mac": ":".join(f"{(n >> s) & 0xff:02x}" for s in range(40, -1, -8)), "tipo": "?", "ligada": True})
    return placas


def pacote_magico(mac):
    mac = mac_normal(mac)
    if not mac:
        raise ValueError("endereço físico (MAC) inválido")
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def mandar_pacote_magico(macs, ip=None):
    """Manda o pacote mágico pra rede de casa (broadcast geral e da sub-rede, portas 9 e 7). Devolve quantos mandou."""
    destinos = {"255.255.255.255"}
    meu = ip or ip_local()
    if meu:
        try:
            destinos.add(str(ipaddress.ip_network(meu + "/24", strict=False).broadcast_address))
        except ValueError:
            pass
    enviados = 0
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for mac in macs:
            try:
                pacote = pacote_magico(mac)
            except ValueError:
                continue
            for _vez in range(3):  # 3 vezes: UDP pode se perder
                for d in destinos:
                    for porta in (9, 7):
                        try:
                            s.sendto(pacote, (d, porta))
                            enviados += 1
                        except OSError:
                            pass
                time.sleep(0.05)
    finally:
        s.close()
    return enviados


class Limitador:
    """Não deixa ninguém usar este aparelho pra mandar pacote mágico sem parar."""

    def __init__(self, por_minuto=6):
        self.por_minuto, self.vezes = por_minuto, []

    def pode(self):
        agora = time.time()
        self.vezes = [t for t in self.vezes if agora - t < 60]
        if len(self.vezes) >= self.por_minuto:
            return False
        self.vezes.append(agora)
        return True


def versao_tupla(texto):
    """'acesso-v2.1.12' ou '2.1.12' -> (2, 1, 12)"""
    numeros = re.findall(r"\d+", str(texto).split("v", 1)[-1] if "v" in str(texto) else str(texto))
    return tuple(int(n) for n in numeros[:4]) or (0,)
