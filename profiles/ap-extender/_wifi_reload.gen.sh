#!/bin/sh
D=/tmp/etc/Wireless/RT2860AP/RT2860AP0.dat
echo WIFI_RELOAD_START
/usr/bin/brctl delif br0 ra0 2>/dev/null
ifconfig ra0 down 2>/dev/null
rmmod rt3593ap 2>/dev/null
if grep -q '^SSID1=' $D; then sed -i 's|^SSID1=.*|SSID1=wifi_alto|' $D; else echo 'SSID1=wifi_alto' >> $D; fi
if grep -q '^WPAPSK1=' $D; then sed -i 's|^WPAPSK1=.*|WPAPSK1=12345678|' $D; else echo 'WPAPSK1=12345678' >> $D; fi
if grep -q '^AuthMode=' $D; then sed -i 's|^AuthMode=.*|AuthMode=WPA2PSK|' $D; else echo 'AuthMode=WPA2PSK' >> $D; fi
if grep -q '^EncrypType=' $D; then sed -i 's|^EncrypType=.*|EncrypType=AES|' $D; else echo 'EncrypType=AES' >> $D; fi
if grep -q '^CountryCode=' $D; then sed -i 's|^CountryCode=.*|CountryCode=ES|' $D; else echo 'CountryCode=ES' >> $D; fi
if grep -q '^CountryRegion=' $D; then sed -i 's|^CountryRegion=.*|CountryRegion=1|' $D; else echo 'CountryRegion=1' >> $D; fi
if grep -q '^Channel=' $D; then sed -i 's|^Channel=.*|Channel=11|' $D; else echo 'Channel=11' >> $D; fi
if grep -q '^HT_BW=' $D; then sed -i 's|^HT_BW=.*|HT_BW=1|' $D; else echo 'HT_BW=1' >> $D; fi
if grep -q '^HT_EXTCHA=' $D; then sed -i 's|^HT_EXTCHA=.*|HT_EXTCHA=0|' $D; else echo 'HT_EXTCHA=0' >> $D; fi
if grep -q '^HT_GI=' $D; then sed -i 's|^HT_GI=.*|HT_GI=1|' $D; else echo 'HT_GI=1' >> $D; fi
if grep -q '^HT_MCS=' $D; then sed -i 's|^HT_MCS=.*|HT_MCS=33|' $D; else echo 'HT_MCS=33' >> $D; fi
if grep -q '^WmmCapable=' $D; then sed -i 's|^WmmCapable=.*|WmmCapable=1|' $D; else echo 'WmmCapable=1' >> $D; fi
if grep -q '^HT_BSSCoexistence=' $D; then sed -i 's|^HT_BSSCoexistence=.*|HT_BSSCoexistence=0|' $D; else echo 'HT_BSSCoexistence=0' >> $D; fi
if grep -q '^TxBurst=' $D; then sed -i 's|^TxBurst=.*|TxBurst=1|' $D; else echo 'TxBurst=1' >> $D; fi
if grep -q '^TxPower=' $D; then sed -i 's|^TxPower=.*|TxPower=100|' $D; else echo 'TxPower=100' >> $D; fi
if grep -q '^HideSSID=' $D; then sed -i 's|^HideSSID=.*|HideSSID=0|' $D; else echo 'HideSSID=0' >> $D; fi
if grep -q '^WscConfMode=' $D; then sed -i 's|^WscConfMode=.*|WscConfMode=0|' $D; else echo 'WscConfMode=0' >> $D; fi
insmod /lib/modules/rt3593ap.ko
ifconfig ra0 0.0.0.0 up
/usr/bin/brctl addif br0 ra0
echo WIFI_RELOAD_DONE
grep -i -e '^WmmCapable=' -e '^HT_BW=' -e '^HT_EXTCHA=' -e '^Channel=' $D
