<p align="center"><img src="docs/img/icone.png" width="96" alt="Ícone do Casa Conectada"></p>

<h1 align="center">🏠 Casa Conectada</h1>

<p align="center">Um site que roda no computador de casa e controla as TVs e aparelhos pela rede, de qualquer celular ou notebook do Wi-Fi.</p>

<p align="center"><a href="https://joaovitor6002.github.io/casa-conectada/">🌐 Página do projeto</a></p>

---

<p align="center"><a href="docs/img/apresentacao.mp4"><img src="docs/img/video-capa.png" width="640" alt="Vídeo de apresentação do Casa Conectada (40 segundos)"></a><br><sub>▶ Vídeo de 40 segundos mostrando o projeto, com música própria (clique pra assistir)</sub></p>

![Tela inicial do Casa Conectada no PC](docs/img/inicio-pc.png)

No topo fica a casa: cada janela é um aparelho e acende quando ele está ligado. O céu acompanha a hora do dia.

![Painel da casa em tela cheia, com relógio e a casa](docs/img/painel.png)

## Por dentro, em resumo

| Parte | O que é | Feito com |
|---|---|---|
| **Site + servidor** | Controla TVs, celulares e computadores da casa, com IA, bot do Telegram, cenas e horários | Python (Flask), HTML/CSS/JS puros, ADB |
| **Casa Conectada Acesso** | Acesso remoto próprio (tipo AnyDesk), de qualquer lugar, ponta a ponta | WebRTC (aiortc), H.264 pela placa de vídeo, PeerJS, PWA |
| **App Android** | Deixa o celular ou a TV ser acessado pelo ID | Java + WebRTC nativo, montado sem Android Studio |
| **Acordador ESP32** | Plaquinha de R$ 30 que liga os PCs pela rede, instalada pelo navegador | C++ (Arduino), Wake-on-LAN, Improv Wi-Fi |
| **CI** | Cada mudança gera o `.exe`, testa num Windows de verdade (modo serviço, tela de bloqueio, controle virtual) e publica | GitHub Actions, PyInstaller |

## O que ele faz

- **Painel da casa:** relógio, tempo e a casa em tela cheia, pra deixar num tablet na parede.
- **Lembretes:** provas, contas e remédio, com repetição e aviso adiantado, no celular, na TV ou na tela dos computadores.
- **Conta de luz:** estimativa de quanto cada aparelho gasta, pelo tempo ligado.
- **Visitas:** link com QR Code que empresta só o controle da TV e para de funcionar sozinho; QR Code do Wi-Fi.
- **Modo jogo:** abre a Steam, segura os avisos e troca a entrada da TV.
- **Descanso de tela:** computador parado vira um painel com a casa, o relógio e o tempo (do Windows 7 ao 11).
- **Código de 6 dígitos no login:** com aplicativo autenticador e códigos de reserva.
- **Lista de compras:** a mesma pra casa toda, e o assistente também põe itens nela.
**Controle dos aparelhos**
- Controle remoto completo das TVs Android pela rede (ADB, porta 5555): setas, volume, mídia, canais, teclado numérico, abrir apps, digitar e mostrar mensagens na tela.
- Volume, mudo e desligar direto no card de cada aparelho, na tela inicial.
- Ligar a TV desligada pela rede (Wake-on-LAN + comando de acordar).
- **Celular Android** (ADB pela rede): bateria, modelo, bloquear/acordar a tela, ver a tela, abrir e fechar apps e bloquear apps instalados (controle dos pais).
- **Notebooks e servidores** com o Casa Conectada instalado: ligar pela rede, bloquear a tela, suspender, reiniciar e desligar (com 1 minuto de aviso), mensagem na tela, bateria, disco livre e há quanto tempo está ligado. Os pedidos vão cifrados com a chave da casa.
- **Procurar TVs na rede**: acha as TVs, diz qual é qual pelo número de série, corrige sozinho o IP de quem mudou e tem o botão "👀 Qual é?", que faz a TV se mostrar.

