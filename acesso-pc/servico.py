"""Modo serviço do Casa Conectada Acesso (Windows): deixa ver e mexer na tela de bloqueio, no Ctrl+Alt+Del e nas
janelas de administrador (UAC), como o AnyDesk instalado.

Como funciona:
- Um serviço do Windows (instalado só se o dono pedir, com a pergunta de administrador) roda como sistema.
- Ele abre o programa de acesso ("--sistema") na sessão de quem está na frente do computador, também como sistema:
  assim o programa consegue ler e controlar a "área de trabalho segura" (tela de bloqueio e UAC).
- Se o programa fechar (ou a pessoa trocar de usuário), o serviço abre de novo.
- O programa pode pedir pro serviço apertar Ctrl+Alt+Del (SendSAS), que só um serviço pode fazer.

Tudo com ctypes (sem pywin32).
"""
import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes as W

NOME_SERVICO = "CasaConectadaAcesso"
EVENTO_SAS = "Global\\CasaConectadaAcessoSAS"

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)

SERVICE_WIN32_OWN_PROCESS = 0x10
SERVICE_STOPPED, SERVICE_START_PENDING, SERVICE_STOP_PENDING, SERVICE_RUNNING = 1, 2, 3, 4
SERVICE_ACCEPT_STOP, SERVICE_ACCEPT_SHUTDOWN, SERVICE_ACCEPT_SESSIONCHANGE = 0x1, 0x4, 0x80
SERVICE_CONTROL_STOP, SERVICE_CONTROL_INTERROGATE, SERVICE_CONTROL_SHUTDOWN, SERVICE_CONTROL_SESSIONCHANGE = 1, 4, 5, 0xE
TOKEN_ALL_ACCESS = 0xF01FF
MAXIMUM_ALLOWED = 0x02000000
TokenSessionId = 12
SecurityImpersonation, TokenPrimary = 2, 1
CREATE_UNICODE_ENVIRONMENT, CREATE_SUSPENDED, CREATE_BREAKAWAY_FROM_JOB = 0x400, 0x4, 0x01000000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x2000, 0x800
JobObjectExtendedLimitInformation = 9
INFINITE, WAIT_OBJECT_0, WAIT_TIMEOUT = 0xFFFFFFFF, 0, 0x102


class SERVICE_STATUS(ctypes.Structure):
    _fields_ = [("dwServiceType", W.DWORD), ("dwCurrentState", W.DWORD), ("dwControlsAccepted", W.DWORD),
                ("dwWin32ExitCode", W.DWORD), ("dwServiceSpecificExitCode", W.DWORD), ("dwCheckPoint", W.DWORD),
                ("dwWaitHint", W.DWORD)]


SERVICE_MAIN = ctypes.WINFUNCTYPE(None, W.DWORD, ctypes.POINTER(W.LPWSTR))
HANDLER_EX = ctypes.WINFUNCTYPE(W.DWORD, W.DWORD, W.DWORD, W.LPVOID, W.LPVOID)


