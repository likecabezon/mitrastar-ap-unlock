#!/bin/sh
# ap-extender / device.sh  — VALIDADO 2026-12-22 (topologia A: backhaul por CABLE).
# Levanta WiFi AP WPA2 (ra0) + bridge con el switch LAN (eth0). TODO en RAM, sin flash.
# Probado: movil asociado WPA2-AES y navegando; el equipo hace ping a gw/LAN/8.8.8.8.
#
# NOTA: el SSH/base-env de gestion NO va aqui; lo aporta el INICIADOR (modo os-base),
#       compartido por todos los perfiles (ver docs/04).
# NOTA: enchufar el cable a un puerto LAN (NO al puerto INTERNET/WAN).

echo "AP_START"
if ! mount | grep -q ' /tmp '; then mount -t ramfs ramfs /tmp; fi
if [ ! -d /tmp/etc ]; then cp -a /usr/etc /tmp; fi
mkdir -p /tmp/var/run /tmp/var/lock /tmp/var/log

# WIFI_CONF_BEGIN (tools/wifi_apply.py reutiliza esta seccion en caliente: no borrar las marcas)
# --- CONFIG (viene de config/local.conf, inyectada por router.py). Si se ejecuta a MANO
#     sin esa inyeccion, estos ':=' aplican los valores por defecto VALIDADOS 2026-12-22. ---
: ${WIFI_SSID:=wifi_alto}
: ${WIFI_PSK:=12345678}
: ${WIFI_AUTH:=WPA2PSK}
: ${WIFI_ENCRYPT:=AES}
: ${WIFI_COUNTRY:=ES}
: ${WIFI_COUNTRYREGION:=1}
: ${WIFI_CHANNEL:=11}        # 11 + ext ABAJO (ch7); medir con wifi_apply.py --scan
: ${WIFI_HT_BW:=1}           # 40 MHz (doble de velocidad)
: ${WIFI_HT_EXTCHA:=0}       # extension ABAJO (obligatorio con canal 11)
: ${WIFI_HT_GI:=1}           # short GI
: ${WIFI_WMM:=1}             # IMPRESCINDIBLE: habilita A-MPDU (802.11n real)
: ${WIFI_TXBURST:=1}
: ${WIFI_TXPOWER:=100}
: ${WIFI_BSSCOEX:=0}         # no caer a 20MHz por redes vecinas
: ${WIFI_WPS:=0}             # WPS off (seguridad)
: ${WIFI_HT_MCS:=33}         # 33 = auto
: ${WIFI_HIDESSID:=0}
: ${WIFI_REKEY:=3600}        # rotacion de la clave de grupo en segundos (0 = nunca)
: ${WIFI_ACL_POLICY:=0}      # 0=off 1=solo la lista 2=todos menos la lista
: ${WIFI_ACL_LIST:=}         # MACs separadas por ;

