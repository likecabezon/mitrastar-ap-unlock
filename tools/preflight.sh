#!/usr/bin/env bash
# preflight.sh — verifica (y opcionalmente arregla con sudo) los REQUISITOS DEL PC/HOST para
# usar tools/router.py con el router MitraStar. NO toca el router: solo el lado del PC.
#
# Uso:
#   tools/preflight.sh                 # solo verificar (no cambia nada)
#   tools/preflight.sh --fix           # verificar y ARREGLAR con sudo lo que falte
#   tools/preflight.sh --dev /dev/ttyUSB0 --http-port 8080 --host-ip 192.168.1.69 [--fix]
#
# Requisitos que comprueba (todos del HOST):
#   1) python3 + modulo pyserial
#   2) dispositivo serie existe y es escribible (grupo dialout o permisos)
#   3) firewall ufw: puerto http (8080) permitido si ufw esta activo
#   4) puerto http libre (ningun proceso viejo ocupandolo)
#   5) el PC tiene la IP de --host-ip (la que el router usara para el wget)
#   6) ficheros necesarios: kernel parcheado, dropbearmulti, clave ssh
set -u

DEV=/dev/ttyUSB0; HTTP_PORT=8080; HOST_IP=""; FIX=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dev) DEV="$2"; shift 2;;
    --http-port) HTTP_PORT="$2"; shift 2;;
    --host-ip) HOST_IP="$2"; shift 2;;
    --fix) FIX=1; shift;;
    -h|--help) sed -n '2,20p' "$0"; exit 0;;
    *) echo "arg desconocido: $1"; exit 2;;
  esac
done
# Autodetecta la IP del PC en la LAN si no se paso --host-ip (portable en cualquier equipo):
if [ -z "$HOST_IP" ]; then
  HOST_IP="$(ip route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)"
  [ -z "$HOST_IP" ] && HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi

# raiz del repo = carpeta padre de este script
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/.." && pwd)"
OKS=0; WARN=0; FAIL=0
green(){ printf '  \033[32m[ OK ]\033[0m %s\n' "$1"; OKS=$((OKS+1)); }
warn(){  printf '  \033[33m[WARN]\033[0m %s\n' "$1"; WARN=$((WARN+1)); }
bad(){   printf '  \033[31m[FALLO]\033[0m %s\n' "$1"; FAIL=$((FAIL+1)); }
fixcmd(){ printf '         arreglar: \033[36m%s\033[0m\n' "$1"; }
run_fix(){ printf '  \033[35m>> %s\033[0m\n' "$*"; "$@"; }

echo "== preflight (host) == dev=$DEV http=$HTTP_PORT host-ip=$HOST_IP fix=$FIX"

# 1) python3 + pyserial -------------------------------------------------------
if command -v python3 >/dev/null 2>&1; then
  if python3 -c 'import serial' 2>/dev/null; then green "python3 + pyserial"
  else
    bad "falta el modulo python 'pyserial'"
    fixcmd "pip3 install --user pyserial   (o: sudo apt install python3-serial)"
    if [ "$FIX" = 1 ]; then
      run_fix sudo apt-get install -y python3-serial || run_fix pip3 install --user pyserial
    fi
  fi
else
  bad "no hay python3"; fixcmd "sudo apt install python3"
  [ "$FIX" = 1 ] && run_fix sudo apt-get install -y python3
fi

# 2) dispositivo serie --------------------------------------------------------
if [ -e "$DEV" ]; then
  if [ -w "$DEV" ]; then green "serie $DEV escribible"
  else
    bad "$DEV existe pero NO es escribible por $(id -un)"
    if id -nG 2>/dev/null | grep -qw dialout; then
      warn "estas en 'dialout' pero el permiso no aplica aun (reinicia sesion)"
    fi
    fixcmd "sudo usermod -aG dialout $(id -un)   (permanente; requiere reiniciar sesion)"
    fixcmd "sudo chmod 666 $DEV                  (inmediato; se revierte al reconectar)"
    if [ "$FIX" = 1 ]; then
      run_fix sudo usermod -aG dialout "$(id -un)"
      run_fix sudo chmod 666 "$DEV"
      [ -w "$DEV" ] && green "ahora $DEV es escribible"
    fi
  fi
else
  bad "no existe $DEV (¿esta enchufado el adaptador/ESP32?)"
  fixcmd "conecta el adaptador USB-UART; comprueba con: ls -l /dev/ttyUSB* /dev/ttyACM*"
fi

