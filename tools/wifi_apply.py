#!/usr/bin/env python3
"""
wifi_apply.py — gestiona el WiFi del router EN CALIENTE por SSH (todo en RAM, sin tocar flash).

    python3 tools/wifi_apply.py            # aplica config/local.conf (corta el WiFi unos segundos)
    python3 tools/wifi_apply.py --dry      # valida y muestra el script (clave oculta), sin tocar nada
    python3 tools/wifi_apply.py --status   # canal, reintentos y clientes conectados (solo lectura)
    python3 tools/wifi_apply.py --scan [N] # mide la ocupacion por canal N veces (def. 4; el WiFi se
                                           # corta unos segundos) y recomienda canal a 40 MHz

Con WIFI_CHANNEL="auto" el propio router mide y elige canal en cada arranque y en cada aplicacion.

La seccion que escribe RT2860AP0.dat NO esta aqui: se extrae de profiles/ap-extender/device.sh
(entre WIFI_CONF_BEGIN y WIFI_CONF_END), asi el arranque en frio y el caliente no divergen.
"""
import os, re, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import router

DEVICE_SH = os.path.join(router.ROOT, 'profiles', 'ap-extender', 'device.sh')
IW = '/userfs/bin/iwpriv'


def ssh(cfg, script, timeout=90):
    """Ejecuta un script en el router pasandolo por stdin (evita el filtro de lineas largas)."""
    cmd = ['ssh', '-i', router.SSH_KEY, '-p', '2222', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
           '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=' + os.devnull,
           '-o', 'LogLevel=ERROR', 'root@' + cfg['MGMT_IP'],
           'umask 077; cat > /tmp/wifi_job.sh; sh /tmp/wifi_job.sh 2>&1; rm -f /tmp/wifi_job.sh']
    r = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        sys.exit('[!] SSH error: %s' % (r.stderr.strip() or r.stdout.strip()))
    return r.stdout


def wifi_section():
    m = re.search(r'^# WIFI_CONF_BEGIN.*?^# WIFI_CONF_END[^\n]*\n', open(DEVICE_SH).read(), re.S | re.M)
    if not m:
        sys.exit('[!] WIFI_CONF_BEGIN/END not found in ' + DEVICE_SH)
    return m.group(0)


def reload_script(cfg):
    # ignora SIGHUP: si la sesion SSH se cortase a mitad, el WiFi igualmente vuelve a levantarse
    return "trap '' 1\n" + router.conf_prelude(cfg) + wifi_section() + '''
[ "$WIFI_AUTO" = 1 ] && wifi_auto
BR=/usr/bin/brctl
$BR delif br0 ra0
ifconfig ra0 down
rmmod rt3593ap
insmod /lib/modules/rt3593ap.ko
ifconfig ra0 0.0.0.0 up
$BR addif br0 ra0
sleep 3
ifconfig ra0 | grep -q RUNNING && $BR show | grep -q ra0 && echo WIFI_RELOAD_OK
'''


def validate(cfg):
    errs, warns = [], []
    psk, ssid = cfg['WIFI_PSK'], cfg['WIFI_SSID']
    if not 1 <= len(ssid.encode()) <= 32:
        errs.append('WIFI_SSID must be 1-32 bytes')
    if not (8 <= len(psk) <= 63 and psk.isascii() and psk.isprintable()):
        errs.append('WIFI_PSK must be 8-63 printable ASCII characters')
    elif len(psk) < 12 or psk.isdigit():
        warns.append('WIFI_PSK is WEAK: use 12+ characters, not only digits')
    auto = cfg['WIFI_CHANNEL'] == 'auto'
    try:
        ch = 9 if auto else int(cfg['WIFI_CHANNEL'])
        power, rekey = int(cfg['WIFI_TXPOWER']), int(cfg['WIFI_REKEY'])
    except ValueError:
        return errs + ['WIFI_CHANNEL must be a number or auto; WIFI_TXPOWER and WIFI_REKEY must be numbers'], warns
    if not 1 <= ch <= 13:
        errs.append('WIFI_CHANNEL must be 1-13')
    elif cfg['WIFI_HT_BW'] == '1' and not auto:
        ext = ch - 4 if cfg['WIFI_HT_EXTCHA'] == '0' else ch + 4
        if not 1 <= ext <= 13:
            errs.append('40MHz: channel %d with WIFI_HT_EXTCHA=%s puts the extension on channel %d'
                        % (ch, cfg['WIFI_HT_EXTCHA'], ext))
    if not 1 <= power <= 100:
        errs.append('WIFI_TXPOWER must be 1-100')
    if rekey and rekey < 60:
        errs.append('WIFI_REKEY must be 0 (off) or >= 60 seconds')
    if cfg['WIFI_ACL_POLICY'] not in ('0', '1', '2'):
        errs.append('WIFI_ACL_POLICY must be 0, 1 or 2')
    macs = [m for m in cfg['WIFI_ACL_LIST'].split(';') if m]
    if any(not re.fullmatch(r'([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', m) for m in macs):
        errs.append('WIFI_ACL_LIST must be MACs separated by ;')
    if cfg['WIFI_ACL_POLICY'] == '1' and not macs:
        errs.append('WIFI_ACL_POLICY=1 with an empty list would lock every client out')
    return errs, warns


