#!/bin/sh
# ssh-lan / device.sh — SSH moderno (dropbear 2026.95 estatico) por LAN. TODO en RAM.
# VALIDADO 2026-12-22. Se ejecuta EN EL ROUTER. Requiere os-base (eth0 con IP + /dev/pts).
#
# OJO: el shell del router FILTRA comandos largos -> este script se EMPUJA por heredoc
# (push_and_run_script) y la clave + el binario se bajan por HTTP del PC (nunca por 'echo').
#
# Variables inyectadas por el host (router.py/host.sh): HOST_IP (PC), HTTP_PORT, SSH_PORT.
HOST_IP=${HOST_IP:-192.168.1.69}
HTTP_PORT=${HTTP_PORT:-8080}
SSH_PORT=${SSH_PORT:-2222}
RB=/tmp/dropbearmulti

echo "SSHLAN_START"
# binario estatico (no depende de la uClibc vieja ni toca OpenSSL 0.9.7)
[ -s $RB ] || wget -q -O $RB http://$HOST_IP:$HTTP_PORT/dropbearmulti
chmod +x $RB

# clave publica de luis (via wget: el 'echo <clave>' lo tumba el filtro de comandos largos)
mkdir -p /tmp/root/.ssh
chmod 700 /tmp/root /tmp/root/.ssh
wget -q -O /tmp/root/.ssh/authorized_keys http://$HOST_IP:$HTTP_PORT/authorized_keys.pub
chmod 600 /tmp/root/.ssh/authorized_keys

# host key ed25519 en RAM + arranque
[ -s /tmp/db_ed25519 ] || $RB dropbearkey -t ed25519 -f /tmp/db_ed25519 >/dev/null 2>&1
killall dropbearmulti 2>/dev/null; sleep 1
$RB dropbear -p $SSH_PORT -r /tmp/db_ed25519 -E -P /tmp/dropbear.pid 2>/tmp/dropbear.log &
sleep 2
echo "LISTEN:"; netstat -lnt 2>/dev/null | grep :$SSH_PORT
echo "SSHLAN_DONE  ->  ssh -i config/ssh/id_router -p $SSH_PORT root@<IP_DEL_ROUTER>"
