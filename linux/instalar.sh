#!/usr/bin/env bash
# Casa Conectada — instalador para placas Linux (Orange Pi, Raspberry Pi) e mini PCs
# com Debian, Ubuntu ou Armbian.
#
# Uso (na placa, com internet):
#   git clone https://github.com/joaovitor6002/casa-conectada
#   sudo bash casa-conectada/linux/instalar.sh
set -e

if [ "$(id -u)" != "0" ]; then
  echo "Rode com sudo:  sudo bash $0"
  exit 1
fi

ORIGEM="$(cd "$(dirname "$0")/.." && pwd)"
PASTA=/opt/casa-conectada
DADOS=/var/lib/casa-conectada/CasaConectada

echo "==> Instalando o que precisa (Python, ADB)..."
apt-get update -qq
apt-get install -y -qq python3 python3-venv adb iproute2 >/dev/null

echo "==> Criando o usuário 'casa' (o servidor não roda como administrador)..."
id casa >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/casa-conectada --shell /usr/sbin/nologin casa

echo "==> Copiando o Casa Conectada para $PASTA..."
mkdir -p "$PASTA" "$DADOS"
cp -r "$ORIGEM/servidor" "$ORIGEM/site-online" "$ORIGEM/requirements.txt" "$PASTA/"
python3 -m venv "$PASTA/venv"
"$PASTA/venv/bin/pip" install -q -r "$PASTA/requirements.txt"
chown -R casa:casa "$PASTA" /var/lib/casa-conectada

# Só deixa o servidor desligar/reiniciar a placa pelo site (nada além disso)
echo "casa ALL=(root) NOPASSWD: /sbin/shutdown, /usr/sbin/shutdown" > /etc/sudoers.d/casa-conectada
chmod 440 /etc/sudoers.d/casa-conectada

if [ ! -f "$DADOS/usuarios.json" ]; then
  echo
  echo "==> Crie o login de administrador desta placa"
  echo "    (depois, no site, use Mais → Atualizações → Entrar numa casa com o código de 6 números)"
  sudo -u casa env CASA_DADOS="$DADOS" ADB_PATH=/usr/bin/adb "$PASTA/venv/bin/python" "$PASTA/servidor/servidor.py" --criar-login
fi

cat > /etc/systemd/system/casa-conectada.service <<UNIT
[Unit]
Description=Casa Conectada (servidor da casa)
After=network-online.target
Wants=network-online.target

[Service]
User=casa
WorkingDirectory=$PASTA/servidor
Environment=CASA_DADOS=$DADOS
Environment=ADB_PATH=/usr/bin/adb
Environment=PYTHONUNBUFFERED=1
ExecStart=$PASTA/venv/bin/python $PASTA/servidor/servidor.py
Restart=always
RestartSec=3
# deixa usar a porta 53 (bloqueador de anúncios) sem ser administrador
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now casa-conectada

IP=$(hostname -I | awk '{print $1}')
echo
echo "Pronto! O Casa Conectada liga sozinho junto com a placa."
echo "Abra no navegador:  http://$IP:5000"
echo "Ver o que ele está fazendo:  journalctl -u casa-conectada -f"
