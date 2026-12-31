#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orquestador: lleva el router MitraStar HGW-2501GN-R2 desde arranque hasta
una shell root por RAM (init=/bin/sh), y luego aplica un bloque de setup
configurable. NO escribe NADA en flash: todo vive en RAM (volatil).

Flujo:
  1. Detecta el estado actual del prompt en el puerto serie.
  2. Si hace falta, interrumpe el autoboot -> ZHAL> -> ATGU -> u-boot #
  3. loadx 0x80002000 + transferencia XMODEM-1K/CRC del kernel parcheado (~8 min)
  4. mw.b 0x80001fff 01 1   (marca imagen slave) + verificacion
  5. go 0x80002000  -> arranca Linux, cae en shell '#'
  6. Ejecuta las lineas de --setup (fichero) en la shell, capturando salida.

Uso:
  python3 auto_boot_shell.py /dev/ttyUSB0 \
      --kernel ../uboot_re/kernel_patched.bin \
      --setup postboot.cmds \
      --log ../logs/auto_boot.log

El router puede estar: apagado (enciendelo cuando lo pida), en ZHAL>, en
u-boot # o ya en shell. El script se adapta.
"""
import sys, os, time, argparse

SOH=0x01; STX=0x02; EOT=0x04; ACK=0x06; NAK=0x15; CAN=0x18; CRCCHR=ord('C'); SUB=0x1A
LOADADDR=0x80002000
IMG_FLAG_ADDR=0x80001fff
KSIZE_EXPECT=4176992   # 0x3fbc60

def crc16(data):
    crc=0
    for b in data:
        crc ^= (b<<8)
        for _ in range(8):
            crc=((crc<<1)^0x1021)&0xffff if (crc & 0x8000) else (crc<<1)&0xffff
    return crc

class Log:
    def __init__(self, path):
        self.f=open(path,'ab') if path else None
    def __call__(self, s, end='\n'):
        sys.stdout.write(s+end); sys.stdout.flush()
        if self.f: self.f.write((s+end).encode('latin1','replace')); self.f.flush()

def read_until(ser, needles, timeout, log=None, echo=True):
    """Lee hasta ver cualquiera de `needles` (lista de str) o timeout. Devuelve (idx, buffer)."""
    if isinstance(needles, str): needles=[needles]
    buf=b''; t0=time.time()
    while time.time()-t0 < timeout:
        c=ser.read(256)
        if c:
            buf+=c
            if echo and log: log(c.decode('latin1','replace'), end='')
            for i,n in enumerate(needles):
                if n.encode() in buf:
                    return i, buf
    return -1, buf

def send(ser, line, log):
    ser.write((line+'\r').encode()); ser.flush()

def ensure_uboot(ser, log, interrupt_timeout):
    """Deja el router en 'u-boot #'. Interrumpe autoboot si hace falta."""
    log("[*] Detectando estado actual (envio CR)...")
    ser.reset_input_buffer()
    ser.write(b'\r'); ser.flush()
    idx,_=read_until(ser, ['u-boot #','ZHAL>'], 3, log)
    if idx==0:
        log("\n[*] Ya en u-boot #."); return True
    if idx==1:
        log("\n[*] En ZHAL>, envio ATGU..."); send(ser,'ATGU',log)
        idx,_=read_until(ser, ['u-boot #'], 8, log)
        return idx==0
    # No hay prompt: probablemente apagado o arrancando. Interrumpir autoboot.
    log("\n[*] Sin prompt. ENCIENDE EL ROUTER AHORA. Interrumpiendo autoboot (%.0fs)..."%interrupt_timeout)
    t0=time.time()
    while time.time()-t0 < interrupt_timeout:
        ser.write(b'\x1b'); ser.write(b'\r')   # ESC + CR como tecla de interrupcion
        time.sleep(0.05)
        c=ser.read(512)
        if c:
            log(c.decode('latin1','replace'), end='')
            if b'ZHAL>' in c:
                send(ser,'ATGU',log)
                idx,_=read_until(ser, ['u-boot #'], 8, log); return idx==0
            if b'u-boot #' in c:
                return True
    log("\n[!] No pude interrumpir el autoboot. Llega manualmente a 'u-boot #' y relanza con --skip-uboot.")
    return False

def xmodem_send(ser, data, log):
    nblocks=(len(data)+1023)//1024
    log("[*] loadx 0x%08x ; esperando 'C'..."%LOADADDR)
    send(ser, 'loadx 0x%08x'%LOADADDR, log)
    # esperar 'C'
    t0=time.time(); got=False
    while time.time()-t0<60:
        c=ser.read(1)
        if c and c[0]==CRCCHR: got=True; break
    if not got:
        log("[!] no llego 'C'"); return False
    log("[*] receptor listo, transfiriendo %d bloques (~8 min)..."%nblocks)
    blk=1; off=0; sent=0; t0=time.time()
    while off<len(data):
        chunk=data[off:off+1024]
        if len(chunk)<1024: chunk=chunk+bytes([SUB])*(1024-len(chunk))
        crc=crc16(chunk)
        pkt=bytes([STX,blk&0xff,(255-(blk&0xff))&0xff])+chunk+bytes([(crc>>8)&0xff,crc&0xff])
        retries=0
        while True:
            ser.write(pkt); ser.flush()
            r=ser.read(1)
            if r and r[0]==ACK: break
            if r and r[0]==CAN: log("[!] CAN, abortado"); return False
            retries+=1
            if retries>15: log("[!] demasiados reintentos blk %d"%blk); return False
        off+=1024; blk=(blk+1)&0xff; sent+=1
        if sent%256==0 or off>=len(data):
            el=time.time()-t0; log("[*] %d/%d bloques  %.1f KiB/s  %.0fs"%(sent,nblocks,off/el/1024 if el else 0,el))
    for _ in range(10):
        ser.write(bytes([EOT])); ser.flush()
        r=ser.read(1)
        if r and r[0]==ACK: break
    idx,_=read_until(ser,['Total Size'],5,log)
    log("\n[*] transferencia completada.")
    return True

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('device')
    ap.add_argument('--kernel', default=os.path.join(os.path.dirname(__file__),'..','uboot_re','kernel_patched.bin'))
    ap.add_argument('--setup', default=os.path.join(os.path.dirname(__file__),'postboot.cmds'))
    ap.add_argument('--log', default=None)
    ap.add_argument('--skip-uboot', action='store_true', help='asume que ya estas en u-boot #')
    ap.add_argument('--no-go', action='store_true', help='prepara todo pero NO salta (para antes del go)')
    ap.add_argument('--interrupt-timeout', type=float, default=120)
    a=ap.parse_args()
    import serial
    log=Log(a.log)

    data=open(a.kernel,'rb').read()
    if len(data)!=KSIZE_EXPECT:
        log("[!] AVISO: kernel mide %d, esperaba %d"%(len(data),KSIZE_EXPECT))

    ser=serial.Serial(a.device,115200,bytesize=8,parity='N',stopbits=1,timeout=1)
    time.sleep(0.2)

    if not a.skip_uboot:
        if not ensure_uboot(ser, log, a.interrupt_timeout):
            ser.close(); return 2

    if not xmodem_send(ser, data, log):
        ser.close(); return 3

    log("[*] marcando imagen slave (mw.b 0x%08x 01)..."%IMG_FLAG_ADDR)
    send(ser,'mw.b 0x%08x 01 1'%IMG_FLAG_ADDR,log); read_until(ser,['u-boot #'],3,log)
    send(ser,'md 0x%08x 4'%LOADADDR,log); read_until(ser,['u-boot #'],3,log)
    send(ser,'md 0x803f28b4 12',log); read_until(ser,['u-boot #'],3,log)

    if a.no_go:
        log("\n[*] --no-go: todo listo en RAM, PARADO antes del 'go'. Ejecuta 'go 0x%08x' cuando quieras."%LOADADDR)
        ser.close(); return 0

    log("\n[*] go 0x%08x  -> arrancando Linux..."%LOADADDR)
    send(ser,'go 0x%08x'%LOADADDR,log)
    idx,_=read_until(ser,['Freeing unused kernel memory','Kernel panic','VFS: Unable'], 60, log)
    if idx!=0:
        log("\n[!] el arranque no llego al 'Freeing unused...'; revisa el log."); ser.close(); return 4
    # esperar al prompt de shell
    read_until(ser,['# '], 10, log)
    log("\n[*] === SHELL ROOT LISTA ===")

    # aplicar setup
    if a.setup and os.path.exists(a.setup):
        log("[*] aplicando setup desde %s ..."%a.setup)
        for raw in open(a.setup):
            line=raw.rstrip('\n')
            if not line.strip() or line.lstrip().startswith('#'): continue
            log("\n$ "+line)
            send(ser,line,log)
            read_until(ser,['# '], 8, log)
    else:
        log("[*] (sin fichero de setup; shell lista para uso manual)")

    log("\n[*] Hecho. La shell queda viva. Conecta con tu terminal (picocom -b 115200 %s)."%a.device)
    ser.close(); return 0

sys.exit(main())
