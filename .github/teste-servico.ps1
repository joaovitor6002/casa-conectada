# Testa o modo serviço num Windows de verdade (o do GitHub): instala, espera o programa abrir como sistema,
# confere que ele ligou no ponto de encontro e responde, e desinstala. Escreve tudo em dist\teste-servico.txt.
$ErrorActionPreference = 'Continue'
$log = Join-Path (Resolve-Path dist) 'teste-servico.txt'
function L($t) { $t | Out-File -Append -Encoding utf8 $log }
"Teste do modo serviço - $(Get-Date -Format s)" | Out-File -Encoding utf8 $log
L "Sessão deste passo: $((Get-Process -Id $PID).SessionId)"
L ((query user 2>&1) | Out-String)

$tmp = Join-Path $env:TEMP 'ccteste'
New-Item -ItemType Directory -Force $tmp | Out-Null
python -c "import sys; sys.path[:0]=['acesso-pc','servidor']; import servico; open(sys.argv[1],'w',encoding='utf-8-sig').write(servico.SCRIPT_LIGAR); open(sys.argv[2],'w',encoding='utf-8-sig').write(servico.SCRIPT_DESLIGAR)" "$tmp\ligar.ps1" "$tmp\desligar.ps1"

# configuração de teste com ID e senha conhecidos (pra conectar como quem acessa de verdade)
$idTeste = python -c "import secrets; print(100000000 + secrets.randbelow(900000000))"
$senhaTeste = 'teste-' + [guid]::NewGuid().ToString('N').Substring(0, 10)
python -c "import hashlib, json, sys; i, s, p = sys.argv[1:4]; json.dump({'id': i, 'nome': 'Windows do GitHub', 'chave': hashlib.pbkdf2_hmac('sha256', s.encode(), ('casaconectada:' + i).encode(), 100000).hex()}, open(p, 'w'))" $idTeste $senhaTeste "$tmp\config.json"
$env:CC_EXE = (Resolve-Path dist\CasaConectadaAcesso.exe).Path
$env:CC_CONFIG = $tmp
$env:CC_RESULTADO = "$tmp\ligar.json"
powershell -NoProfile -ExecutionPolicy Bypass -File "$tmp\ligar.ps1"
L "Ligar: $(Get-Content $env:CC_RESULTADO -Raw)"

$ok = $false
for ($i = 0; $i -lt 24; $i++) {
  Start-Sleep -Seconds 5
  try {
    $v = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://127.0.0.1:47821/versao).Content
    if ($v -match '"sistema": true') {
      $acesso = Get-Content "$env:ProgramData\CasaConectadaAcesso\sistema\acesso.log" -Raw -ErrorAction SilentlyContinue
      if ($acesso -match 'Pronto no ponto de encontro') { $ok = $true; break }
    }
  } catch { }
}
L "Versão respondida: $v"
if ($ok) {
  pip install --quiet playwright 2>&1 | Out-Null
  python -m playwright install chromium 2>&1 | Out-Null
  $con = python .github\teste-servico-conexao.py $idTeste $senhaTeste (Resolve-Path dist).Path 2>$null | Out-String
  L "---- conexão de verdade (como quem acessa): $con"
  L ((Get-ChildItem dist | Select-Object Name, Length | Out-String))
}
L ((Get-Service CasaConectadaAcesso | Format-List Name, Status, StartType | Out-String))
L ((Get-CimInstance Win32_Process -Filter "Name='CasaConectadaAcesso.exe'" | Select-Object ProcessId, SessionId, CommandLine | Format-Table -AutoSize | Out-String -Width 300))
L ((sc.exe qc CasaConectadaAcesso) | Out-String)
L ((sc.exe query CasaConectadaAcesso) | Out-String)
L "---- eventos do gerenciador de serviços"
L ((Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Service Control Manager'; StartTime=(Get-Date).AddMinutes(-5)} -ErrorAction SilentlyContinue |
    Select-Object -First 15 TimeCreated, Id, Message | Format-List | Out-String -Width 300))
L ((Get-WinEvent -FilterHashtable @{LogName='Application'; StartTime=(Get-Date).AddMinutes(-5)} -ErrorAction SilentlyContinue |
    Where-Object { $_.Message -match 'CasaConectada|python|Pyinstaller' } | Select-Object -First 10 TimeCreated, Id, ProviderName, Message | Format-List | Out-String -Width 300))
L "---- servico.log"
L (Get-Content "$env:ProgramData\CasaConectadaAcesso\sistema\servico.log" -Raw -ErrorAction SilentlyContinue)
L "---- acesso.log"
L (Get-Content "$env:ProgramData\CasaConectadaAcesso\sistema\acesso.log" -Raw -ErrorAction SilentlyContinue)

$env:CC_RESULTADO = "$tmp\desligar.json"
$env:CC_CONFIG = ''
powershell -NoProfile -ExecutionPolicy Bypass -File "$tmp\desligar.ps1"
L "Desligar: $(Get-Content $env:CC_RESULTADO -Raw)"
Start-Sleep -Seconds 3
L "Serviço depois de desligar: $((Get-Service CasaConectadaAcesso -ErrorAction SilentlyContinue | Out-String))"
L "RESULTADO: $(if ($ok) { 'PASSOU' } else { 'FALHOU' })"
Get-Content $log
if (-not $ok) { exit 1 }
