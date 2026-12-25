"""Testa num Windows de verdade o atalho novo do pacote do Windows 7 (arrumar_atalho_win7)."""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
raiz = Path(__file__).resolve().parent.parent
fonte = (raiz / "servidor" / "servidor.py").read_text(encoding="utf-8")
bloco = fonte[fonte.index("LANCADOR_WIN7 = "):fonte.index("def laco_codigo_novo():")]
base = Path(tempfile.mkdtemp()) / "CasaConectadaApp"
app = base / "app"
(app / "servidor").mkdir(parents=True)
(base / "python").mkdir()
shutil.copytree(raiz / "site-online", app / "site-online")
subprocess.run(["powershell", "-NoProfile", "-Command", "exit 0"], check=True)
mesa = Path(os.environ["USERPROFILE"]) / "Desktop"
mesa.mkdir(exist_ok=True)
velho = mesa / "CASA CONECTADA.bat"
velho.write_text('@echo off\ncall "%s\\CASA CONECTADA.bat"\n' % base)
g = dict(sys=sys, os=os, shutil=shutil, subprocess=subprocess, Path=Path, SEM_JANELA=subprocess.CREATE_NO_WINDOW,
         PASTA_APP=app, PASTA_SITE=app / "site-online")
exec(bloco, g)
g["arrumar_atalho_win7"]()
assert not (mesa / "CASA CONECTADA.lnk").exists(), "sem o python portátil não pode mexer"
(base / "python" / "python.exe").write_bytes(b"")
g["arrumar_atalho_win7"]()
lnk = mesa / "CASA CONECTADA.lnk"
assert lnk.is_file() and not velho.exists() and (base / "atalho-antigo.bat.txt").is_file() and (base / "atalho-novo.txt").is_file()
r = subprocess.run(["powershell", "-NoProfile", "-Command",
                    "$a=(New-Object -ComObject WScript.Shell).CreateShortcut($env:L);$a.TargetPath;$a.IconLocation;$a.WorkingDirectory"],
                   capture_output=True, text=True, env=dict(os.environ, L=str(lnk)))
print(r.stdout)
assert "Ligar Casa Conectada.bat" in r.stdout and "icone.ico" in r.stdout
# o lançador religa: servidor falso sai com 3 (atualizou) e depois com 0 (desligou)
bat = base / "Ligar Casa Conectada.bat"
teste = base / "teste.bat"
texto = bat.read_text().replace(r'"%~dp0python\python.exe"', '"%s"' % sys.executable)
teste.write_text(re.sub(r"timeout /t \d+ >nul", "ver >nul", texto))
(app / "servidor" / "servidor.py").write_text(
    "import os,sys\nn=len(open('n','a+').read()) if False else (os.path.getsize('n') if os.path.exists('n') else 0)\n"
    "open('n','a').write('x')\nprint('vez',n)\nsys.exit([3,1,0][n])\n")
r = subprocess.run(["cmd", "/c", str(teste)], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
print(r.stdout)
assert all("vez %d" % i in r.stdout for i in range(3)) and "O servidor parou" in r.stdout


# ---- PC principal: engrenagem + casinha viram uma casinha só (com pasta de nome acentuado)
os.remove(lnk)
principal = mesa / "python" / "meusite"
principal.mkdir(parents=True)
shutil.copy2(app / "site-online" / "icone.ico", principal / "icone.ico")
velho.write_bytes(b'@echo off\r\nif exist "%~dp0..\\python\\meusite\\icone.ico" echo achei\r\nset "CASA_RELIGA=1"\r\necho lancador %CASA_LANCADOR%\r\n')
g.update(PASTA_APP=principal, PASTA_SITE=principal / "site-online")
g["arrumar_atalho_pc"]()
novo = mesa / "atalhos" / "CASA CONECTADA.bat"
assert velho.is_file() and novo.is_file() and lnk.is_file(), "a engrenagem só sai depois"
r = subprocess.run(["cmd", "/c", str(lnk)], capture_output=True, text=True, timeout=60)
print(r.stdout, r.stderr)
r = subprocess.run(["cmd", "/c", str(novo)], capture_output=True, text=True, timeout=60)
print(r.stdout)
assert "achei" in r.stdout and "lancador atalhos" in r.stdout
os.environ["CASA_LANCADOR"] = "atalhos"
g["arrumar_atalho_pc"]()
assert not velho.exists() and lnk.is_file() and (principal / "CASA CONECTADA.da-mesa.bat.txt").is_file()
r = subprocess.run(["powershell", "-NoProfile", "-Command", "(New-Object -ComObject WScript.Shell).CreateShortcut($env:L).TargetPath"],
                   capture_output=True, text=True, env=dict(os.environ, L=str(lnk)))
print(r.stdout)
assert r.stdout.strip().lower() == str(novo).lower()
print("ATALHO OK")
