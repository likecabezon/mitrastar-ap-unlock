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

# --- CONFIG (viene de config/local.conf, inyectada por router.py). Si se ejecuta a MANO
#     sin esa inyeccion, estos ':=' aplican los valores por defecto VALIDADOS 2026-12-22. ---
: ${WIFI_SSID:=wifi_alto}
: ${WIFI_PSK:=12345678}
: ${WIFI_AUTH:=WPA2PSK}
: ${WIFI_ENCRYPT:=AES}
: ${WIFI_COUNTRY:=ES}
: ${WIFI_COUNTRYREGION:=1}
: ${WIFI_CHANNEL:=11}        # 11 + ext ABAJO (ch7); banda alta menos saturada
: ${WIFI_HT_BW:=1}           # 40 MHz (doble de velocidad)
: ${WIFI_HT_EXTCHA:=0}       # extension ABAJO (obligatorio con canal 11)
: ${WIFI_HT_GI:=1}           # short GI
: ${WIFI_WMM:=1}             # IMPRESCINDIBLE: habilita A-MPDU (802.11n real)
: ${WIFI_TXBURST:=1}
: ${WIFI_TXPOWER:=100}
: ${WIFI_BSSCOEX:=0}         # no caer a 20MHz por redes vecinas
: ${WIFI_WPS:=0}             # WPS off (seguridad)

# El driver Ralink lee RT2860AP0.dat (NO RT2860AP.dat). Config ANTES del insmod.
# setk: fija clave=valor de forma SEGURA ante caracteres especiales en SSID/clave (no usa
# sed con el valor como patron): borra la linea y la reescribe con echo literal.
D=/tmp/etc/Wireless/RT2860AP/RT2860AP0.dat
setk(){ grep -q "^$1=" "$D" && sed -i "/^$1=/d" "$D"; echo "$1=$2" >> "$D"; }
setk SSID1            "$WIFI_SSID"
setk WPAPSK1          "$WIFI_PSK"
setk AuthMode         "$WIFI_AUTH"
setk EncrypType       "$WIFI_ENCRYPT"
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

# Modulos en ORDEN de dependencias (resuelto con readelf):
echo "MODS"
insmod /lib/modules/module_sel.ko
insmod /lib/modules/usbhost/usbledctl.ko
insmod /lib/modules/tcledctrl.ko
insmod /lib/modules/tccicmd.ko
insmod /lib/modules/raeth.ko          # -> eth0 (switch LAN)
insmod /lib/modules/rt3593ap.ko       # -> ra0 (WiFi 2.4GHz AP, lee AP0.dat)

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
