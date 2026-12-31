#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
router.py — orquestador general del MitraStar HGW-2501GN-R2 por UART.

Lleva el equipo a la ETAPA que pidas y, opcionalmente, aplica un PERFIL de
configuracion. Metodo de carga por defecto: XMODEM-1K a 115200 (lento/fiable, ~6-8 min).
Carga rapida opcional con --fast-baud N: U-Boot ACEPTA 'loadx <addr> <baud>' (verificado), pero el
puente ESP32+CH340 actual NO transporta >115200 y cae a 115200; sirve con un FTDI/CP2102 3.3V directo.
(Kernel comprimido LZMA + descompresion en U-Boot: experimento aparte, ver docs/07.)

NADA de esto escribe flash: todo vive en RAM (volatil).

ETAPAS (--stage):
  hal       -> dejar en 'ZHAL>'            (bootbase/HAL crudo)
  uboot     -> dejar en 'u-boot #'         (U-Boot crudo)
  os-raw    -> Linux init=/bin/sh, shell '#' sin configurar
  os-base   -> os-raw + prep_rootfs (/tmp,/proc,modulos) + gestion por LAN (DEFECTO=SSH cifrado; --telnet opcional)
  os-config -> os-raw + prep_rootfs + aplica --profile + gestion por LAN (SSH de serie). Orden robusto:
               prep_rootfs -> perfil (bridge/WiFi) -> gestion (IP en br0/eth0 + sshd/telnetd), SIEMPRE
               volviendo a 'u-boot #' confirmado antes del 'go' (sync_uboot).

PERFILES (--profile NAME)  en  profiles/NAME/ :
  device.sh   comandos que se ejecutan EN EL ROUTER (se envian por serie, linea a linea)
  host.sh     (opcional) se ejecuta EN TU PC antes del device.sh  (p.ej. levantar tftpd
              sirviendo ./files para que el router haga 'tftp -g'); recibe $PROFILE_DIR y $DEV
  files/      binarios/configs a servir al router (pull por LAN con tftp/wget)
  README.md   que hace el perfil

RESET (--reset): como volver a frio antes de empezar
  none       (defecto) usa el estado actual
  watchdog   desde el OS: arma /dev/watchdog y deja de alimentarlo -> reset
  uboot-re   si estas en u-boot #, ejecuta 're'

Ejemplos:
  python3 router.py /dev/ttyUSB0 --stage uboot
  python3 router.py /dev/ttyUSB0 --stage os-raw
  python3 router.py /dev/ttyUSB0 --stage os-config --profile ap-bridge --reset watchdog