**Automação**
- **Cenas**: vários passos num clique ("Boa noite", "Modo cinema").
- **Horários**: cenas que rodam sozinhas em dias e horas marcados.
- **Rotinas por presença**: quando alguém chega ou sai de casa (pelo celular no Wi-Fi), quando o primeiro chega ou o último sai, roda uma cena e/ou avisa.
- **Comandos de voz e texto sem IA**: "desliga a TV da sala", "abre a Netflix no quarto", "volume 10".
- **Histórico** de tudo o que foi feito, por quem, com busca, filtros e gráfico do que mais acontece.

**Contas**
- Administrador e usuário comum.
- Foto de perfil, nome de exibição e usuário de login separados.
- "Criar conta" na tela de login, que fica esperando o administrador aprovar.
- "Esqueci minha senha" com código de 6 números enviado por e-mail (Gmail com senha de app).

**Vários servidores, uma casa só**
- O mesmo site roda em mais de um computador (ex.: um notebook novo e um antigo com Windows 7).
- **Atualização automática**: o PC principal publica versões novas e os outros baixam, conferem a assinatura e se atualizam sozinhos.
- **Aba Servidores**: cada computador da casa com o Casa Conectada, se está ligado, se é o principal ou recebe, versão, última sincronização, disco, bateria e há quanto tempo está ligado.
- **Sincronização** de usuários, aparelhos, cenas, horários e notificações entre os servidores, cifrada com uma chave que só os servidores da casa têm. Se o principal cair, o outro assume os horários.

**Rede de casa**
- 📶 Quem está conectado no Wi-Fi: fabricante (lista oficial com mais de 40 mil prefixos de MAC), nome que você escolhe e histórico de quando cada aparelho esteve conectado.
- Aviso quando um aparelho **nunca visto** entra no Wi-Fi.
- "Em casa" no Início, marcando de quem é cada celular.
- Aparelho que muda de IP é achado de novo pelo MAC e corrigido sozinho.
- 🌐 Velocidade da internet medida a cada 6 horas, com gráfico.
- 🛡️ **Bloqueador de anúncios** para a casa toda: o servidor vira o DNS da rede (escrito em Python, UDP e TCP).

**Cuidando dos servidores**
- 💾 Backup diário dos dados (14 dias), para baixar ou restaurar com um clique.
- Alertas: temperatura alta, disco cheio, notebook na bateria (falta de energia) e servidor principal fora do ar.
- Status de cada servidor: CPU, memória e temperaturas.
- Adicionar um computador novo à casa com um **código de 6 números**.

**No dia a dia**
- 📝 **Mural da casa**: recados da família no Início, com fixar e "mostrar na TV".
- 🌤️ Clima da cidade e um resumo da casa (internet, quedas, quem está em casa, anúncios bloqueados) logo no Início.
- ⏲️ **Timer**: "desliga a TV em 30 minutos".
- 🌐 Registro das **quedas da internet** (bom pra reclamar com o provedor) e aviso de internet lenta.
- 🔎 Busca rápida com **Ctrl+K** (ou `/`): aparelhos, cenas e telas.
- 🌙 Não perturbe nos avisos do celular (alertas importantes continuam chegando).

**Outros**
- 🔔 Notificações no site e **no celular com o site fechado** (pelo app ntfy).
- 📱 Instala como app e funciona **fora de casa** por um túnel seguro do Cloudflare (opcional).
- 📤 **Enviar arquivos** do celular pra alguém da casa (tipo LocalSend): escolhe a pessoa, manda várias fotos e vídeos com barra de progresso, e ela recebe um aviso no 🔔.
- 📁 Arquivos compartilhados da casa, com **galeria** de fotos, vídeos e músicas, e backup das fotos do celular sem repetir.
- 🎬 Atalho para o Jellyfin (filmes e séries da casa), achado sozinho na rede.
- Modo claro, cor de destaque, botão voltar (também o do celular), controle da TV pelo teclado e tour de boas-vindas.
- 🤖 Assistente de IA (Gemini, do Google, ou Claude, da Anthropic) que controla os aparelhos por conversa e voz. Só precisa de uma chave da API (veja o passo a passo da chave do Gemini abaixo).

