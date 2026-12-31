#!/bin/bash
# Se ejecuta en TU PC. Recibe $PROFILE_DIR y $DEV.
# Sirve profiles/ssh-lan/files/ por HTTP para que el router los baje con wget.
cd "$PROFILE_DIR/files" 2>/dev/null || exit 0
if ls -A . >/dev/null 2>&1; then
  echo "[host] sirviendo $(pwd) en http://10.0.0.1:8080 (Ctrl-C para parar)"
  exec python3 -m http.server 8080 --bind 10.0.0.1
else
  echo "[host] files/ vacio; no levanto HTTP."
fi