# El driver Ralink lee RT2860AP0.dat (NO RT2860AP.dat). Config ANTES del insmod.
# setk: fija clave=valor de forma SEGURA ante caracteres especiales en SSID/clave (no usa
# sed con el valor como patron): borra la linea y la reescribe con echo literal.
D=/tmp/etc/Wireless/RT2860AP/RT2860AP0.dat
setk(){ grep -q "^$1=" "$D" && sed -i "/^$1=/d" "$D"; echo "$1=$2" >> "$D"; }
setk SSID1            "$WIFI_SSID"
setk WPAPSK1          "$WIFI_PSK"
setk AuthMode         "$WIFI_AUTH"
setk EncrypType       "$WIFI_ENCRYPT"
# WIFI_CHANNEL=auto: arranca con 9 + ext arriba y, con la radio en marcha, wifi_auto elige el mejor.
WIFI_AUTO=0
if [ "$WIFI_CHANNEL" = auto ]; then WIFI_AUTO=1; WIFI_CHANNEL=9; WIFI_HT_EXTCHA=1; fi
setk CountryCode      "$WIFI_COUNTRY"
setk CountryRegion    "$WIFI_COUNTRYREGION"
# --- Rendimiento 40MHz (VALIDADO 2026-12-22: enlace 150, real 66/50 vs 40 antes) ---
# CLAVE: en 2.4GHz el 40MHz NO cuajaba en canal 1 (coexistencia/vecinos). Canal 11 + ext ABAJO sí.
setk Channel          "$WIFI_CHANNEL"
setk HT_BW            "$WIFI_HT_BW"
setk HT_EXTCHA        "$WIFI_HT_EXTCHA"
setk HT_GI            "$WIFI_HT_GI"
setk WmmCapable       "$WIFI_WMM"
setk TxBurst          "$WIFI_TXBURST"
setk TxPower          "$WIFI_TXPOWER"
setk HT_BSSCoexistence "$WIFI_BSSCOEX"
setk WscConfMode      "$WIFI_WPS"
setk HT_MCS           "$WIFI_HT_MCS"
setk HideSSID         "$WIFI_HIDESSID"
# --- Seguridad: rotacion de la clave de grupo y filtro MAC (BSS 0 = ra0) ---
if [ "$WIFI_REKEY" = 0 ]; then setk RekeyMethod DISABLE; else setk RekeyMethod TIME; fi
setk RekeyInterval    "$WIFI_REKEY"
setk AccessPolicy0    "$WIFI_ACL_POLICY"
setk AccessControlList0 "$WIFI_ACL_LIST"
# wifi_auto: mide la ocupacion por canal (requiere ra0 levantada; ~25 s) y deja en AP0.dat el canal
# principal y la extension con menos interferencia. Despues hay que recargar el driver.
# Nunca elige 12/13 como principal (invisibles para algunos clientes); si como extension.
wifi_auto(){
  S=/tmp/wifi_scan.txt
  # Un barrido suelto a menudo NO oye redes que si estan (medido: canal 1 = 0 en 2 de 5 barridos, ~200
  # en el resto). El error es siempre por defecto: 4 barridos y el MAXIMO de cada canal.
  c=1; while [ $c -le 13 ]; do eval "D_$c=0"; c=$((c+1)); done
  n=0; SUM=0
  while [ $n -lt 4 ]; do
    /userfs/bin/iwpriv ra0 set AutoChannelSel=2
    sleep 4; i=0; P=0
    while [ $i -lt 6 ] && [ $P = 0 ]; do
      sleep 1; i=$((i+1))
      /userfs/bin/iwpriv ra0 get_channel_info > $S
      while read c d f; do
        case "$c" in [1-9]|1[0-3])
          P=$((P+d)); eval "O=\$D_$c"
          if [ $d -gt $O ]; then eval "D_$c=$d"; fi;;
        esac
      done < $S
    done
    SUM=$((SUM+P)); n=$((n+1))
  done
  if [ $SUM = 0 ]; then echo "WIFI_AUTO_FAIL: no scan data, using channel $WIFI_CHANNEL"; return 1; fi
  BEST=999999; c=1
  while [ $c -le 11 ]; do
    eval "M=\$D_$c"
    for e in 0 1; do
      if [ $e = 0 ]; then x=$((c-4)); else x=$((c+4)); fi
      if [ "$WIFI_HT_BW" = 1 ]; then
        if [ $x -lt 1 ] || [ $x -gt 13 ]; then continue; fi
        eval "X=\$D_$x"
      else X=0; fi
      # suma de ambos canales; a igualdad, el principal mas libre
      T=$(((M+X)*1000+M))
      if [ $T -lt $BEST ]; then BEST=$T; WIFI_CHANNEL=$c; WIFI_HT_EXTCHA=$e; fi
    done
    c=$((c+1))
  done
  setk Channel   "$WIFI_CHANNEL"
  setk HT_EXTCHA "$WIFI_HT_EXTCHA"
  echo "WIFI_AUTO_OK: channel=$WIFI_CHANNEL extcha=$WIFI_HT_EXTCHA score=$((BEST/1000))"
}
# WIFI_CONF_END

# Modulos en ORDEN de dependencias (resuelto con readelf):
echo "MODS"
insmod /lib/modules/module_sel.ko
insmod /lib/modules/usbhost/usbledctl.ko
insmod /lib/modules/tcledctrl.ko
insmod /lib/modules/tccicmd.ko
insmod /lib/modules/raeth.ko          # -> eth0 (switch LAN)
insmod /lib/modules/rt3593ap.ko       # -> ra0 (WiFi 2.4GHz AP, lee AP0.dat)

if [ "$WIFI_AUTO" = 1 ]; then
  ifconfig ra0 0.0.0.0 up
  wifi_auto
  ifconfig ra0 down
  rmmod rt3593ap
  insmod /lib/modules/rt3593ap.ko
fi

# Bridge L2 PURO: SIN servidor DHCP, SIN NAT (seguro para la LAN de casa).
echo "BRIDGE"
BR=/usr/bin/brctl
ifconfig ra0 0.0.0.0 up
ifconfig eth0 0.0.0.0
$BR addbr br0
$BR addif br0 eth0
$BR addif br0 ra0
$BR setfd br0 0
$BR stp br0 off
ifconfig br0 up
# IP de gestion opcional (elige una FUERA del pool DHCP del router; NO levantamos DHCP aqui):
# ifconfig br0 192.168.1.250 netmask 255.255.255.0
echo "DONE"
$BR show
