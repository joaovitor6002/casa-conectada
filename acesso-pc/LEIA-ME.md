# Casa Conectada Acesso (o nosso AnyDesk)

- **Pra ser acessado (Windows):** baixe o `CasaConectadaAcesso.exe` em
  [Releases](https://github.com/joaovitor6002/casa-conectada/releases/latest) e abra. Ele mostra um ID de 9 números.
- **Pra acessar (iPhone, Android, Windows, Mac):** abra https://joaovitor6002.github.io/casa-conectada/acesso/,
  digite o ID e, se tiver, a senha. No celular dá pra instalar como app (Adicionar à Tela de Início).

Como funciona: os dois aparelhos se acham por um "ponto de encontro" gratuito (servidor PeerJS) e depois o vídeo
e os comandos vão **direto** de um pro outro (WebRTC, criptografado). Sem senha, o computador sempre pergunta
na tela antes de deixar entrar, e mostra uma barra com **Encerrar** enquanto alguém está acessando.
A senha nunca passa pela internet: os dois lados fazem a mesma conta (PBKDF2 + HMAC) com um número que muda a cada vez.

## O que tem

- **Programa do Windows:** abas Início (ID, acessar outro aparelho, quem está acessando agora), Catálogo de endereços,
  Histórico, Configurações (Geral, Segurança, Tela, Arquivos, Conexão) e Sobre. Fica perto do relógio do Windows
  quando a janela fecha. "Iniciar junto com o Windows" começa **desligado**.
- **Na hora de aceitar** dá pra escolher o que a pessoa pode fazer: controlar mouse e teclado, copiar e colar,
  mandar arquivos, bloquear o PC. Dá pra mudar durante o acesso também (e encerrar).
- **Chat** entre os dois lados.
- **App de acessar:** Início com recentes (com fotinha da tela), Favoritos, Ajustes; durante o acesso: Ações,
  Teclado, Exibição (qualidade, monitor), Copiar/colar, Arquivos, Chat, Foto, Gravar, Tela cheia, Encerrar.

Desde a 2.1:

- **Instala e atualiza sozinho:** na primeira vez, ele se copia pra pasta do programa (`%LOCALAPPDATA%\CasaConectadaAcesso`),
  cria o atalho na Área de Trabalho e no Menu Iniciar, e a cada 6 horas confere se saiu versão nova no GitHub
  (baixa, confere o SHA-256 publicado e troca, esperando ninguém estar acessando). Dá pra desligar em Configurações > Geral.
- **Som** do computador (o que estiver tocando) vai junto com a imagem.
- **Arquivos nos dois sentidos:** mandar pro PC e pegar do PC (navegando pelas pastas).
- **Energia:** suspender, reiniciar (reconecta sozinho quando volta) e desligar, se o dono liberar.
- **Reconexão automática:** se a internet piscar, volta sozinho em segundos, sem perguntar de novo.
- **Quem está ligado:** o app mostra Ligado/Desligado em cada aparelho.
- **Ligar pela rede (Wake-on-LAN):** em Configurações > Ligar de longe, o botão Preparar liga o "acordar pela rede" na placa
  de cabo e desliga a inicialização rápida (o Windows pede permissão de administrador). Pra ligar de longe, outro aparelho
  da mesma casa precisa estar ligado com o programa aberto, ou com o **acordador** (`acordador.py`, só Python, sem
  instalar nada: bom pra Orange Pi/Raspberry). Adicione o ID dele nos Favoritos do app.
- **Ponte (TURN) opcional:** pra redes que bloqueiam conexão direta (Configurações > Conexão, ou Ajustes no app).
- **Tela de bloqueio:** o app avisa quando o PC está na tela de bloqueio ou numa janela de administrador (o Windows não deixa
  um programa comum ver nem mexer nelas).

A janela do programa é uma página servida só no próprio computador (127.0.0.1), protegida por uma chave que muda
a cada vez que o programa abre.

Rodar pelo código: `pip install aiortc pystray pillow PyAudioWPatch` e `python acesso-pc/acesso.py`.