class SERVICE_TABLE_ENTRYW(ctypes.Structure):
    _fields_ = [("lpServiceName", W.LPWSTR), ("lpServiceProc", SERVICE_MAIN)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                ("dwX", W.DWORD), ("dwY", W.DWORD), ("dwXSize", W.DWORD), ("dwYSize", W.DWORD),
                ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD), ("lpReserved2", W.LPVOID),
                ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", W.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD),
                ("SchedulingClass", W.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


# tipos certos de tudo que recebe "alças" (sem isso, a alça do próprio processo (-1) estoura no ctypes)
_H, _PH, _D = W.HANDLE, ctypes.POINTER(W.HANDLE), W.DWORD
for _dll, _nome, _args, _ret in (
        (kernel32, "GetCurrentProcess", [], _H), (kernel32, "CloseHandle", [_H], W.BOOL),
        (kernel32, "ResumeThread", [_H], _D), (kernel32, "AssignProcessToJobObject", [_H, _H], W.BOOL),
        (kernel32, "TerminateJobObject", [_H, W.UINT], W.BOOL), (kernel32, "SetInformationJobObject", [_H, ctypes.c_int, W.LPVOID, _D], W.BOOL),
        (kernel32, "CreateJobObjectW", [W.LPVOID, W.LPCWSTR], _H), (kernel32, "CreateEventW", [W.LPVOID, W.BOOL, W.BOOL, W.LPCWSTR], _H),
        (kernel32, "OpenEventW", [_D, W.BOOL, W.LPCWSTR], _H), (kernel32, "SetEvent", [_H], W.BOOL),
        (kernel32, "WaitForSingleObject", [_H, _D], _D), (kernel32, "WaitForMultipleObjects", [_D, _PH, W.BOOL, _D], _D),
        (kernel32, "GetExitCodeProcess", [_H, ctypes.POINTER(_D)], W.BOOL), (kernel32, "WTSGetActiveConsoleSessionId", [], _D),
        (advapi32, "OpenProcessToken", [_H, _D, _PH], W.BOOL),
        (advapi32, "DuplicateTokenEx", [_H, _D, W.LPVOID, ctypes.c_int, ctypes.c_int, _PH], W.BOOL),
        (advapi32, "SetTokenInformation", [_H, ctypes.c_int, W.LPVOID, _D], W.BOOL),
        (advapi32, "ConvertStringSecurityDescriptorToSecurityDescriptorW", [W.LPCWSTR, _D, ctypes.POINTER(W.LPVOID), W.LPVOID], W.BOOL),
        (wtsapi32, "WTSQueryUserToken", [W.ULONG, _PH], W.BOOL),
        (userenv, "CreateEnvironmentBlock", [ctypes.POINTER(W.LPVOID), _H, W.BOOL], W.BOOL),
        (userenv, "DestroyEnvironmentBlock", [W.LPVOID], W.BOOL)):
    _f = getattr(_dll, _nome)
    _f.argtypes, _f.restype = _args, _ret
kernel32.WTSGetActiveConsoleSessionId.restype = W.DWORD
advapi32.RegisterServiceCtrlHandlerExW.restype = ctypes.c_void_p
advapi32.RegisterServiceCtrlHandlerExW.argtypes = [W.LPCWSTR, HANDLER_EX, W.LPVOID]
advapi32.SetServiceStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(SERVICE_STATUS)]
advapi32.CreateProcessAsUserW.argtypes = [W.HANDLE, W.LPCWSTR, W.LPWSTR, W.LPVOID, W.LPVOID, W.BOOL, W.DWORD, W.LPVOID,
                                          W.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]


def pasta_dados():
    p = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "CasaConectadaAcesso", "sistema")
    os.makedirs(p, exist_ok=True)
    return p


def registrar(texto):
    try:
        arq = os.path.join(pasta_dados(), "servico.log")
        if os.path.exists(arq) and os.path.getsize(arq) > 512 * 1024:
            os.replace(arq, arq + ".1")
        with open(arq, "a", encoding="utf-8") as f:
            f.write(time.strftime("%d/%m %H:%M:%S ") + texto + "\n")
    except OSError:
        pass


def sessao_do_console():
    s = kernel32.WTSGetActiveConsoleSessionId()
    return None if s == 0xFFFFFFFF else int(s)


def abrir_como_sistema_na_sessao(sessao, linha, job):
    """Abre um processo como sistema, mas na sessão (e na área de trabalho) de quem está na frente do PC."""
    tok, dup = W.HANDLE(), W.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ALL_ACCESS, ctypes.byref(tok)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    try:
        if not advapi32.DuplicateTokenEx(tok, MAXIMUM_ALLOWED, None, SecurityImpersonation, TokenPrimary, ctypes.byref(dup)):
            raise OSError(ctypes.get_last_error(), "DuplicateTokenEx")
        sid = W.DWORD(sessao)
        if not advapi32.SetTokenInformation(dup, TokenSessionId, ctypes.byref(sid), ctypes.sizeof(sid)):
            raise OSError(ctypes.get_last_error(), "SetTokenInformation")
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PROCESS_INFORMATION()
        buf = ctypes.create_unicode_buffer(linha)
        if not advapi32.CreateProcessAsUserW(dup, None, buf, None, None, False,
                                             CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED | CREATE_BREAKAWAY_FROM_JOB,
                                             None, os.path.dirname(sys.executable), ctypes.byref(si), ctypes.byref(pi)):
            raise OSError(ctypes.get_last_error(), "CreateProcessAsUserW")
        kernel32.AssignProcessToJobObject(job, pi.hProcess)  # se o serviço parar, fecha junto (pai e filho do .exe)
        kernel32.ResumeThread(pi.hThread)
        kernel32.CloseHandle(pi.hThread)
        return pi.hProcess, pi.dwProcessId
    finally:
        kernel32.CloseHandle(tok)
        if dup:
            kernel32.CloseHandle(dup)


