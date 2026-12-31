#!/usr/bin/env python3
"""
wifi_apply.py — aplica la config WiFi de config/local.conf al router EN CALIENTE.
Lee config/local.conf (gitignored), genera un script de recarga del driver y lo
empuja/ejecuta por telnet (shell root por LAN). Todo en RAM, sin tocar flash.

Uso:
    python3 tools/wifi_apply.py            # aplica usando config/local.conf
    python3 tools/wifi_apply.py --dry      # solo muestra el script que ejecutaria
"""
import os, re, sys, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONF = os.path.join(ROOT, "config", "local.conf")
RTCMD = os.environ.get("RTCMD", "/tmp/claude-1000/s/887353377404/scratchpad/rtcmd.py")

def load_conf(path):
    cfg = {}
    with open(path) as f:
        for ln in f:
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            v = v.split("#", 1)[0].strip().strip('"').strip("'")
            cfg[k.strip()] = v
    return cfg

def build_device_script(c):
    D = "/tmp/etc/Wireless/RT2860AP/RT2860AP0.dat"
    # (clave_en_dat, valor)
    pairs = [
        ("SSID1", c["WIFI_SSID"]), ("WPAPSK1", c["WIFI_PSK"]),
        ("AuthMode", c["WIFI_AUTH"]), ("EncrypType", c["WIFI_ENCRYPT"]),
        ("CountryCode", c["WIFI_COUNTRY"]), ("CountryRegion", c["WIFI_COUNTRYREGION"]),
        ("Channel", c["WIFI_CHANNEL"]), ("HT_BW", c["WIFI_HT_BW"]),
        ("HT_EXTCHA", c["WIFI_HT_EXTCHA"]), ("HT_GI", c["WIFI_HT_GI"]),
        ("HT_MCS", c["WIFI_HT_MCS"]), ("WmmCapable", c["WIFI_WMM"]),
        ("HT_BSSCoexistence", c.get("WIFI_BSSCOEX", "0")),
        ("TxBurst", c["WIFI_TXBURST"]), ("TxPower", c["WIFI_TXPOWER"]),
        ("HideSSID", c["WIFI_HIDESSID"]), ("WscConfMode", c["WIFI_WPS"]),
    ]
    lines = ["#!/bin/sh", "D=%s" % D, "echo WIFI_RELOAD_START"]
    # sacar ra0 del bridge y bajar driver
    lines += [
        "/usr/bin/brctl delif br0 ra0 2>/dev/null",
        "ifconfig ra0 down 2>/dev/null",
        "rmmod rt3593ap 2>/dev/null",
    ]
    # editar el .dat: reemplaza la clave si existe, si no la anade
    for k, v in pairs:
        lines.append("if grep -q '^%s=' $D; then sed -i 's|^%s=.*|%s=%s|' $D; else echo '%s=%s' >> $D; fi"
                     % (k, k, k, v, k, v))
    # recargar driver y re-montar bridge
    lines += [
        "insmod /lib/modules/rt3593ap.ko",
        "ifconfig ra0 0.0.0.0 up",
        "/usr/bin/brctl addif br0 ra0",
        "echo WIFI_RELOAD_DONE",
        "grep -i -e '^WmmCapable=' -e '^HT_BW=' -e '^HT_EXTCHA=' -e '^Channel=' $D",
    ]
    return "\n".join(lines) + "\n"

def main():
    c = load_conf(CONF)
    script = build_device_script(c)
    out = os.path.join(HERE, "..", "profiles", "ap-extender", "_wifi_reload.gen.sh")
    with open(out, "w") as f:
        f.write(script)
    if "--dry" in sys.argv:
        print(script); return
    # empujar y ejecutar
    subprocess.run([sys.executable, RTCMD, "--pushfile", out, "/tmp/wifi_reload.sh"], check=True)
    r = subprocess.run([sys.executable, RTCMD, "--run", "sh /tmp/wifi_reload.sh 2>&1"],
                       capture_output=True, text=True)
    print(r.stdout)

if __name__ == "__main__":
    main()
