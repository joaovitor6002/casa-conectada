"""Componente de vídeo (PyAV) pro Python portátil do pacote do Windows 7, que vem sem ele e sem pip.
Baixa uma vez do endereço oficial (PyPI), ou do PC principal da casa, e só usa se a assinatura sha256 bater."""
import hashlib
import io
import os
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

NOME = "av-12.3.0-cp38-cp38-win_amd64.whl"  # a última que aceita Python 3.8 (o último do Windows 7)
URL = "https://files.pythonhosted.org/packages/11/2d/eca0b61697352aaf14a68e9eb80dcc0eaca43744c24ccc5196b88c83bb5f/" + NOME
SHA = "7faadac791efee412f17309a3471d3a64f84a1761c3dfb360b8eda26dfc60f70"
_trava = threading.Lock()


def serve_aqui():
    return sys.platform == "win32" and sys.version_info[:2] == (3, 8) and sys.maxsize > 2 ** 32


def baixar(enderecos):
    """Os bytes do componente, conferidos. Tenta os endereços na ordem."""
    erros = []
    for url in enderecos:
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                dados = r.read(60_000_000)
            if hashlib.sha256(dados).hexdigest() == SHA:
                return dados
            erros.append("o arquivo veio diferente do oficial")
        except (OSError, ValueError) as e:
            erros.append(str(e))
    raise RuntimeError("Não deu pra baixar o componente de vídeo: " + "; ".join(erros)[:200])


def preparar_video(pasta, extras=()):
    """Deixa o "import av" funcionando (instala se precisar). Levanta RuntimeError com um texto que dá pra mostrar."""
    try:
        import av  # noqa: F401
        return
    except ImportError:
        pass
    if not serve_aqui():
        raise RuntimeError("Falta o componente de vídeo neste computador. No terminal: python -m pip install av")
    with _trava:
        destino = Path(pasta) / "av-12.3.0"
        pronto = destino / "pronto.txt"
        if not pronto.is_file():
            print("Baixando o componente de vídeo (26 MB, uma vez só)...")
            dados = baixar([URL, *extras])
            destino.mkdir(parents=True, exist_ok=True)
            raiz = destino.resolve()
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                for nome in z.namelist():
                    alvo = (raiz / nome).resolve()
                    if raiz not in alvo.parents:
                        raise RuntimeError("Arquivo estranho no componente de vídeo.")
                z.extractall(str(raiz))
            pronto.write_text("ok", encoding="utf-8")
            print("Componente de vídeo pronto: agora dá pra ver esta tela pelo site.")
        if str(destino) not in sys.path:
            sys.path.append(str(destino))
        import importlib
        importlib.invalidate_caches()
        try:
            importlib.import_module("av")
        except (ImportError, OSError) as e:
            raise RuntimeError(f"O componente de vídeo não abriu neste Windows: {e}")


def guardar_para_a_casa(pasta):
    """No PC principal: uma cópia conferida pra entregar a quem não consegue baixar da internet."""
    arq = Path(pasta) / NOME
    with _trava:
        if not arq.is_file() or hashlib.sha256(arq.read_bytes()).hexdigest() != SHA:
            arq.parent.mkdir(parents=True, exist_ok=True)
            novo = arq.with_suffix(".parte")
            novo.write_bytes(baixar([URL]))
            os.replace(novo, arq)
    return arq