# 3) ufw (firewall) -----------------------------------------------------------
if command -v ufw >/dev/null 2>&1; then
  ST="$(sudo -n ufw status 2>/dev/null || true)"
  if [ -z "$ST" ]; then
    warn "no puedo leer 'ufw status' sin sudo; si ufw esta activo abre el $HTTP_PORT"
    fixcmd "sudo ufw allow $HTTP_PORT/tcp"
    if [ "$FIX" = 1 ]; then run_fix sudo ufw allow "$HTTP_PORT"/tcp; fi
  elif echo "$ST" | grep -qi '^Status: active'; then
    if echo "$ST" | grep -qE "(^|[[:space:]])$HTTP_PORT(/tcp)?([[:space:]]|$).*ALLOW"; then
      green "ufw activo y $HTTP_PORT/tcp PERMITIDO"
    else
      bad "ufw ACTIVO y $HTTP_PORT/tcp NO permitido (el router no podra bajar dropbearmulti)"
      fixcmd "sudo ufw allow $HTTP_PORT/tcp"
      if [ "$FIX" = 1 ]; then run_fix sudo ufw allow "$HTTP_PORT"/tcp; fi
    fi
  else
    green "ufw instalado pero INACTIVO (no bloquea el $HTTP_PORT)"
  fi
else
  green "sin ufw (no hay firewall que bloquee el $HTTP_PORT)"
fi

# 4) puerto http libre --------------------------------------------------------
LISTEN="$( (ss -ltnH 2>/dev/null || netstat -ltn 2>/dev/null) | grep -E "[:.]$HTTP_PORT[[:space:]]" || true)"
if [ -z "$LISTEN" ]; then green "puerto $HTTP_PORT libre"
else
  warn "algo escucha en el $HTTP_PORT (router.py levanta el suyo; puede chocar)"
  echo "         $LISTEN"
  PIDS="$( (ss -ltnpH 2>/dev/null | grep -E "[:.]$HTTP_PORT[[:space:]]" | grep -oE 'pid=[0-9]+' | cut -d= -f2) 2>/dev/null | sort -u)"
  [ -n "$PIDS" ] && fixcmd "kill $PIDS"
  if [ "$FIX" = 1 ] && [ -n "$PIDS" ]; then run_fix kill $PIDS; fi
fi

# 5) IP del PC ----------------------------------------------------------------
if ip -4 addr show 2>/dev/null | grep -qw "$HOST_IP"; then green "el PC tiene la IP $HOST_IP"
else
  warn "el PC NO tiene la IP $HOST_IP (es la que el router usa para el wget)"
  echo "         IPs actuales: $(ip -4 -o addr show 2>/dev/null | awk '{print $4}' | tr '\n' ' ')"
  fixcmd "usa --host-ip <IP real del PC en la LAN del router>"
fi

# 6) ficheros necesarios ------------------------------------------------------
check_file(){ if [ -s "$ROOT/$1" ]; then green "fichero $1"; else bad "falta/vacio: $1 ($2)"; fi; }
check_file "uboot_re/kernel_patched.bin"        "kernel parcheado init=/bin/sh"
check_file "profiles/ssh-lan/files/dropbearmulti" "dropbear estatico MIPS (SSH)"
# Clave SSH: en un clon nuevo NO existe (config/ssh/ esta en .gitignore). Con --fix la generamos.
if [ -s "$ROOT/config/ssh/id_router" ] && [ -s "$ROOT/config/ssh/id_router.pub" ]; then
  green "clave SSH config/ssh/id_router(.pub)"
else
  if [ "$FIX" = 1 ] && command -v ssh-keygen >/dev/null 2>&1; then
    mkdir -p "$ROOT/config/ssh"
    run_fix ssh-keygen -t ed25519 -N '' -f "$ROOT/config/ssh/id_router" -C router-mitrastar
    cp -f "$ROOT/config/ssh/id_router.pub" "$ROOT/profiles/ssh-lan/files/authorized_keys.pub" 2>/dev/null
    [ -s "$ROOT/config/ssh/id_router" ] && green "clave SSH generada (config/ssh/id_router)" \
      || bad "no pude generar la clave SSH"
  else
    bad "falta la clave SSH config/ssh/id_router (se genera con --fix, o router.py la crea al arrancar)"
    fixcmd "ssh-keygen -t ed25519 -N '' -f config/ssh/id_router -C router-mitrastar"
  fi
fi

echo "-- resumen: $OKS OK, $WARN warn, $FAIL fallo --"
if [ "$FAIL" -gt 0 ]; then
  [ "$FIX" = 1 ] || echo "   repite con --fix para arreglar con sudo lo que se pueda."
  exit 1
fi
exit 0