def novo_job():
    job = kernel32.CreateJobObjectW(None, None)
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
    kernel32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
    return job


def evento_sas():
    """Evento que o programa (como sistema) liga pra pedir Ctrl+Alt+Del. Só sistema e administradores mexem nele."""
    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", W.DWORD), ("lpSecurityDescriptor", W.LPVOID), ("bInheritHandle", W.BOOL)]
    sd = W.LPVOID()
    # D: acesso total só pra SYSTEM (SY) e administradores (BA)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:P(A;;GA;;;SY)(A;;GA;;;BA)", 1, ctypes.byref(sd), None)
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False)
    return kernel32.CreateEventW(ctypes.byref(sa), False, False, EVENTO_SAS)


def pedir_ctrl_alt_del():
    """Chamado pelo programa (--sistema): pede pro serviço apertar Ctrl+Alt+Del. Devolve True se o serviço ouviu."""
    h = kernel32.OpenEventW(0x0002, False, EVENTO_SAS)  # EVENT_MODIFY_STATE
    if not h:
        return False
    try:
        return bool(kernel32.SetEvent(h))
    finally:
        kernel32.CloseHandle(h)


class Servico:
    def __init__(self):
        self.parar = kernel32.CreateEventW(None, True, False, None)
        self.mudou = threading.Event()
        self.status = SERVICE_STATUS(SERVICE_WIN32_OWN_PROCESS, SERVICE_START_PENDING, 0, 0, 0, 0, 5000)
        self.alca = None
        self._handler = HANDLER_EX(self.controle)  # (guardado pra não ser recolhido)

    def informar(self, estado):
        self.status.dwCurrentState = estado
        self.status.dwControlsAccepted = (SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN | SERVICE_ACCEPT_SESSIONCHANGE) if estado == SERVICE_RUNNING else 0
        if self.alca:
            advapi32.SetServiceStatus(self.alca, ctypes.byref(self.status))

    def controle(self, codigo, tipo_evento, dados, contexto):
        if codigo in (SERVICE_CONTROL_STOP, SERVICE_CONTROL_SHUTDOWN):
            self.informar(SERVICE_STOP_PENDING)
            kernel32.SetEvent(self.parar)
        elif codigo == SERVICE_CONTROL_SESSIONCHANGE:
            self.mudou.set()
        elif codigo == SERVICE_CONTROL_INTERROGATE:
            self.informar(self.status.dwCurrentState)
        return 0

    def principal(self, argc, argv):
        self.alca = advapi32.RegisterServiceCtrlHandlerExW(NOME_SERVICO, self._handler, None)
        self.informar(SERVICE_RUNNING)
        registrar("Serviço ligado.")
        try:
            self.vigiar()
        except Exception as e:
            registrar(f"Erro no serviço: {e!r}")
        self.informar(SERVICE_STOPPED)

    def vigiar(self):
        job = novo_job()
        sas = evento_sas()
        proc, sessao_proc, tentativas, ultimo = None, None, 0, 0.0
        linha = f'"{sys.executable}" --sistema'
        alcas = (W.HANDLE * 2)(self.parar, sas)
        while True:
            r = kernel32.WaitForMultipleObjects(2, alcas, False, 2000)
            if r == WAIT_OBJECT_0:
                break
            if r == WAIT_OBJECT_0 + 1:
                try:
                    ctypes.WinDLL("sas").SendSAS(False)
                    registrar("Ctrl+Alt+Del pedido pelo acesso remoto.")
                except Exception as e:
                    registrar(f"Não deu pra mandar Ctrl+Alt+Del: {e!r}")
                continue
            sessao = sessao_do_console()
            vivo = proc is not None and kernel32.WaitForSingleObject(proc, 0) == WAIT_TIMEOUT
            if vivo and sessao != sessao_proc:
                registrar(f"Trocou de sessão ({sessao_proc} -> {sessao}): reabrindo o programa.")
                kernel32.TerminateJobObject(job, 0)
                kernel32.CloseHandle(job)
                job = novo_job()
                vivo = False
            self.mudou.clear()
            if vivo or sessao is None:
                continue
            agora = time.time()
            if proc is not None:
                codigo = W.DWORD()
                kernel32.GetExitCodeProcess(proc, ctypes.byref(codigo))
                kernel32.CloseHandle(proc)
                proc = None
                registrar(f"O programa fechou (código {codigo.value}).")
                if agora - ultimo > 120:  # tinha ficado aberto um bom tempo: não é problema de abrir
                    tentativas = 0
            if tentativas and agora - ultimo < min(60, 2 ** tentativas):
                continue  # abrindo e fechando: espera um pouco mais a cada vez
            try:
                ultimo = agora
                tentativas += 1
                proc, pid = abrir_como_sistema_na_sessao(sessao, linha, job)
                sessao_proc = sessao
                registrar(f"Programa aberto na sessão {sessao} (processo {pid}).")
            except OSError as e:
                registrar(f"Não deu pra abrir o programa na sessão {sessao}: {e!r}")
        kernel32.TerminateJobObject(job, 0)
        registrar("Serviço desligado.")