"""
import sys, os, time, argparse, subprocess, random, struct

SOH=0x01; STX=0x02; EOT=0x04; ACK=0x06; NAK=0x15; CAN=0x18; CRCCHR=ord('C'); SUB=0x1A
LOADADDR=0x80002000; IMG_FLAG_ADDR=0x80001fff; KSIZE=4176992
HERE=os.path.dirname(os.path.abspath(__file__))
ROOT=os.path.dirname(HERE)
CONF_LOCAL=os.path.join(ROOT,'config','local.conf')
CONF_EXAMPLE=os.path.join(ROOT,'config','ap.conf.example')
SSH_DIR=os.path.join(ROOT,'config','ssh')
SSH_KEY=os.path.join(SSH_DIR,'id_router')

# Valores por defecto embebidos: garantizan que el flujo funcione en un clon NUEVO aunque
# no haya config/local.conf (gitignored) ni ap.conf.example. local.conf > ap.conf.example > esto.
CONF_DEFAULTS={
    'WIFI_SSID':'wifi_alto','WIFI_PSK':'12345678','WIFI_AUTH':'WPA2PSK',
    'WIFI_ENCRYPT':'AES','WIFI_COUNTRY':'ES','WIFI_COUNTRYREGION':'1',
    'WIFI_CHANNEL':'11','WIFI_HT_BW':'1','WIFI_HT_EXTCHA':'0','WIFI_HT_GI':'1',
    'WIFI_HT_MCS':'33','WIFI_BSSCOEX':'0','WIFI_WMM':'1','WIFI_TXBURST':'1',
    'WIFI_TXPOWER':'100','WIFI_HIDESSID':'0','WIFI_WPS':'0',
    'MGMT_IP':'192.168.1.250','MGMT_MASK':'255.255.255.0','MGMT_GW':'192.168.1.1',
    'TELNET_PORT':'23','SERIAL_DEV':'/dev/ttyUSB0','SERIAL_BAUD':'115200',
}

def _parse_conf(path):
    cfg={}
    try:
        with open(path) as f:
            for ln in f:
                ln=ln.strip()
                if not ln or ln.startswith('#') or '=' not in ln: continue
                k,v=ln.split('=',1)
                v=v.split('#',1)[0].strip().strip('"').strip("'")
                cfg[k.strip()]=v
    except OSError: pass
    return cfg

def ensure_local_conf():
    # En un clon nuevo NO hay config/local.conf (esta en .gitignore): lo creamos desde el
    # ejemplo para que el usuario tenga su fichero editable (SSID/clave/IPs de SU red).
    if not os.path.exists(CONF_LOCAL) and os.path.exists(CONF_EXAMPLE):
        import shutil
        try:
            shutil.copy(CONF_EXAMPLE, CONF_LOCAL)
            sys.stderr.write("[*] creado config/local.conf desde ap.conf.example "
                             "(revisalo: SSID, clave WiFi, IP de gestion)\n")
        except OSError: pass

def load_conf():
    ensure_local_conf()
    cfg=dict(CONF_DEFAULTS)
    cfg.update(_parse_conf(CONF_EXAMPLE))   # el ejemplo rellena huecos
    cfg.update(_parse_conf(CONF_LOCAL))     # local.conf manda
    return cfg

def detect_host_ip(target_ip):
    # IP del PC en la LAN del router: la que el kernel del PC usaria para alcanzar target_ip
    # (el gateway/router principal). Portable: no asume ninguna IP fija del PC.
    import socket
    try:
        s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((target_ip or '192.168.1.1', 9)); ip=s.getsockname()[0]; s.close()
        return ip
    except OSError:
        return '192.168.1.1'

def ensure_ssh_key():
    # NUNCA subimos claves privadas al repo (config/ssh/ esta en .gitignore). En un clon
    # nuevo generamos un par ed25519 propio del usuario para el SSH de gestion.
    pub=SSH_KEY+'.pub'
    if os.path.exists(SSH_KEY) and os.path.exists(pub): return True
    os.makedirs(SSH_DIR, exist_ok=True)
    sys.stderr.write("[*] no hay clave SSH en config/ssh/: generando id_router (ed25519)...\n")
    try:
        r=subprocess.call(['ssh-keygen','-t','ed25519','-N','','-f',SSH_KEY,'-C','router-mitrastar'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except OSError:
        r=1
    return r==0 and os.path.exists(pub)

def _shq(v):
    # entrecomillado seguro para shell POSIX: 'valor' con escape de comillas simples
    return "'"+str(v).replace("'", "'\\''")+"'"

def conf_prelude(cfg):
    # bloque de asignaciones que router.py antepone al device.sh del perfil, para que la
    # config (SSID/clave/canal/...) salga de config/local.conf y NO de valores hardcodeados.
    keys=['WIFI_SSID','WIFI_PSK','WIFI_AUTH','WIFI_ENCRYPT','WIFI_COUNTRY','WIFI_COUNTRYREGION',
          'WIFI_CHANNEL','WIFI_HT_BW','WIFI_HT_EXTCHA','WIFI_HT_GI','WIFI_HT_MCS','WIFI_BSSCOEX',
          'WIFI_WMM','WIFI_TXBURST','WIFI_TXPOWER','WIFI_HIDESSID','WIFI_WPS']
    L=['# --- config inyectada por router.py (desde config/local.conf) ---']
    for k in keys:
        L.append('%s=%s'%(k,_shq(cfg.get(k, CONF_DEFAULTS.get(k,'')))))
    return '\n'.join(L)+'\n'

# Frame de control de baud para el puente ESP32 (ESP32_ADAPTER). Con un adaptador USB-UART normal
# estos 13 bytes van al router como datos raros (U-Boot en getc() los ignora) y solo cuenta el cambio local.
BAUD_MAGIC=bytes([0xAA,0x55,0xAA,0x55,0xDE,0xAD,0xBE,0xEF])
def baud_frame(b):
    p=struct.pack('<I',int(b)); return BAUD_MAGIC+p+bytes([p[0]^p[1]^p[2]^p[3]])

def crc16(data):
    crc=0
    for b in data:
        crc ^= (b<<8)
        for _ in range(8):
            crc=((crc<<1)^0x1021)&0xffff if (crc & 0x8000) else (crc<<1)&0xffff
    return crc

class Dev:
    def __init__(self, device, log=None, baud=115200):
        import serial
        s=serial.Serial(); s.port=device; s.baudrate=baud
        s.bytesize=8; s.parity='N'; s.stopbits=1; s.timeout=0.3
        s.rtscts=False; s.dsrdtr=False; s.xonxoff=False
        s.dtr=False; s.rts=False          # NO resetear un ESP32 puente al abrir el puerto
        s.open(); s.dtr=False; s.rts=False
        self.s=s
        self.log=open(log,'ab') if log else None
        self.device=device; self.base_baud=baud; time.sleep(0.2)
    def set_bridge_baud(self, baud):
        # Conmuta el baud del puente (ESP32 con firmware dinamico) y sigue el PC. Inocuo con adaptador normal.
        self.s.write(baud_frame(baud)); self.s.flush(); time.sleep(0.3)
        self.s.baudrate=int(baud); time.sleep(0.2); self.s.reset_input_buffer()
    def out(self,s,end=''):
        sys.stdout.write(s+end); sys.stdout.flush()
        if self.log: self.log.write((s+end).encode('latin1','replace')); self.log.flush()
    def send(self,line): self.s.write((line+'\r').encode()); self.s.flush()
    def wait(self, needles, timeout, echo=True):
        if isinstance(needles,str): needles=[needles]
        buf=b''; t0=time.time()
        while time.time()-t0<timeout:
            c=self.s.read(256)
            if c:
                buf+=c
                if echo: self.out(c.decode('latin1','replace'))
                for i,n in enumerate(needles):
                    if n.encode() in buf: return i,buf
        return -1,buf
    def close(self): self.s.close()

# ---------- resets ----------
def do_reset(d, mode):
    if mode=='none': return
    if mode=='uboot-re':
        d.out("\n[*] reset via U-Boot 're'...\n"); d.send('re')
    elif mode=='watchdog':
        d.out("\n[*] reset via watchdog (desde OS)...\n")
        d.send("(exec 3>/dev/watchdog; sleep 300) & echo WD_ARMED"); time.sleep(1)
    # tras el reset esperaremos el autoboot en ensure_stage

# ---------- navegacion de etapas ----------
def interrupt_autoboot(d, timeout):
    d.out("[*] esperando/parando autoboot (ENCIENDE o espera el reset)...\n")
    t0=time.time()
    while time.time()-t0<timeout:
        d.s.write(b'\x1b\r'); time.sleep(0.03)
        c=d.s.read(512)
        if c:
            d.out(c.decode('latin1','replace'))
            if b'ZHAL>' in c: return 'ZHAL>'
            if b'u-boot #' in c: return 'u-boot #'
    return None

def current_prompt(d):
    d.s.reset_input_buffer(); d.send('');
    idx,_=d.wait(['u-boot #','ZHAL>','# '],3,echo=False)
    return {0:'u-boot #',1:'ZHAL>',2:'# '}.get(idx)

def zhal_to_uboot(d, tries=3):
    # Desde ZHAL> (que INUNDA el menu de ayuda a cada tecla/CR) pasar a u-boot # de forma robusta:
    # dejar amainar el flood, limpiar buffer, mandar ATGU LIMPIO y confirmar. Reintenta.
    for _ in range(tries):
        time.sleep(0.6); d.s.reset_input_buffer()
        d.send('ATGU')
        idx,_=d.wait(['u-boot #','Application terminated'],10,echo=False)
        if idx==0: return True
        if idx==1 and d.wait('u-boot #',5,echo=False)[0]==0: return True
    d.out("[!] ATGU no llego a u-boot #\n"); return False

def to_uboot(d, interrupt_timeout):
    p=current_prompt(d)
    if p=='u-boot #': return True
    if p=='ZHAL>': return zhal_to_uboot(d)
    # sin prompt (apagado/arrancando): interrumpir
    p=interrupt_autoboot(d, interrupt_timeout)
    if p=='ZHAL>': return zhal_to_uboot(d)
    return p=='u-boot #'

def to_hal(d, interrupt_timeout):
    p=current_prompt(d)
    if p=='ZHAL>': return True
    if p=='# ':  # estamos en OS: hay que resetear para volver a HAL
        do_reset(d,'watchdog')
        return interrupt_autoboot(d, interrupt_timeout)=='ZHAL>'
    if p=='u-boot #':
        d.out("[!] en u-boot #, no hay vuelta limpia a ZHAL> sin reset.\n"); return False
    return interrupt_autoboot(d, interrupt_timeout)=='ZHAL>'

# ---------- sincronizar prompt U-Boot (CRITICO antes de 'go'/'mw.b') ----------
def sync_uboot(d, tries=4):
    # Converge a un prompt 'u-boot #' CONFIRMADO (leido) desde cualquier estado, incluido un getc()
    # de espera de ENTER/ESC de un 'loadx <addr> <baud>'. Sin esto, 'go'/'mw.b' se los traga ese bucle
    # y el kernel NO arranca (bug observado 2026-12-22). Reintenta: CAN (aborta XMODEM) + ESC (sale de
    # 'press ESC') + ENTER. No asume el baud: el llamante debe dejar el puente en base_baud antes.
    for _ in range(tries):
        d.s.write(bytes([CAN,CAN,CAN])); d.s.flush(); time.sleep(0.2)
        for _ in range(6): d.s.write(b'\x1b'); d.s.flush(); time.sleep(0.08)
        d.s.write(b'\r'); d.s.flush()
        if d.wait('u-boot #',4,echo=False)[0]==0: return True
    return False

# ---------- envio XMODEM-1K (devuelve True/False) ----------
def _xmodem_send(d, data, nb):
    blk=1; off=0; sent=0; t0=time.time()
    while off<len(data):
        ch=data[off:off+1024]
        if len(ch)<1024: ch=ch+bytes([SUB])*(1024-len(ch))
        crc=crc16(ch)
        pkt=bytes([STX,blk&0xff,(255-(blk&0xff))&0xff])+ch+bytes([(crc>>8)&0xff,crc&0xff])
        r=0
        while True:
            d.s.write(pkt); d.s.flush(); a=d.s.read(1)
            if a and a[0]==ACK: break
            if a and a[0]==CAN: d.out("[!] CAN\n"); return False
            r+=1
            if r>20: d.out("[!] reintentos blk %d\n"%blk); return False
        off+=1024; blk=(blk+1)&0xff; sent+=1
        if sent%256==0 or off>=len(data):
            el=time.time()-t0; d.out("[*] %d/%d  %.1f KiB/s  %.0fs\n"%(sent,nb,off/el/1024 if el else 0,el))
    for _ in range(10):
        d.s.write(bytes([EOT])); d.s.flush()
        if (d.s.read(1) or b'')[:1]==bytes([ACK]): break
    return True

# ---------- carga del kernel por loadx ----------
# fast_baud=0 -> 115200 clasico (lento/fiable, ~6-8 min para 4 MB).
# fast_baud>0 -> intenta 'loadx <addr> <fast_baud>' (U-Boot ACEPTA el cambio de baud, verificado). OJO:
#   requiere un puente/adaptador que TRANSPORTE ese baud. El puente ESP32+CH340 actual NO pasa de 115200
#   (230400/460800/921600 fallan: la 'C' no vuelve), asi que cae a 115200. Con un FTDI/CP2102 3.3V directo
#   deberia funcionar. SIEMPRE vuelve a un 'u-boot #' confirmado (via sync_uboot) pase lo que pase.
def load_kernel(d, kernel, fast_baud=0):
    data=open(kernel,'rb').read()
    if len(data)!=KSIZE: d.out("[!] AVISO kernel=%d esperado=%d\n"%(len(data),KSIZE))
    nb=(len(data)+1023)//1024
    base=getattr(d,'base_baud',115200)
    if fast_baud and int(fast_baud)!=base:
        fb=int(fast_baud)
        d.out("[*] loadx 0x%08x %d (modo rapido)...\n"%(LOADADDR,fb))
        d.s.reset_input_buffer(); d.send('loadx 0x%08x %d'%(LOADADDR,fb))
        idx,pre=d.wait(['not supported','press ENTER','Switch baudrate'],6,echo=False)
        if b'not supported' in pre or b'Switch baudrate' not in pre:
            d.out("[!] U-Boot no acepta baud %d -> fallback 115200\n"%fb)
            sync_uboot(d); return load_kernel(d, kernel, 0)
        d.set_bridge_baud(fb)                      # subir puente + PC al baud alto
        got=False; t0=time.time()
        while time.time()-t0<6:
            d.s.write(b'\r'); d.s.flush(); time.sleep(0.25)
            if CRCCHR in (d.s.read(64) or b''): got=True; break
        if not got:
            d.out("[!] sin 'C' a %d (el puente no transporta ese baud) -> fallback 115200\n"%fb)
            for _ in range(3): d.s.write(b'\r'); d.s.flush(); time.sleep(0.1)
            d.s.write(bytes([CAN]*6)); d.s.flush(); time.sleep(0.4)
            d.set_bridge_baud(base)                # el 'loadx' fallido NO corrompe 0x80002000 (XMODEM no empezo)
            if not sync_uboot(d): d.out("[!] no recupere u-boot # tras fallo rapido\n"); return False
            return load_kernel(d, kernel, 0)
        d.out("[*] 'C' OK a %d. Transfiriendo %d bloques...\n"%(fb,nb))
        ok=_xmodem_send(d,data,nb)
        d.wait(['press ESC','Switch baudrate to %d'%base],5,echo=False)  # U-Boot pide ESC para volver
        d.set_bridge_baud(base)
        for _ in range(6): d.s.write(b'\x1b'); d.s.flush(); time.sleep(0.12)
        if not sync_uboot(d): d.out("[!] no volvi a u-boot # tras carga rapida\n"); return False
        if not ok:
            d.out("[!] transfer rapida fallo a media -> reintento 115200 (rescribe 0x80002000)\n")
            return load_kernel(d, kernel, 0)
        return True
    # --- 115200 clasico ---
    d.out("[*] loadx 0x%08x ; esperando 'C'...\n"%LOADADDR); d.send('loadx 0x%08x'%LOADADDR)
    t0=time.time(); got=False
    while time.time()-t0<60:
        c=d.s.read(1)
        if c and c[0]==CRCCHR: got=True; break
    if not got: d.out("[!] no llego 'C'\n"); return False
    d.out("[*] transfiriendo %d bloques (~6-8 min)...\n"%nb)
    ok=_xmodem_send(d,data,nb)
    d.wait('Total Size',5); d.out("\n")
    return ok

def boot_os(d, kernel, image=1, fast_baud=0):
    if not load_kernel(d, kernel, fast_baud): return False
    # CRITICO: confirmar prompt u-boot # ANTES de mw.b/go (si no, se pierden en un getc de espera)
    if not sync_uboot(d): d.out("[!] sin prompt u-boot # confirmado; NO mando go\n"); return False
    d.send('mw.b 0x%08x %02x 1'%(IMG_FLAG_ADDR,image)); d.wait('u-boot #',3,echo=False)
    d.send('md 0x%08x 4'%LOADADDR); d.wait('u-boot #',3)
    d.out("\n[*] go 0x%08x\n"%LOADADDR); d.send('go 0x%08x'%LOADADDR)
    idx,_=d.wait(['Freeing unused kernel memory','Kernel panic','VFS: Unable'],60)
    if idx!=0: d.out("\n[!] arranque no llego a shell\n"); return False
    d.wait('# ',10); d.out("\n[*] === SHELL ROOT ===\n")
    return True

# ---------- empujar y ejecutar scripts (esquiva el filtro de comandos largos del shell) ----------
def push_and_run_script(d, text, remote='/tmp/_run.sh', run_wait=12, end='DONE'):
    d.s.reset_input_buffer()
    d.send("cat > %s <<'XEOF'"%remote); time.sleep(0.3)
    for ln in text.splitlines():
        d.s.write((ln+'\n').encode()); d.s.flush(); time.sleep(0.02)
    d.send("XEOF"); d.wait('# ',3)
    d.out("[*] ejecutando %s en el router...\n"%remote)
    d.send("sh %s"%remote)
    idx,buf=d.wait([end,'# '], run_wait)
    return buf.decode('latin1','replace') if isinstance(buf,(bytes,bytearray)) else buf

# ---------- preparar rootfs (CRITICO antes de empujar scripts) ----------
# En arranque limpio la raiz es squashfs de SOLO LECTURA: hay que montar /tmp ramfs (y /proc, /sys,
# /dev/pts) ANTES de escribir ningun script en /tmp, si no 'cat > /tmp/x' falla (RO) y nada funciona.
# Se hace con comandos DIRECTOS cortos (no un script empujado, que necesitaria /tmp ya montado).
def prep_rootfs(d):
    d.out("[*] preparando rootfs: /tmp ramfs, /proc, /sys, /dev/pts, modulos base...\n")
    cmds=[
        "mount | grep -q ' /tmp ' || mount -t ramfs ramfs /tmp",
        "[ -d /tmp/etc ] || cp -a /usr/etc /tmp",
        "mkdir -p /tmp/var/run /tmp/var/lock /tmp/var/log /dev/pts",
        "mount -t devpts devpts /dev/pts 2>/dev/null",
        "mount | grep -q ' /proc ' || mount -t proc proc /proc",
        "mount | grep -q ' /sys ' || mount -t sysfs sysfs /sys",
        "insmod /lib/modules/module_sel.ko 2>/dev/null",
        "insmod /lib/modules/usbhost/usbledctl.ko 2>/dev/null",
        "insmod /lib/modules/tcledctrl.ko 2>/dev/null",
        "insmod /lib/modules/tccicmd.ko 2>/dev/null",
        "insmod /lib/modules/raeth.ko 2>/dev/null",
    ]
    for c in cmds:
        d.send(c); d.wait('# ', 8, echo=False)
    d.send("echo PREP_$(mount | grep -c ' /tmp ')"); d.wait('# ', 4)
    d.out("[*] rootfs listo.\n"); return True

# ---------- gestion por LAN (SSH por DEFECTO; telnet opcional) ----------
# Se aplica DESPUES del perfil: si el perfil hizo bridge, la IP de gestion va en br0 (eth0 ya no
# tiene IP propia); si no, va en eth0. Los daemons escuchan en todas las interfaces.
# SSH = dropbear moderno estatico (profiles/ssh-lan/files/dropbearmulti, MIPS BE 32-bit time_t); el
# dropbear del firmware (2014.66) SEGFAULTA. El binario y la clave se bajan del host por http.
def setup_mgmt_script(mgmt, mgmt_ip, mask, gw, telnet_port=23, ssh_port=2222,
                      host_ip='192.168.1.69', http_port=8080):
    base='http://%s:%d'%(host_ip,int(http_port))
    L=['#!/bin/sh','echo MGMT_START',
       "if brctl show 2>/dev/null | grep -q br0; then IF=br0; else IF=eth0; fi",
       'echo IFACE=$IF',
       'ifconfig $IF %s netmask %s up'%(mgmt_ip,mask)]
    if gw: L.append('route add default gw %s 2>/dev/null'%gw)
    if mgmt=='ssh':
        L+=['echo MGMT_SSH',
            # el firmware NO trae usuario 'root' en /etc/passwd (superusuario=admin); dropbear
            # rechaza el login como 'nonexistent user'. Creamos root (uid 0, home /tmp/root) en
            # /etc/passwd (=/tmp/etc/passwd, en ramfs escribible). Su ~/.ssh/authorized_keys = la clave.
            "grep -q '^root:' /etc/passwd || echo 'root:x:0:0:root:/tmp/root:/bin/sh' >> /etc/passwd",
            "[ -f /etc/shadow ] && { grep -q '^root:' /etc/shadow || echo 'root::0:0:99999:7:::' >> /etc/shadow; }",
            'mkdir -p /tmp/root/.ssh','chmod 700 /tmp/root /tmp/root/.ssh',
            # wget CON REINTENTO + verificacion de tamano: el http del PC puede tardar en estar
            # disponible/alcanzable (o el firewall 8080). Si tras 5 intentos el fichero sigue vacio,
            # se avisa RUIDOSAMENTE y NO se arranca dropbear sobre un binario de 0 bytes (SSH roto mudo).
            'i=0; while [ ! -s /tmp/dropbearmulti ] && [ $i -lt 5 ]; do wget -q -O /tmp/dropbearmulti %s/dropbearmulti; i=$((i+1)); [ -s /tmp/dropbearmulti ] || sleep 2; done'%base,
            'i=0; while [ ! -s /tmp/root/.ssh/authorized_keys ] && [ $i -lt 5 ]; do wget -q -O /tmp/root/.ssh/authorized_keys %s/authorized_keys.pub; i=$((i+1)); [ -s /tmp/root/.ssh/authorized_keys ] || sleep 2; done'%base,
            'chmod +x /tmp/dropbearmulti; chmod 600 /tmp/root/.ssh/authorized_keys',
            'if [ ! -s /tmp/dropbearmulti ] || [ ! -s /tmp/root/.ssh/authorized_keys ]; then echo "ERR_MGMT: wget vacio desde %s -> abre el http del PC (sudo ufw allow %d/tcp) y reintenta; NO arranco dropbear"; echo DONE; exit 0; fi'%(base,int(http_port)),
            '[ -s /tmp/db_ed25519 ] || /tmp/dropbearmulti dropbearkey -t ed25519 -f /tmp/db_ed25519 >/dev/null 2>&1',
            'killall dropbearmulti 2>/dev/null; sleep 1',
            '/tmp/dropbearmulti dropbear -p %d -r /tmp/db_ed25519 -E -P /tmp/dropbear.pid 2>/tmp/dropbear.log &'%int(ssh_port),
            'sleep 2','echo DONE','ifconfig $IF | head -2','netstat -lnt | grep :%d'%int(ssh_port)]
    elif mgmt=='telnet':
        L+=['echo MGMT_TELNET','killall utelnetd 2>/dev/null',
            '/usr/bin/utelnetd -p %d -l /bin/sh -d'%int(telnet_port),'sleep 1',
            'echo DONE','ifconfig $IF | head -2','netstat -lnt | grep :%d'%int(telnet_port)]
    else:
        L+=['echo MGMT_NONE','echo DONE','ifconfig $IF | head -2']
    return '\n'.join(L)+'\n'

# Sirve profiles/ssh-lan/files por http (para que el router baje dropbearmulti + la clave).
# Bind a 0.0.0.0 (todas las interfaces) para no depender de que host_ip este asignada aun; y
# ESPERA a que el server responda de verdad antes de devolver (si no, el wget del router podria
# salir antes de que el http enlace, y bajar 0 bytes). Devuelve (proc, ok).
def serve_ssh_files(host_ip, http_port):
    fdir=os.path.abspath(os.path.join(HERE,'..','profiles','ssh-lan','files'))
    import shutil
    pub=os.path.abspath(os.path.join(HERE,'..','config','ssh','id_router.pub'))
    if os.path.exists(pub): shutil.copy(pub, os.path.join(fdir,'authorized_keys.pub'))
    p=subprocess.Popen([sys.executable,'-m','http.server',str(http_port),'--bind','0.0.0.0'],
                       cwd=fdir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import urllib.request
    ok=False
    for _ in range(20):   # hasta ~5s esperando a que sirva
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d/dropbearmulti'%int(http_port),timeout=1) as r:
                if r.status==200: ok=True; break
        except Exception: time.sleep(0.25)
    return p, ok

# ---------- perfiles ----------
def apply_profile(d, name, cfg=None):
    pdir=os.path.abspath(os.path.join(HERE,'..','profiles',name))
    if not os.path.isdir(pdir): d.out("[!] perfil no existe: %s\n"%pdir); return False
    host=os.path.join(pdir,'host.sh'); dev=os.path.join(pdir,'device.sh')
    if os.path.exists(host) and os.path.getsize(host)>0:
        d.out("[*] host.sh (en tu PC)...\n")
        env=dict(os.environ, PROFILE_DIR=pdir, DEV=d.device)
        subprocess.Popen(['bash',host], env=env); time.sleep(1.5)
    if os.path.exists(dev):
        d.out("[*] device.sh (en el router, via heredoc)...\n")
        text=open(dev).read()
        if cfg is not None:                 # inyecta SSID/clave/canal... desde config/local.conf
            text=conf_prelude(cfg)+text
        d.out(push_and_run_script(d, text, '/tmp/profile.sh', run_wait=30))
    return True

# ---------- gestion por LAN (reutilizable: flujo normal y --only-mgmt) ----------
def run_mgmt(d, a):
    d.out("[*] gestion por LAN: %s (tras el perfil, sobre br0/eth0)...\n"%a.mgmt)
    httpd=None
    if a.mgmt=='ssh':
        ensure_ssh_key()                                   # clon nuevo: genera config/ssh/id_router si falta
        httpd,ok=serve_ssh_files(a.host_ip, a.http_port)   # el router baja dropbearmulti+clave por http
        if ok: d.out("[*] http del PC sirviendo en :%d (dropbearmulti+clave).\n"%a.http_port)
        else:  d.out("[!] AVISO: el http del PC (:%d) NO responde; el router reintentara el wget.\n"%a.http_port)
    scr=setup_mgmt_script(a.mgmt, a.mgmt_ip, a.mgmt_mask, a.mgmt_gw,
                          a.telnet_port, a.ssh_port, a.host_ip, a.http_port)
    out=push_and_run_script(d, scr, '/tmp/mgmt.sh', run_wait=40)
    d.out(out)
    if httpd: httpd.terminate()
    rc=0
    if a.mgmt=='ssh' and 'ERR_MGMT' in out:
        d.out("\n[!] SSH NO montado: el router no pudo bajar dropbearmulti/clave del http del PC.\n")
        d.out("[!] Abre el puerto: sudo ufw allow %d/tcp (y comprueba que el PC tiene IP %s).\n"%(a.http_port,a.host_ip))
        d.out("[!] Luego REINTENTA SOLO la gestion (sin power-cycle ni recargar kernel):\n")
        d.out("[!]   python3 tools/router.py %s --only-mgmt\n"%a.device)
        rc=5
    elif a.mgmt=='ssh':
        d.out("\n[*] gestion CIFRADA por LAN: ssh -i config/ssh/id_router -p %d root@%s\n"%(a.ssh_port,a.mgmt_ip))
        d.out("[*] (requiere el http del PC abierto: sudo ufw allow %d/tcp, y el cable en un puerto LAN)\n"%a.http_port)
    elif a.mgmt=='telnet':
        d.out("\n[*] gestion SIN CIFRAR por LAN: telnet %s %d -> shell root (solo LAN de confianza)\n"%(a.mgmt_ip,a.telnet_port))
    return rc

def main():
    cfg=load_conf()   # config/local.conf > ap.conf.example > CONF_DEFAULTS (portable en clon nuevo)
    ap=argparse.ArgumentParser()
    ap.add_argument('device', nargs='?', default=cfg.get('SERIAL_DEV','/dev/ttyUSB0'),
                    help='puerto serie (por defecto SERIAL_DEV de config/local.conf: %s)'%cfg.get('SERIAL_DEV','/dev/ttyUSB0'))
    ap.add_argument('--stage', choices=['hal','uboot','os-raw','os-base','os-config'], default='os-raw')
    ap.add_argument('--profile', default=None)
    ap.add_argument('--reset', choices=['none','watchdog','uboot-re'], default='none')
    ap.add_argument('--kernel', default=os.path.join(HERE,'..','uboot_re','kernel_patched.bin'))
    ap.add_argument('--image', type=int, default=1)
    ap.add_argument('--log', default=None)
    ap.add_argument('--interrupt-timeout', type=float, default=120)
    ap.add_argument('--baud', type=int, default=115200, help='baud de la consola serie (normalmente 115200)')
    ap.add_argument('--fast-baud', type=int, default=0, dest='fast_baud',
                    help='baud alto para la transferencia loadx (0=off). U-Boot lo acepta, pero el puente '
                         'ESP32+CH340 NO pasa de 115200 (cae a 115200). Util con un FTDI/CP2102 3.3V directo.')
    # os-base (gestion por LAN) — defaults desde config/local.conf:
    ap.add_argument('--mgmt-ip', default=cfg['MGMT_IP'], help='IP de gestion en br0/eth0 (FUERA del pool DHCP)')
    ap.add_argument('--mgmt-mask', default=cfg['MGMT_MASK'])
    ap.add_argument('--mgmt-gw', default=cfg['MGMT_GW'], help="gw para internet del equipo ('' para omitir)")
    ap.add_argument('--mgmt', choices=['ssh','telnet','none'], default='ssh',
                    help='shell de gestion por LAN. DEFECTO=ssh (cifrado). telnet=sin cifrar.')
    ap.add_argument('--telnet', action='store_true', help='atajo de --mgmt telnet (shell sin cifrar)')
    ap.add_argument('--telnet-port', type=int, default=int(cfg['TELNET_PORT']), help='puerto de utelnetd (si --mgmt telnet)')
    ap.add_argument('--ssh-port', type=int, default=2222, help='puerto de dropbear (si --mgmt ssh)')
    ap.add_argument('--host-ip', default=None, help='IP del PC que sirve dropbearmulti+clave por http '
                    '(por defecto se AUTODETECTA hacia el gateway; portable en cualquier PC)')
    ap.add_argument('--http-port', type=int, default=8080, help='puerto http del PC')
    ap.add_argument('--with-base', action='store_true',
                    help='(obsoleto/no-op: os-config ya monta prep_rootfs+gestion siempre)')
    ap.add_argument('--only-mgmt', action='store_true', dest='only_mgmt',
                    help='NO arranca ni carga kernel: sobre el shell root YA vivo, repite SOLO la gestion '
                         '(IP br0/eth0 + ssh/telnet). Util si el wget del http fallo (abre el 8080 y reintenta).')
    ap.add_argument('--check', action='store_true',
                    help='verifica los REQUISITOS del PC (serie, pyserial, ufw %d, IP, ficheros) y sale. '
                         'No toca el router. Con --fix ademas los arregla con sudo.'%8080)
    ap.add_argument('--fix', action='store_true',
                    help='con --check: ARREGLA con sudo lo que falte (ufw allow, grupo dialout, etc).')
    ap.add_argument('--setup', action='store_true',
                    help='TODO EN UNO: check+fix del PC (sudo) y luego carga el perfil por defecto '
                         '(os-config). Equivale a: --check --fix  +  --stage os-config --profile ap-extender. '
                         'Las etapas manuales siguen disponibles por separado.')
    a=ap.parse_args()
    if a.telnet: a.mgmt='telnet'   # el atajo gana
    if a.host_ip is None:          # autodetectar la IP del PC hacia el gateway (portable)
        a.host_ip=detect_host_ip(a.mgmt_gw)

    def run_preflight(fix):
        pf=os.path.join(HERE,'preflight.sh')
        cmd=['bash',pf,'--dev',a.device,'--http-port',str(a.http_port),'--host-ip',a.host_ip]
        if fix: cmd.append('--fix')
        return subprocess.call(cmd)

    if a.check:   # preflight del HOST (no abre el puerto serie; no toca el router) y SALE
        return run_preflight(a.fix)

    if a.setup:   # un solo comando: check+fix y, si todo OK, continuar a la carga por defecto
        sys.stderr.write("[*] --setup: comprobando y arreglando requisitos del PC (sudo si hace falta)...\n")
        pf_rc=run_preflight(True)
        if pf_rc!=0:
            sys.stderr.write("[!] el preflight reporto fallos (rc=%d). Corrigelos y reintenta "
                             "'python3 tools/router.py --setup'.\n"%pf_rc)
            return pf_rc
        if a.stage=='os-raw': a.stage='os-config'     # --setup implica os-config (perfil completo)
        if not a.profile: a.profile='ap-extender'      # perfil por defecto (sobrescribible con --profile)
        sys.stderr.write("[*] --setup: requisitos OK -> cargando stage=%s profile=%s\n"%(a.stage,a.profile))

    d=Dev(a.device, a.log, a.baud)
    rc=0
    try:
        if a.only_mgmt:
            # sobre el shell root YA vivo: confirmar '# ', asegurar /tmp, y repetir SOLO la gestion.
            d.s.reset_input_buffer(); d.send('')
            if d.wait('# ',4,echo=False)[0]!=0:
                d.out("[!] no veo el shell root '# ' en la serie (¿el router esta en Linux arrancado?).\n"); return 2
            d.send("mount | grep -q ' /tmp ' || mount -t ramfs ramfs /tmp"); d.wait('# ',6,echo=False)
            rc=run_mgmt(d, a)
            d.out("\n[*] hecho (solo gestion).\n"); return rc

        if a.reset!='none':
            do_reset(d, a.reset)
            # tras reset, hay que recoger el autoboot
            if a.stage in ('hal',):
                if interrupt_autoboot(d,a.interrupt_timeout)!='ZHAL>': return 2
            else:
                if not to_uboot(d,a.interrupt_timeout): return 2

        if a.stage=='hal':
            if a.reset=='none' and not to_hal(d,a.interrupt_timeout): rc=2
            else: d.out("\n[*] etapa HAL (ZHAL>) lista.\n")
        elif a.stage=='uboot':
            if not to_uboot(d,a.interrupt_timeout): rc=2
            else: d.out("\n[*] etapa U-Boot (u-boot #) lista.\n")
        elif a.stage in ('os-raw','os-base','os-config'):
            if not to_uboot(d,a.interrupt_timeout): return 2
            if not boot_os(d,a.kernel,a.image,a.fast_baud): return 3
            # 1) preparar rootfs (/tmp rw, /proc, modulos) ANTES de empujar nada
            if a.stage in ('os-base','os-config'):
                prep_rootfs(d)
            # 2) aplicar el perfil (p.ej. ap-extender: bridge+WiFi) ANTES de la gestion
            if a.stage=='os-config':
                if not a.profile: d.out("[!] --stage os-config requiere --profile\n"); rc=4
                else: apply_profile(d,a.profile,cfg)
            # 3) gestion por LAN (SSH de serie; telnet opcional) DESPUES del perfil -> IP en br0/eth0
            if a.stage in ('os-base','os-config') and rc==0:
                rc=run_mgmt(d, a)
        d.out("\n[*] hecho. Conecta tu terminal si quieres: picocom -b 115200 %s\n"%a.device)
    finally:
        d.close()
    return rc

sys.exit(main())
