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
  watchdog   NO funciona con init=/bin/sh (docs/07 §3): lanza router.py y corta la corriente a mano
  uboot-re   si estas en u-boot #, ejecuta 're'

Ejemplos:
  python3 router.py /dev/ttyUSB0 --stage uboot
  python3 router.py /dev/ttyUSB0 --stage os-raw
  python3 router.py /dev/ttyUSB0 --stage os-config --profile ap-extender   # y dar corriente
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
FILES_DIR=os.path.join(ROOT,'profiles','ssh-lan','files')   # served over http to the router (binaries)

# pyserial puede no estar instalado: en Debian/Ubuntu/Fedora recientes PEP 668 bloquea 'pip install'
# global. Si no esta en el sistema, usamos la copia EMPAQUETADA en tools/vendor/ (pyserial es Python
# puro): funciona tras 'git clone' con CERO instalacion, sin pip, sin venv y sin red.
try:
    import serial  # noqa: F401  (del sistema si existe)
except ImportError:
    sys.path.insert(0, os.path.join(HERE,'vendor'))   # usa tools/vendor/serial

# Valores por defecto embebidos: garantizan que el flujo funcione en un clon NUEVO aunque
# no haya config/local.conf (gitignored) ni ap.conf.example. local.conf > ap.conf.example > esto.
CONF_DEFAULTS={
    'WIFI_SSID':'MiAP','WIFI_PSK':'CHANGEME-set-your-own-key','WIFI_AUTH':'WPA2PSK',
    'WIFI_ENCRYPT':'AES','WIFI_COUNTRY':'ES','WIFI_COUNTRYREGION':'1',
    'WIFI_CHANNEL':'11','WIFI_HT_BW':'1','WIFI_HT_EXTCHA':'0','WIFI_HT_GI':'1',
    'WIFI_HT_MCS':'33','WIFI_BSSCOEX':'0','WIFI_WMM':'1','WIFI_TXBURST':'1',
    'WIFI_TXPOWER':'100','WIFI_HIDESSID':'0','WIFI_WPS':'0',
    'WIFI_REKEY':'3600','WIFI_ACL_POLICY':'0','WIFI_ACL_LIST':'',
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
                v=v.strip()
                if v[:1] in ('"',"'") and v.find(v[0],1)>0:
                    v=v[1:v.find(v[0],1)]           # entrecomillado: un '#' dentro es parte del valor
                else: v=v.split('#',1)[0].strip()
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
            sys.stderr.write("[*] created config/local.conf from ap.conf.example "
                             "(review it: SSID, WiFi key, management IP)\n")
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
    sys.stderr.write("[*] no SSH key in config/ssh/: generating id_router (ed25519)...\n")
    try:
        r=subprocess.call(['ssh-keygen','-t','ed25519','-N','','-f',SSH_KEY,'-C','router-mitrastar'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except OSError:
        r=1
    return r==0 and os.path.exists(pub)

SSH_CFG_BEGIN='# >>> mitrastar-ap-unlock (auto-managed) >>>'
SSH_CFG_END='# <<< mitrastar-ap-unlock (auto-managed) <<<'

def install_ssh_config(mgmt_ip, ssh_port, key):
    # Writes a managed block in ~/.ssh/config so that a bare `ssh root@<MGMT_IP>` just works:
    # it pins Port, User root, and ONLY the auto-generated key (IdentitiesOnly yes), and skips
    # known_hosts (the router regenerates its host key every cold boot). Idempotent (markers).
    path=os.path.join(os.path.expanduser('~'), '.ssh', 'config')
    block=('%s\nHost %s\n    HostName %s\n    User root\n    Port %d\n'
           '    IdentityFile %s\n    IdentitiesOnly yes\n'
           '    StrictHostKeyChecking no\n    UserKnownHostsFile %s\n%s\n'
           %(SSH_CFG_BEGIN, mgmt_ip, mgmt_ip, int(ssh_port), key, os.devnull, SSH_CFG_END))
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        old=open(path).read() if os.path.exists(path) else ''
        import re as _re
        old=_re.sub(_re.escape(SSH_CFG_BEGIN)+r'.*?'+_re.escape(SSH_CFG_END)+r'\n?', '', old, flags=_re.S)
        new=(old.rstrip()+'\n\n' if old.strip() else '')+block
        open(path,'w').write(new)
        try: os.chmod(path,0o600)
        except OSError: pass
        return path
    except OSError:
        return None

def _shq(v):
    # entrecomillado seguro para shell POSIX: 'valor' con escape de comillas simples
    return "'"+str(v).replace("'", "'\\''")+"'"

def conf_prelude(cfg):
    # bloque de asignaciones que router.py antepone al device.sh del perfil, para que la
    # config (SSID/clave/canal/...) salga de config/local.conf y NO de valores hardcodeados.
    keys=['WIFI_SSID','WIFI_PSK','WIFI_AUTH','WIFI_ENCRYPT','WIFI_COUNTRY','WIFI_COUNTRYREGION',
          'WIFI_CHANNEL','WIFI_HT_BW','WIFI_HT_EXTCHA','WIFI_HT_GI','WIFI_HT_MCS','WIFI_BSSCOEX',
          'WIFI_WMM','WIFI_TXBURST','WIFI_TXPOWER','WIFI_HIDESSID','WIFI_WPS',
          'WIFI_REKEY','WIFI_ACL_POLICY','WIFI_ACL_LIST']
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
        d.out("\n[*] reset via watchdog (from the OS)...\n")
        d.send("(exec 3>/dev/watchdog; sleep 300) & echo WD_ARMED"); time.sleep(1)
    # tras el reset esperaremos el autoboot en ensure_stage

# ---------- navegacion de etapas ----------
def interrupt_autoboot(d, timeout):
    d.out("[*] waiting for/stopping autoboot (POWER ON or wait for the reset)...\n")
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
    d.out("[!] ATGU did not reach u-boot #\n"); return False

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
            if r>20: d.out("[!] retries on blk %d\n"%blk); return False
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
        d.out("[*] loadx 0x%08x %d (fast mode)...\n"%(LOADADDR,fb))
        d.s.reset_input_buffer(); d.send('loadx 0x%08x %d'%(LOADADDR,fb))
        idx,pre=d.wait(['not supported','press ENTER','Switch baudrate'],6,echo=False)
        if b'not supported' in pre or b'Switch baudrate' not in pre:
            d.out("[!] U-Boot does not accept baud %d -> fallback 115200\n"%fb)
            sync_uboot(d); return load_kernel(d, kernel, 0)
        d.set_bridge_baud(fb)                      # subir puente + PC al baud alto
        got=False; t0=time.time()
        while time.time()-t0<6:
            d.s.write(b'\r'); d.s.flush(); time.sleep(0.25)
            if CRCCHR in (d.s.read(64) or b''): got=True; break
        if not got:
            d.out("[!] no 'C' at %d (the bridge does not carry that baud) -> fallback 115200\n"%fb)
            for _ in range(3): d.s.write(b'\r'); d.s.flush(); time.sleep(0.1)
            d.s.write(bytes([CAN]*6)); d.s.flush(); time.sleep(0.4)
            d.set_bridge_baud(base)                # el 'loadx' fallido NO corrompe 0x80002000 (XMODEM no empezo)
            if not sync_uboot(d): d.out("[!] no recupere u-boot # tras fallo rapido\n"); return False
            return load_kernel(d, kernel, 0)
        d.out("[*] 'C' OK at %d. Sending %d blocks...\n"%(fb,nb))
        ok=_xmodem_send(d,data,nb)
        d.wait(['press ESC','Switch baudrate to %d'%base],5,echo=False)  # U-Boot pide ESC para volver
        d.set_bridge_baud(base)
        for _ in range(6): d.s.write(b'\x1b'); d.s.flush(); time.sleep(0.12)
        if not sync_uboot(d): d.out("[!] did not return to u-boot # after fast load\n"); return False
        if not ok:
            d.out("[!] fast transfer failed midway -> retry at 115200 (rewrites 0x80002000)\n")
            return load_kernel(d, kernel, 0)
        return True
    # --- 115200 clasico ---
    d.out("[*] loadx 0x%08x ; waiting for 'C'...\n"%LOADADDR); d.send('loadx 0x%08x'%LOADADDR)
    t0=time.time(); got=False
    while time.time()-t0<60:
        c=d.s.read(1)
        if c and c[0]==CRCCHR: got=True; break
    if not got: d.out("[!] 'C' never arrived\n"); return False
    d.out("[*] sending %d blocks (~6-8 min)...\n"%nb)
    ok=_xmodem_send(d,data,nb)
    d.wait('Total Size',5); d.out("\n")
    return ok

def boot_os(d, kernel, image=1, fast_baud=0):
    if not load_kernel(d, kernel, fast_baud): return False
    # CRITICO: confirmar prompt u-boot # ANTES de mw.b/go (si no, se pierden en un getc de espera)
    if not sync_uboot(d): d.out("[!] no confirmed u-boot # prompt; NOT sending go\n"); return False
    d.send('mw.b 0x%08x %02x 1'%(IMG_FLAG_ADDR,image)); d.wait('u-boot #',3,echo=False)
    d.send('md 0x%08x 4'%LOADADDR); d.wait('u-boot #',3)
    d.out("\n[*] go 0x%08x\n"%LOADADDR); d.send('go 0x%08x'%LOADADDR)
    idx,_=d.wait(['Freeing unused kernel memory','Kernel panic','VFS: Unable'],60)
    if idx!=0: d.out("\n[!] boot did not reach a shell\n"); return False
    d.wait('# ',10); d.out("\n[*] === SHELL ROOT ===\n")
    return True

# ---------- empujar y ejecutar scripts (sorteando el filtro de comandos largos del shell) ----------
def _sh_sq(chunk):
    # entrecomillado seguro: 'texto' con las comillas simples escapadas como '\''
    return "'"+chunk.replace("'", "'\\''")+"'"

# El shell/consola del firmware RECHAZA toda linea de ENTRADA de mas de ~128 car. con
# 'Command "..." is forbidden!' (incluso dentro de un heredoc). Por eso NO se puede teclear un
# script con lineas largas. Solucion que NO depende de red (sirve en arranque EN FRIO, antes de
# que exista el bridge/IP): escribir el fichero por el serie en TROZOS CORTOS con
# `printf %s '<=CH car.>' >> fichero`, con los saltos de linea explicitos. Cada linea tecleada
# queda muy por debajo del limite, asi que el filtro nunca la ve. Reconstruye los bytes EXACTOS.
def push_and_run_script(d, text, remote='/tmp/_run.sh', run_wait=12):
    BUDGET=115                                    # max chars of any typed line (filtro ~128, margen)
    overhead=len("printf %s ")+len(" >> ")+len(remote)
    d.s.reset_input_buffer()
    d.send(": > %s"%remote); d.wait('# ',4,echo=False)   # crear/truncar el fichero
    for ln in text.split('\n'):
        i=0; n=len(ln)
        while i < n:
            # crecer el trozo mientras el comando resultante quepa en BUDGET (cuenta el escapado)
            j=i
            while j < n and overhead+len(_sh_sq(ln[i:j+1])) <= BUDGET: j+=1
            if j==i: j=i+1                          # al menos 1 char (p.ej. una comilla escapada)
            piece=ln[i:j]; i=j
            d.s.write(("printf %%s %s >> %s\n"%(_sh_sq(piece), remote)).encode()); d.s.flush(); time.sleep(0.03)
        d.s.write(("printf '\\n' >> %s\n"%remote).encode()); d.s.flush(); time.sleep(0.02)
    # El eco del envio llega con retraso y esta lleno de '# ': NO sirve esperar al prompt (se daba por
    # terminado un script que aun no habia empezado). Se usan marcas unicas que calcula el router: el
    # eco de la orden muestra $((...)), y solo su EJECUCION imprime el numero.
    n=random.randint(10000,99999)
    d.send('echo PUSHED_$((%d+1))'%n)
    if d.wait('PUSHED_%d'%(n+1),60,echo=False)[0]!=0:
        d.out("[!] the router did not confirm receiving %s\n"%remote); return ''
    d.out("[*] running %s on the router...\n"%remote)
    d.send("sh %s; echo FINISHED_$((%d+2))"%(remote,n))
    idx,buf=d.wait('FINISHED_%d'%(n+2), run_wait)
    if idx!=0: d.out("\n[!] %s did not finish within %ds\n"%(remote,run_wait))
    return buf.decode('latin1','replace') if isinstance(buf,(bytes,bytearray)) else buf

# ---------- preparar rootfs (CRITICO antes de empujar scripts) ----------
# En arranque limpio la raiz es squashfs de SOLO LECTURA: hay que montar /tmp ramfs (y /proc, /sys,
# /dev/pts) ANTES de escribir ningun script en /tmp, si no 'cat > /tmp/x' falla (RO) y nada funciona.
# Se hace con comandos DIRECTOS cortos (no un script empujado, que necesitaria /tmp ya montado).
def prep_rootfs(d):
    d.out("[*] preparing rootfs: /tmp ramfs, /proc, /sys, /dev/pts, base modules...\n")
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
    d.out("[*] rootfs ready.\n"); return True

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
            'if [ ! -s /tmp/dropbearmulti ] || [ ! -s /tmp/root/.ssh/authorized_keys ]; then echo "ERR_MGMT: empty wget from %s -> open the PC http port on its firewall and retry; dropbear NOT started"; echo DONE; exit 0; fi'%base,
            '[ -s /tmp/db_ed25519 ] || /tmp/dropbearmulti dropbearkey -t ed25519 -f /tmp/db_ed25519 >/dev/null 2>&1',
            'killall dropbearmulti 2>/dev/null; sleep 1',
            # -s: desactiva el login por contrasena -> SOLO clave publica (endurecido)
            '/tmp/dropbearmulti dropbear -s -p %d -r /tmp/db_ed25519 -E -P /tmp/dropbear.pid 2>/tmp/dropbear.log &'%int(ssh_port),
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
    fdir=FILES_DIR
    import shutil
    pub=SSH_KEY+'.pub'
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
    if not os.path.isdir(pdir): d.out("[!] profile does not exist: %s\n"%pdir); return False
    host=os.path.join(pdir,'host.sh'); dev=os.path.join(pdir,'device.sh')
    if os.path.exists(host) and os.path.getsize(host)>0:
        d.out("[*] host.sh (on your PC)...\n")
        env=dict(os.environ, PROFILE_DIR=pdir, DEV=d.device)
        try: subprocess.Popen(['bash',host], env=env); time.sleep(1.5)
        except OSError: d.out("[!] could not run host.sh (no 'bash'? on Windows use WSL/Git Bash)\n")
    if os.path.exists(dev):
        d.out("[*] device.sh (pushed to the router over serial, in short chunks)...\n")
        text=open(dev).read()
        if cfg is not None:                 # inject SSID/key/channel... from config/local.conf
            text=conf_prelude(cfg)+text
        push_and_run_script(d, text, '/tmp/profile.sh', run_wait=90)
    return True

# ---------- gestion por LAN (reutilizable: flujo normal y --only-mgmt) ----------
# El script de gestion se EMPUJA por serie (push_and_run_script, sin red). El http del PC solo sirve
# para que el ROUTER baje los BINARIOS (dropbearmulti + clave) por wget, ya DENTRO del script, DESPUES
# de que este asigne la IP -> por eso el http basta con arrancarlo aqui.
def run_mgmt(d, a):
    d.out("[*] LAN management: %s (after the profile, on br0/eth0)...\n"%a.mgmt)
    httpd=None
    if a.mgmt=='ssh':
        ensure_ssh_key()                                   # fresh clone: generate config/ssh/id_router if missing
        httpd,ok=serve_ssh_files(a.host_ip, a.http_port)   # the router fetches dropbearmulti+key over http
        if ok: d.out("[*] PC http serving on :%d (dropbearmulti+key).\n"%a.http_port)
        else:  d.out("[!] WARNING: PC http (:%d) not responding; the router will retry the wget.\n"%a.http_port)
    scr=setup_mgmt_script(a.mgmt, a.mgmt_ip, a.mgmt_mask, a.mgmt_gw,
                          a.telnet_port, a.ssh_port, a.host_ip, a.http_port)
    out=push_and_run_script(d, scr, '/tmp/mgmt.sh', run_wait=120)
    if httpd: httpd.terminate()
    rc=0
    fwname, fwcmd = host_firewall(a.http_port)
    fwtip = fwcmd if fwcmd else "open port %d on your firewall"%a.http_port
    if a.mgmt=='ssh' and 'ERR_MGMT' in out:
        d.out("\n[!] SSH NOT started: the router could not fetch dropbearmulti/key from the PC http.\n")
        d.out("[!] Open the port on this host's firewall (%s):\n[!]   %s\n"%(fwname,fwtip))
        d.out("[!] (also check the PC has IP %s). Then RETRY only the management (no kernel reload):\n"%a.host_ip)
        d.out("[!]   python3 tools/router.py %s --only-mgmt\n"%a.device)
        rc=5
    elif a.mgmt=='ssh' and not any(':%d '%a.ssh_port in l and 'LISTEN' in l for l in out.splitlines()):
        d.out("\n[!] SSH is NOT listening on port %d. Retry only the management (no kernel reload):\n"%a.ssh_port)
        d.out("[!]   python3 tools/router.py %s --only-mgmt\n"%a.device)
        rc=5
    elif a.mgmt=='ssh':
        d.out("\n[*] ENCRYPTED LAN management is UP.\n")
        cfgp=install_ssh_config(a.mgmt_ip, a.ssh_port, SSH_KEY)
        if cfgp:
            d.out("[*] wrote a ~/.ssh/config entry -> you can now just:  ssh root@%s\n"%a.mgmt_ip)
        d.out("[*] or:  python3 tools/router.py --connect\n")
        d.out("[*] (full form: ssh -i config/ssh/id_router -p %d root@%s)\n"%(a.ssh_port,a.mgmt_ip))
    elif a.mgmt=='telnet':
        d.out("\n[*] UNENCRYPTED LAN management: telnet %s %d -> root shell (trusted LAN only)\n"%(a.mgmt_ip,a.telnet_port))
    return rc

# ---------- host preflight (cross-platform: Linux / Windows / macOS), messages in English ----------
def _which(prog):
    import shutil; return shutil.which(prog) is not None

def _run_out(cmd):
    try: return subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode('utf-8','replace')
    except Exception: return None

def _run(cmd):
    # returns (rc, stdout_str); rc=127 if the program is missing
    try:
        p=subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return p.returncode, (p.stdout or b'').decode('utf-8','replace')
    except OSError: return 127,''

def host_firewall(http_port):
    # Detects the host firewall and returns (name, allow_cmd) with the RIGHT command to open the
    # http port on THIS system. firewalld (Fedora/RHEL), ufw (Debian/Ubuntu), Windows, or none.
    import platform
    osn=platform.system()
    if osn=='Windows':
        return ('windows',
                'netsh advfirewall firewall add rule name="router-http" dir=in action=allow protocol=TCP localport=%d'%http_port)
    if osn=='Linux':
        if _which('firewall-cmd'): return ('firewalld', 'sudo firewall-cmd --add-port=%d/tcp'%http_port)
        if _which('ufw'):          return ('ufw',       'sudo ufw allow %d/tcp'%http_port)
        if _which('nft'):          return ('nftables',  'sudo nft add rule inet filter input tcp dport %d accept'%http_port)
        return ('none', None)
    return ('none', None)   # macOS: firewall off by default for incoming on these ports

def _port_free(port):
    import socket
    s=socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('0.0.0.0', int(port))); return True
    except OSError: return False
    finally: s.close()

def _serial_ok(dev):
    # True if the serial port can be opened right now (works on POSIX and on Windows COM ports).
    try: import serial
    except ImportError: return None
    try:
        s=serial.Serial(); s.port=dev; s.baudrate=115200; s.timeout=0.2
        s.dtr=False; s.rts=False; s.open(); s.close(); return True
    except Exception: return False

def preflight(a, fix):
    # Check (and with fix, repair where possible) the HOST requirements. Never touches the router.
    import platform
    osname=platform.system()   # 'Linux' | 'Windows' | 'Darwin'
    cnt={'ok':0,'warn':0,'fail':0}
    def ok(m):   cnt['ok']+=1;   print("  [ OK ] "+m)
    def wr(m):   cnt['warn']+=1; print("  [WARN] "+m)
    def bad(m):  cnt['fail']+=1; print("  [FAIL] "+m)
    def hint(m): print("         fix: "+m)
    def dofix(cmd):
        print("  >> "+' '.join(cmd))
        try: return subprocess.call(cmd)==0
        except OSError: return False

    print("== host preflight == os=%s dev=%s http=%d host-ip=%s fix=%s"
          %(osname, a.device, a.http_port, a.host_ip, fix))

    # 1) python3 + pyserial (del sistema, o la copia empaquetada en tools/vendor/ -> cero instalacion)
    try:
        import serial
        src="system" if os.path.join(HERE,'vendor') not in serial.__file__ else "bundled (tools/vendor)"
        ok("python3 + pyserial %s [%s]"%(getattr(serial,'VERSION','?'),src))
    except ImportError:
        bad("pyserial not importable (and the bundled copy in tools/vendor/ is missing)")
        hint("reclone the repo, or: pip install pyserial  (Debian/Ubuntu: sudo apt install python3-serial)")

    # 2) serial port
    so=_serial_ok(a.device)
    if so is True: ok("serial port %s can be opened"%a.device)
    elif so is None: wr("cannot test serial %s without pyserial"%a.device)
    else:
        if osname=='Windows':
            bad("cannot open serial %s (adapter plugged in? check Device Manager for the COMx number)"%a.device)
            hint("pass the right port, e.g.  python tools\\router.py COM3 --setup")
        else:
            bad("cannot open serial %s (missing, or no permission)"%a.device)
            if osname=='Linux':
                u=os.environ.get('USER') or os.environ.get('LOGNAME') or ''
                hint("sudo usermod -aG dialout %s   (permanent; re-login)"%(u or '$USER'))
                hint("sudo chmod 666 %s   (immediate; reverts on replug)"%a.device)
                if fix:
                    if u: dofix(['sudo','usermod','-aG','dialout',u])
                    dofix(['sudo','chmod','666',a.device])
                    if _serial_ok(a.device) is True: ok("serial %s is now openable"%a.device)
            else:
                hint("check the adapter and the serial port argument")

    # 3) firewall (auto-detected: firewalld / ufw / nftables / Windows / none)
    fwname, fwcmd = host_firewall(a.http_port)
    if fwname=='firewalld':
        rc,st=_run(['firewall-cmd','--state'])
        if rc==0 and 'running' in st:
            rc2,_=_run(['firewall-cmd','--query-port=%d/tcp'%a.http_port])
            if rc2==0: ok("firewalld running and %d/tcp OPEN"%a.http_port)
            else:
                bad("firewalld ACTIVE and %d/tcp NOT open (router would fail to fetch dropbearmulti)"%a.http_port)
                hint(fwcmd)
                if fix: dofix(['sudo','firewall-cmd','--add-port=%d/tcp'%a.http_port])
        else:
            ok("firewalld installed but not running (not blocking %d)"%a.http_port)
    elif fwname=='ufw':
        st=_run_out(['sudo','-n','ufw','status'])
        if st is None:
            wr("cannot read 'ufw status' without sudo; if ufw is active, open %d/tcp"%a.http_port)
            hint(fwcmd)
            if fix: dofix(['sudo','ufw','allow','%d/tcp'%a.http_port])
        elif 'Status: active' in st:
            import re as _re
            if _re.search(r'(^|\s)%d(/tcp)?(\s|$).*ALLOW'%a.http_port, st, _re.M):
                ok("ufw active and %d/tcp ALLOWED"%a.http_port)
            else:
                bad("ufw ACTIVE and %d/tcp NOT allowed (router would fail to fetch dropbearmulti)"%a.http_port)
                hint(fwcmd)
                if fix: dofix(['sudo','ufw','allow','%d/tcp'%a.http_port])
        else:
            ok("ufw installed but INACTIVE (not blocking %d)"%a.http_port)
    elif fwname=='nftables':
        wr("nftables present: if it blocks inbound, open %d/tcp so the router can fetch dropbearmulti"%a.http_port)
        hint(fwcmd)
    elif fwname=='windows':
        wr("Windows Firewall may block the PC http server on %d; allow Python if prompted, or add a rule"%a.http_port)
        hint(fwcmd)
    else:
        ok("no known host firewall (firewalld/ufw/nftables) blocking %d"%a.http_port)

    # 4) http port free
    if _port_free(a.http_port): ok("http port %d is free"%a.http_port)
    else: wr("something is listening on %d (router.py starts its own http; may clash)"%a.http_port)

    # 5) host IP (the one the router uses for its wget)
    if a.host_ip: ok("host IP (for the router's wget) = %s"%a.host_ip)
    else: wr("could not auto-detect the host IP; pass --host-ip <PC IP on the router LAN>")

    # 6) required files (+ generate the SSH key on --fix)
    def chk(rel, desc):
        p=os.path.join(ROOT, rel)
        if os.path.exists(p) and os.path.getsize(p)>0: ok("file "+rel)
        else: bad("missing/empty: %s (%s)"%(rel,desc))
    chk('uboot_re/kernel_patched.bin','patched kernel, init=/bin/sh')
    chk('profiles/ssh-lan/files/dropbearmulti','static MIPS dropbear (SSH)')
    if os.path.exists(SSH_KEY) and os.path.exists(SSH_KEY+'.pub'):
        ok("SSH key config/ssh/id_router(.pub)")
    elif fix:
        if ensure_ssh_key(): ok("SSH key generated (config/ssh/id_router)")
        else: bad("could not generate the SSH key (is ssh-keygen installed?)")
    else:
        bad("missing SSH key config/ssh/id_router (generated with --fix, or by router.py at boot)")
        hint('ssh-keygen -t ed25519 -N "" -f config/ssh/id_router -C router-mitrastar')

    print("-- summary: %d OK, %d warn, %d fail --"%(cnt['ok'],cnt['warn'],cnt['fail']))
    if cnt['fail'] and not fix:
        print("   re-run with --fix to repair what can be fixed automatically.")
    return 1 if cnt['fail'] else 0

def main():
    cfg=load_conf()   # config/local.conf > ap.conf.example > CONF_DEFAULTS (portable in a fresh clone)
    ap=argparse.ArgumentParser()
    ap.add_argument('device', nargs='?', default=cfg.get('SERIAL_DEV','/dev/ttyUSB0'),
                    help='serial port (default SERIAL_DEV from config/local.conf: %s)'%cfg.get('SERIAL_DEV','/dev/ttyUSB0'))
    ap.add_argument('--stage', choices=['hal','uboot','os-raw','os-base','os-config'], default='os-raw')
    ap.add_argument('--profile', default=None)
    ap.add_argument('--reset', choices=['none','watchdog','uboot-re'], default='none')
    ap.add_argument('--kernel', default=os.path.join(HERE,'..','uboot_re','kernel_patched.bin'))
    ap.add_argument('--image', type=int, default=1)
    ap.add_argument('--log', default=None)
    ap.add_argument('--interrupt-timeout', type=float, default=120)
    ap.add_argument('--baud', type=int, default=115200, help='serial console baud (normally 115200)')
    ap.add_argument('--fast-baud', type=int, default=0, dest='fast_baud',
                    help='high baud for the loadx transfer (0=off). U-Boot accepts it, but the ESP32+CH340 '
                         'bridge will not go past 115200 (falls back to 115200). Useful with a direct FTDI/CP2102 3.3V.')
    # os-base (gestion por LAN) — defaults desde config/local.conf:
    ap.add_argument('--mgmt-ip', default=cfg['MGMT_IP'], help='management IP on br0/eth0 (OUTSIDE the DHCP pool)')
    ap.add_argument('--mgmt-mask', default=cfg['MGMT_MASK'])
    ap.add_argument('--mgmt-gw', default=cfg['MGMT_GW'], help="gateway for the device's internet ('' to skip)")
    ap.add_argument('--mgmt', choices=['ssh','telnet','none'], default='ssh',
                    help='LAN management shell. DEFAULT=ssh (encrypted). telnet=unencrypted.')
    ap.add_argument('--telnet', action='store_true', help='shortcut for --mgmt telnet (unencrypted shell)')
    ap.add_argument('--telnet-port', type=int, default=int(cfg['TELNET_PORT']), help='utelnetd port (if --mgmt telnet)')
    ap.add_argument('--ssh-port', type=int, default=2222, help='dropbear port (if --mgmt ssh)')
    ap.add_argument('--host-ip', default=None, help='PC IP that serves dropbearmulti+key over http '
                    '(AUTO-DETECTED toward the gateway by default; portable on any PC)')
    ap.add_argument('--http-port', type=int, default=8080, help='PC http port')
    ap.add_argument('--with-base', action='store_true',
                    help='(obsolete/no-op: os-config always mounts prep_rootfs+management)')
    ap.add_argument('--only-mgmt', action='store_true', dest='only_mgmt',
                    help='does NOT boot or load the kernel: on the ALREADY-live root shell, repeat ONLY the management '
                         '(IP br0/eth0 + ssh/telnet). Handy if the http wget failed (open 8080 and retry).')
    ap.add_argument('--check', action='store_true',
                    help='check the HOST requirements (serial, pyserial, ufw %d, IP, files) and exit. '
                         'Does not touch the router. With --fix it also repairs them (sudo).'%8080)
    ap.add_argument('--fix', action='store_true',
                    help='with --check: REPAIR missing bits with sudo (ufw allow, dialout group, etc).')
    ap.add_argument('--setup', action='store_true',
                    help='ALL-IN-ONE: host check+fix (sudo) then load the default profile '
                         '(os-config). Same as: --check --fix  +  --stage os-config --profile ap-extender. '
                         'The manual stages remain available separately.')
    ap.add_argument('--connect', action='store_true',
                    help='open a shell to the router over the LAN (SSH on --ssh-port with config/ssh/id_router, '
                         'or telnet with --telnet). Uses MGMT_IP from config. No serial/kernel needed.')
    ap.add_argument('--install-ssh-config', action='store_true', dest='install_ssh_config',
                    help='write a ~/.ssh/config entry for MGMT_IP (Port, User root, ONLY the auto-generated '
                         'key) so a bare `ssh root@<MGMT_IP>` works. Done automatically after a successful load.')
    ap.add_argument('--apply', action='store_true',
                    help='apply config/local.conf WiFi settings to the RUNNING router over SSH: no reboot, no serial '
                         '(same as tools/wifi_apply.py). WIFI_CHANNEL="auto" makes the router pick the best channel.')
    a=ap.parse_args()
    if a.apply:
        return subprocess.call([sys.executable, os.path.join(HERE,'wifi_apply.py')])
    if a.telnet: a.mgmt='telnet'   # the shortcut wins
    if a.host_ip is None:          # auto-detect the PC IP toward the gateway (portable on any PC)
        a.host_ip=detect_host_ip(a.mgmt_gw)

    if a.install_ssh_config:   # write the ~/.ssh/config entry and exit (no serial, no router)
        ensure_ssh_key()
        p=install_ssh_config(a.mgmt_ip, a.ssh_port, SSH_KEY)
        if p:
            sys.stderr.write("[*] wrote %s -> you can now just:  ssh root@%s\n"%(p, a.mgmt_ip))
            return 0
        sys.stderr.write("[!] could not write ~/.ssh/config\n"); return 2

    if a.connect:   # open a LAN shell to the router (no serial, no kernel). The standard easy way in.
        if a.mgmt=='telnet' or a.telnet:
            cmd=['telnet', a.mgmt_ip, str(a.telnet_port)]
        else:
            if not os.path.exists(SSH_KEY):
                sys.stderr.write("[!] no SSH key at %s. Load the router first "
                                 "(python3 tools/router.py --setup) so it gets generated.\n"%SSH_KEY)
                return 2
            # The router regenerates its host key on every cold boot, so do NOT pin it (ephemeral
            # device on a trusted LAN): skip known_hosts to avoid the 'HOST KEY CHANGED' refusal.
            cmd=['ssh','-i',SSH_KEY,'-p',str(a.ssh_port),
                 '-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=%s'%os.devnull,
                 '-o','LogLevel=ERROR','root@%s'%a.mgmt_ip]
        sys.stderr.write("[*] %s\n"%' '.join(cmd))
        try: return subprocess.call(cmd)
        except OSError:
            sys.stderr.write("[!] '%s' not found. Install an %s client (OpenSSH).\n"
                             %(cmd[0], 'SSH' if cmd[0]=='ssh' else 'telnet'))
            return 2

    if a.check:   # HOST preflight (does not open the serial port; does not touch the router) and EXIT
        return preflight(a, a.fix)

    if a.setup:   # one command: check+fix and, if all OK, continue to the default load
        sys.stderr.write("[*] --setup: checking and fixing host requirements (sudo if needed)...\n")
        pf_rc=preflight(a, True)
        if pf_rc!=0:
            sys.stderr.write("[!] preflight reported failures (rc=%d). Fix them and re-run "
                             "'python3 tools/router.py --setup'.\n"%pf_rc)
            return pf_rc
        if a.stage=='os-raw': a.stage='os-config'      # --setup implies os-config (full profile)
        if not a.profile: a.profile='ap-extender'      # default profile (override with --profile)
        sys.stderr.write("[*] --setup: requirements OK -> loading stage=%s profile=%s\n"%(a.stage,a.profile))

    d=Dev(a.device, a.log, a.baud)
    rc=0
    try:
        if a.only_mgmt:
            # sobre el shell root YA vivo: confirmar '# ', asegurar /tmp, y repetir SOLO la gestion.
            # Opening the port resets the ESP32 bridge; give it a moment to boot before talking.
            time.sleep(2.5); d.s.reset_input_buffer()
            idx=-1
            for _ in range(4):                     # retry: the bridge may still be settling
                d.send('');
                if d.wait('# ',3,echo=False)[0]==0: idx=0; break
            if idx!=0:
                d.out("[!] cannot see the root shell '# ' on serial (is the router booted into Linux?).\n"); return 2
            d.send("mount | grep -q ' /tmp ' || mount -t ramfs ramfs /tmp"); d.wait('# ',6,echo=False)
            rc=run_mgmt(d, a)
            d.out("\n[*] done (management only).\n"); return rc

        if a.reset!='none':
            do_reset(d, a.reset)
            # tras reset, hay que recoger el autoboot
            if a.stage in ('hal',):
                if interrupt_autoboot(d,a.interrupt_timeout)!='ZHAL>': return 2
            else:
                if not to_uboot(d,a.interrupt_timeout): return 2

        if a.stage=='hal':
            if a.reset=='none' and not to_hal(d,a.interrupt_timeout): rc=2
            else: d.out("\n[*] HAL stage (ZHAL>) ready.\n")
        elif a.stage=='uboot':
            if not to_uboot(d,a.interrupt_timeout): rc=2
            else: d.out("\n[*] U-Boot stage (u-boot #) ready.\n")
        elif a.stage in ('os-raw','os-base','os-config'):
            if not to_uboot(d,a.interrupt_timeout): return 2
            if not boot_os(d,a.kernel,a.image,a.fast_baud): return 3
            # 1) preparar rootfs (/tmp rw, /proc, modulos) ANTES de empujar nada
            if a.stage in ('os-base','os-config'):
                prep_rootfs(d)
            # 2) aplicar el perfil (p.ej. ap-extender: bridge+WiFi) ANTES de la gestion.
            #    device.sh se empuja por SERIE en trozos cortos (no hay red todavia).
            if a.stage=='os-config':
                if not a.profile: d.out("[!] --stage os-config requires --profile\n"); rc=4
                else: apply_profile(d,a.profile,cfg)
            # 3) gestion por LAN (SSH de serie; telnet opcional) DESPUES del perfil -> IP en br0/eth0
            if a.stage in ('os-base','os-config') and rc==0:
                rc=run_mgmt(d, a)
        d.out("\n[*] done. Attach your terminal if you want: picocom -b 115200 %s\n"%a.device)
    finally:
        d.close()
    return rc

if __name__=='__main__':
    sys.exit(main())