def rodar_servico():
    """Ponto de entrada quando o Windows liga o serviço (CasaConectadaAcesso.exe --servico)."""
    s = Servico()
    principal = SERVICE_MAIN(s.principal)
    tabela = (SERVICE_TABLE_ENTRYW * 2)(SERVICE_TABLE_ENTRYW(NOME_SERVICO, principal), SERVICE_TABLE_ENTRYW(None, SERVICE_MAIN()))
    if not advapi32.StartServiceCtrlDispatcherW(tabela):
        registrar(f"StartServiceCtrlDispatcher falhou: {ctypes.get_last_error()} (foi aberto fora do gerenciador de serviços?)")
        return 1
    return 0


# ---------------------------------------------------------------- coisas que o programa (como sistema) usa ----------
class WTS_SESSION_INFO(ctypes.Structure):
    _fields_ = [("SessionId", W.DWORD), ("pWinStationName", W.LPWSTR), ("State", ctypes.c_int)]


def token_do_usuario():
    """Token de quem está logado na frente do computador (None na tela de entrar). Precisa ser sistema."""
    sessao = sessao_do_console()
    if sessao is None:
        return None
    t = W.HANDLE()
    if not wtsapi32.WTSQueryUserToken(W.ULONG(sessao), ctypes.byref(t)):
        return None
    return t


def pasta_do_usuario(guid_txt, token):
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", ctypes.c_ubyte * 8)]
    u = uuid.UUID(guid_txt)
    g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    p = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, token, ctypes.byref(p)) != 0:
        return ""
    v = p.value
    ctypes.windll.ole32.CoTaskMemFree(p)
    return v


def downloads_do_usuario():
    t = token_do_usuario()
    if not t:
        return ""
    try:
        return pasta_do_usuario("374DE290-123F-4565-9164-39C4925E467B", t)
    finally:
        kernel32.CloseHandle(t)


def appdata_do_usuario():
    t = token_do_usuario()
    if not t:
        return ""
    try:
        return pasta_do_usuario("3EB685DB-65F9-4CF6-A03A-E3EF65729F3D", t)
    finally:
        kernel32.CloseHandle(t)


def abrir_como_usuario(linha):
    """Abre um programa como a pessoa logada (nunca como sistema), ex.: a janela do Edge."""
    t = token_do_usuario()
    if not t:
        return False
    env = W.LPVOID()
    try:
        userenv.CreateEnvironmentBlock(ctypes.byref(env), t, False)
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PROCESS_INFORMATION()
        ok = advapi32.CreateProcessAsUserW(t, None, ctypes.create_unicode_buffer(linha), None, None, False,
                                           CREATE_UNICODE_ENVIRONMENT | CREATE_BREAKAWAY_FROM_JOB, env, None,
                                           ctypes.byref(si), ctypes.byref(pi))
        if ok:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
        return bool(ok)
    finally:
        if env:
            userenv.DestroyEnvironmentBlock(env)
        kernel32.CloseHandle(t)