**Casa Conectada Acesso (o nosso "AnyDesk")**
- Ver e controlar o computador ou o celular de **qualquer lugar**, só com o ID de 9 números. A imagem vai direto entre os aparelhos (WebRTC), criptografada.
- No PC: imagem comprimida pela **placa de vídeo** (NVIDIA, Intel ou AMD), som, área de transferência, mandar e pegar arquivos, chat, várias telas (ou todas juntas), suspender/reiniciar/desligar.
- **Segurança:** o dono sempre aceita na tela ou define uma senha; **código de 6 dígitos** (app autenticador) opcional; aviso no **Telegram** quando alguém entra, com botão pra encerrar na hora; aviso sempre visível com "Encerrar".
- **Janela própria:** o programa abre numa janela dele, com o ícone da casa, no Windows 7, 8, 10 e 11 (sem abrir o navegador).
- **Modo serviço:** funciona na tela de bloqueio, no Ctrl+Alt+Del e nas janelas de administrador.
- **Controle de videogame:** o controle ligado no celular/iPhone vira um controle de Xbox no computador.
- Ligar o computador desligado de longe (Wake-on-LAN) com um "acordador" em casa: outro PC, uma Orange Pi ou um **ESP32** ([página de instalação](https://joaovitor6002.github.io/casa-conectada/acordador/)).
- Programa do Windows que se instala e **se atualiza sozinho**; visualizador que funciona como app no iPhone, Android e PC ([abrir](https://joaovitor6002.github.io/casa-conectada/acesso/)).

| Celular | Notificações |
|---|---|
| <img src="docs/img/inicio-celular.png" width="300" alt="Tela inicial no celular"> | <img src="docs/img/notificacoes.png" width="480" alt="Sininho de notificações aberto"> |

| Rede de casa | Internet |
|---|---|
| ![Aparelhos conectados no Wi-Fi](docs/img/rede.png) | ![Gráfico da velocidade da internet](docs/img/internet.png) |

## Antes e depois

O projeto começou em **14/11/2026** como uma página simples com a lista de aparelhos, guardada no próprio navegador:

| | 14/11/2026 | 26/11/2026 | 01/12/2026 |
|---|---|---|---|
| Servidor (`servidor.py`) | 3,4 KB | 125 KB · 3.203 linhas | 226 KB · 5.382 linhas |
| Site (`index.html`) | 14,5 KB | 109 KB · 2.276 linhas | 217 KB · 4.020 linhas |
| Endereços da API | 2 | 65 | 108 |

| Antes | Depois |
|---|---|
| ![Primeira versão](docs/img/antes.png) | ![Versão atual](docs/img/inicio-pc.png) |

A primeira versão está guardada na pasta [`historia/`](historia/).

## Testado de verdade

Cada mudança passa sozinha por computadores na nuvem (GitHub Actions) antes de valer:

- **Site:** Chrome, Edge, Firefox e Safari (WebKit), em Windows Server 2022 e 2025, Ubuntu 22.04 e 24.04 e macOS, com telas de computador, tablet, iPhone e Android.
- **Programa do Windows:** abre a janela, manda imagem em H.264 e VP8 até o outro lado e confere o atalho.
- **Pacote do Windows 7:** roda com o mesmo Python portátil dele. O GitHub não tem um Windows 7, então o teste final é no aparelho.
- **App Android:** instala e abre em Android simulado.

## Como funciona

```
Celulares e notebooks (navegador)
          │  Wi-Fi de casa
          ▼
PC principal ── servidor.py (Flask) ──► TVs Android (ADB pela rede, porta 5555)
          ▲  sincronização cifrada + atualizações assinadas
          ▼
Notebook antigo (Windows 7) ── mesmo servidor, recebe as versões novas sozinho
```

- **Servidor:** Python + Flask, num arquivo só (`servidor/servidor.py`).
- **Site:** HTML, CSS e JavaScript puros, sem framework (`site-online/index.html`).
- **Dados:** arquivos JSON numa pasta fora do projeto (`C:\Users\<você>\CasaConectada`), então senhas e chaves nunca entram no Git.
- **Segurança:** o servidor só aceita a rede de casa (ou o túnel do Cloudflare, quando ligado, sem sincronização nem cadastro por ele); senhas guardadas com hash; login por token assinado; bloqueio depois de 5 tentativas erradas; pacotes de atualização e sincronização assinados (HMAC-SHA256) com a chave de cada casa.

## Como rodar

1. Instale o [Python 3](https://www.python.org/) e o Flask: `pip install -r requirements.txt`
2. Baixe o [ADB (platform-tools)](https://developer.android.com/tools/releases/platform-tools) e diga onde ele está:
   `set ADB_PATH=C:\caminho\platform-tools\adb.exe`
3. Ligue o servidor: `python servidor/servidor.py`. Na primeira vez, ele pede para criar o login de administrador.
4. Abra `http://localhost:5000` no PC, ou o endereço que aparece no terminal nos celulares do mesmo Wi-Fi.
5. Na TV: ative as Opções do desenvolvedor, ligue a **depuração (ADB)** e aceite a permissão na primeira conexão.

**Placa Linux (Orange Pi, Raspberry Pi) ou mini PC com Debian/Ubuntu:** `git clone` este repositório e rode `sudo bash casa-conectada/linux/instalar.sh`. Ele instala tudo, cria o login e deixa o servidor ligando sozinho com a placa (systemd).

**Windows 7:** `python win7/montar_pacote.py` gera um `.zip` com Python 3.8 portátil, Flask e ADB. No notebook, é só extrair e rodar o `INSTALAR.bat`.

**Acesso de fora (opcional):** coloque o `cloudflared.exe` (do [GitHub do Cloudflare](https://github.com/cloudflare/cloudflared/releases)) na pasta de dados e ligue em *Mais → App e acesso de fora*.

**Adicionar outro servidor à casa:** no servidor que já existe, vá em *Mais → Servidores → + Adicionar servidor* e anote o código de 6 números. No computador novo, abra o site dele em *Mais → Atualizações → Entrar numa casa* e digite o código. Ele recebe a chave da casa (cifrada com o próprio código), religa e começa a sincronizar.

**IA (assistente e bot do Telegram):** a IA usada é o **Gemini, do Google**, que tem uso gratuito com limite (veja os limites em [ai.google.dev/pricing](https://ai.google.dev/pricing)). Passo a passo pra pegar a chave:

1. Entre em [aistudio.google.com/apikey](https://aistudio.google.com/apikey) com a sua conta Google e aceite os termos.
2. Clique em **Create API key** (Criar chave de API). Na primeira vez, o próprio AI Studio já cria um projeto e uma chave pra você.
3. Copie a chave (um texto comprido que começa com `AIza`).
4. No computador do servidor, abra a pasta de dados `C:\Users\<você>\CasaConectada`, crie um arquivo chamado **`chave_gemini.txt`** e cole a chave sozinha nele, numa linha só. Salve.
5. Pronto: o site já usa a chave na próxima conversa. Se aparecer "A chave do Gemini foi recusada", confira se colou inteira, sem espaços.

A chave é **secreta**: não mande pra ninguém. Ela fica só nessa pasta, fora do projeto, então nunca vai pro GitHub e também fica fora dos backups. (Se um dia quiser usar o Claude, da Anthropic, no lugar, a chave vai no `chave_anthropic.txt`, mas essa é paga à parte.)

## Próximos passos

- [x] Ícone próprio do Casa Conectada
- [x] "Esqueci a senha" aceitando usuário ou e-mail
- [x] Enviar arquivos do celular para os notebooks pelo site (tipo LocalSend)
- [x] Controles próprios para cada tipo de aparelho: TV, celular, notebook e servidor
- [x] Aba "Servidores" com o estado de cada computador da casa
- [x] Nuvem da casa: backup de fotos, Jellyfin e bloqueador de anúncios
- [x] Rotinas por presença, backup, alertas e gráfico da internet
- [x] Avisos no celular e acesso de fora de casa
- [x] Acesso remoto próprio (Casa Conectada Acesso) no Windows e no Android
- [x] Acordador ESP32 instalado pelo navegador
- [ ] Testar o acordador ESP32 numa placa de verdade
- [ ] Servidor 24h numa Orange Pi

---

Feito por **João Vitor** ([@joaovitor6002](https://github.com/joaovitor6002)), com a ajuda do Claude (Anthropic) na programação.
