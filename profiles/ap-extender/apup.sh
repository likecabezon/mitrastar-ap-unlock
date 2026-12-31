#!/bin/sh
# ap-extender bring-up (RAM-only, sin flash). Idempotente.
# Orden de modulos resuelto por analisis de simbolos (readelf).
echo "AP_START"
if ! mount | grep -q ' /tmp '; then mount -t ramfs ramfs /tmp; fi
if [ ! -d /tmp/etc ]; then cp -a /usr/etc /tmp; fi
mkdir -p /tmp/var/run /tmp/var/lock /tmp/var/log
D=/tmp/etc/Wireless/RT2860AP/RT2860AP0.dat
BR=/usr/bin/brctl
# --- config WiFi (antes del insmod del driver) ---
sed -i 's/^SSID1=.*/SSID1=wifi_alto/' $D
sed -i 's/^WPAPSK1=.*/WPAPSK1=12345678/' $D
sed -i 's/^AuthMode=.*/AuthMode=WPA2PSK/' $D
sed -i 's/^EncrypType=.*/EncrypType=AES/' $D
sed -i 's/^Channel=.*/Channel=1/' $D
sed -i 's/^CountryCode=.*/CountryCode=ES/' $D
sed -i 's/^CountryRegion=.*/CountryRegion=1/' $D
# --- modulos (orden de dependencias) ---
echo "MODS"
insmod /lib/modules/module_sel.ko
insmod /lib/modules/usbhost/usbledctl.ko
insmod /lib/modules/tcledctrl.ko
insmod /lib/modules/tccicmd.ko
insmod /lib/modules/raeth.ko
insmod /lib/modules/rt3593ap.ko
# --- red: bridge L2 puro (SIN IP, SIN DHCP, SIN NAT) ---
echo "IFACES"
ifconfig ra0 0.0.0.0 up
ifconfig eth0 0.0.0.0
$BR addbr br0
$BR addif br0 eth0
$BR addif br0 ra0
$BR setfd br0 0
$BR stp br0 off
ifconfig br0 up
echo "DONE"
ifconfig ra0
$BR show