# ---------------------------------------------------------------- ligar e desligar o modo serviço ----------
SCRIPT_LIGAR = r"""
$ErrorActionPreference = 'Stop'
$r = @{}
try {
  $pf = Join-Path $env:ProgramFiles 'CasaConectadaAcesso'
  New-Item -ItemType Directory -Force -Path $pf | Out-Null
  $exe = Join-Path $pf 'CasaConectadaAcesso.exe'
  if (Get-Service -Name 'CasaConectadaAcesso' -ErrorAction SilentlyContinue) {
    Stop-Service -Name 'CasaConectadaAcesso' -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2
    sc.exe delete CasaConectadaAcesso | Out-Null; Start-Sleep -Seconds 2
  }
  Copy-Item -Force -Path $env:CC_EXE -Destination $exe
  $dados = Join-Path $env:ProgramData 'CasaConectadaAcesso\sistema'
  New-Item -ItemType Directory -Force -Path $dados | Out-Null
  icacls (Split-Path $dados) /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
  icacls $pf /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
  foreach ($n in @('config.json', 'historico.json')) {
    $de = Join-Path $env:CC_CONFIG $n
    if ((Test-Path $de) -and -not (Test-Path (Join-Path $dados $n))) { Copy-Item -Force $de (Join-Path $dados $n) }
  }
  # deixa o serviço mandar Ctrl+Alt+Del (SoftwareSASGeneration = 1: serviços)
  New-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' -Name SoftwareSASGeneration -Value 1 -PropertyType DWord -Force | Out-Null
  # New-Service passa o caminho com aspas certinho (o sc.exe pelo PowerShell 5 perde as aspas)
  New-Service -Name 'CasaConectadaAcesso' -BinaryPathName ('"' + $exe + '" --servico') -DisplayName 'Casa Conectada Acesso' `
    -StartupType Automatic -Description 'Acesso remoto da Casa Conectada: deixa ver a tela de bloqueio e as janelas de administrador (só com a senha ou o aceite do dono).' | Out-Null
  sc.exe failure CasaConectadaAcesso reset= 86400 actions= restart/5000/restart/10000/restart/30000 | Out-Null
  Start-Service -Name 'CasaConectadaAcesso'
  $r.ok = $true
} catch { $r.ok = $false; $r.erro = "$_" }
$r | ConvertTo-Json -Compress | Set-Content -Path $env:CC_RESULTADO -Encoding UTF8
"""

SCRIPT_DESLIGAR = r"""
$r = @{}
try {
  $dados = Join-Path $env:ProgramData 'CasaConectadaAcesso\sistema'
  if ($env:CC_CONFIG) {
    New-Item -ItemType Directory -Force -Path $env:CC_CONFIG | Out-Null
    foreach ($n in @('config.json', 'historico.json')) {
      $de = Join-Path $dados $n
      if (Test-Path $de) { Copy-Item -Force $de (Join-Path $env:CC_CONFIG $n) }
    }
  }
  Stop-Service -Name 'CasaConectadaAcesso' -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  sc.exe delete CasaConectadaAcesso | Out-Null
  $r.ok = $true
} catch { $r.ok = $false; $r.erro = "$_" }
$r | ConvertTo-Json -Compress | Set-Content -Path $env:CC_RESULTADO -Encoding UTF8
"""


def servico_instalado():
    if sys.platform != "win32":
        return False
    sc = advapi32.OpenSCManagerW(None, None, 0x0001)
    if not sc:
        return False
    try:
        h = advapi32.OpenServiceW(W.HANDLE(sc), NOME_SERVICO, 0x0004)  # SERVICE_QUERY_STATUS
        if not h:
            return False
        advapi32.CloseServiceHandle(W.HANDLE(h))
        return True
    finally:
        advapi32.CloseServiceHandle(W.HANDLE(sc))


advapi32.OpenSCManagerW.restype = W.HANDLE
advapi32.OpenServiceW.restype = W.HANDLE
advapi32.OpenServiceW.argtypes = [W.HANDLE, W.LPCWSTR, W.DWORD]