def status(cfg):
    print(ssh(cfg, '''%s ra0 stat | grep -e '^Tx' -e '^Rx with' -e '^Channel'
dmesg -c > /dev/null
%s ra0 show stainfo
dmesg | grep -e '^MAC' -e '^..:..:..:..:..:..'
''' % (IW, IW)))


def parse_scan(text):
    """Maximo 'Dirty' por canal: un barrido suelto se pierde redes, nunca se las inventa."""
    total = {}
    for ch, dirty, _ in re.findall(r'^(\d+)\s+(\d+)\s+(\d+)\s*$', text, re.M):
        total[int(ch)] = max(total.get(int(ch), 0), int(dirty))
    return total


def scan(cfg, n):
    # el driver solo rellena 'Dirty' al ACABAR el barrido (~6 s); antes lee todo a 0: sondear hasta verlo
    sample = '''%s ra0 set AutoChannelSel=2
sleep 4
i=0
while [ $i -lt 8 ]; do
sleep 1
%s ra0 get_channel_info > /tmp/wifi_scan.txt
grep '^[0-9]' /tmp/wifi_scan.txt | grep -qv '^[0-9]*  *0  *[0-9]* *$' && break
i=$((i+1))
done
cat /tmp/wifi_scan.txt
''' % (IW, IW)
    out = ssh(cfg, "trap '' 1\nCH=$(grep '^Channel=' /etc/Wireless/RT2860AP/RT2860AP0.dat)\n" + sample * n
              + '%s ra0 set $CH\necho RESTORED $CH\n' % IW, 30 + 15 * n)
    total = parse_scan(out)
    if len(total) != 13 or not any(total.values()):
        sys.exit('[!] unexpected scan output:\n' + out)
    print('channel  occupancy (max of %d sweeps; lower is better)' % n)
    for c in sorted(total):
        print('%7d  %.0f' % (c, total[c]))
    pairs = [(total[c] + total[c + d], c, e) for c in total for d, e in ((-4, 0), (4, 1)) if c + d in total]
    print('\nbest 40MHz combinations (main + extension):')
    for score, c, e in sorted(pairs, key=lambda p: (p[0], total[p[1]]))[:4]:
        print('  WIFI_CHANNEL="%d" WIFI_HT_EXTCHA="%d"  -> %.0f' % (c, e, score))
    print('\nradio is back on ' + out.split('RESTORED')[-1].strip())


def main():
    args = sys.argv[1:]
    cfg = router.load_conf()
    if args[:1] in (['-h'], ['--help']):
        print(__doc__); return 0
    if args == ['--status']:
        status(cfg); return 0
    if args[:1] == ['--scan'] and len(args) <= 2:
        scan(cfg, max(1, min(10, int(args[1]))) if len(args) == 2 else 4); return 0
    if args not in ([], ['--dry']):
        sys.exit(__doc__)
    errs, warns = validate(cfg)
    for w in warns: print('[!] ' + w)
    for e in errs: print('[!] ERROR: ' + e)
    if errs: return 2
    if args:
        shown = dict(cfg, WIFI_PSK='********')
        print(reload_script(shown)); return 0
    out = ssh(cfg, reload_script(cfg))
    print(out.strip())
    return 0 if 'WIFI_RELOAD_OK' in out else 1


if __name__ == '__main__':
    sys.exit(main())
