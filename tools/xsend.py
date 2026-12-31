#!/usr/bin/env python3
# XMODEM-1K / CRC-16 sender for U-Boot `loadx`.
# Usage: xsend.py <file> <device> [--loadaddr 0x80002000] [--no-cmd]
# By default it also issues the `loadx <addr>` command on the port first.
import sys, time, os, argparse

SOH=0x01; STX=0x02; EOT=0x04; ACK=0x06; NAK=0x15; CAN=0x18; CRCCHR=ord('C'); SUB=0x1A

def crc16(data):
    crc=0
    for b in data:
        crc ^= (b<<8)
        for _ in range(8):
            if crc & 0x8000: crc=((crc<<1)^0x1021)&0xffff
            else: crc=(crc<<1)&0xffff
    return crc

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('file'); ap.add_argument('device')
    ap.add_argument('--loadaddr', default='0x80002000')
    ap.add_argument('--no-cmd', action='store_true', help="don't send the loadx command")
    ap.add_argument('--block', type=int, default=1024)
    a=ap.parse_args()
    import serial
    data=open(a.file,'rb').read()
    bs=a.block
    nblocks=(len(data)+bs-1)//bs
    ser=serial.Serial(a.device, 115200, bytesize=8, parity='N', stopbits=1, timeout=1, rtscts=False, dsrdtr=False, xonxoff=False)
    time.sleep(0.2); ser.reset_input_buffer()
    if not a.no_cmd:
        cmd=('loadx %s\r'%a.loadaddr).encode()
        ser.write(cmd); ser.flush()
        print("[*] enviado:", cmd)
    # wait for 'C'
    print("[*] esperando 'C' (CRC mode) del receptor...")
    t0=time.time(); got=False; preamble=b''
    while time.time()-t0 < 60:
        c=ser.read(1)
        if not c: continue
        preamble+=c
        if c[0]==CRCCHR: got=True; break
        if c[0]==NAK:  # checksum mode fallback not implemented; keep waiting for C
            pass
    if not got:
        sys.stdout.write("[!] no llegó 'C'. Preambulo:\n"+preamble.decode('latin1','replace')+"\n"); return 2
    sys.stdout.write("[*] receptor listo. Preambulo:\n"+preamble.decode('latin1','replace')+"\n")
    stx = STX if bs==1024 else SOH
    blk=1; off=0; sent=0
    t0=time.time()
    while off < len(data):
        chunk=data[off:off+bs]
        if len(chunk)<bs: chunk=chunk+bytes([SUB])*(bs-len(chunk))
        crc=crc16(chunk)
        pkt=bytes([stx, blk&0xff, (255-(blk&0xff))&0xff])+chunk+bytes([(crc>>8)&0xff, crc&0xff])
        retries=0
        while True:
            ser.write(pkt); ser.flush()
            r=ser.read(1)
            if r and r[0]==ACK: break
            if r and r[0]==CAN:
                print("[!] CAN recibido, abortando"); return 3
            retries+=1
            if retries>15:
                print("[!] demasiados reintentos en bloque %d (resp=%r)"%(blk,r)); return 4
        off+=bs; blk=(blk+1)&0xff; sent+=1
        if sent % 256 == 0 or off>=len(data):
            el=time.time()-t0; rate=off/el/1024 if el>0 else 0
            print("[*] %d/%d bloques  %d/%d KiB  %.1f KiB/s  %.0fs"%(sent,nblocks,off//1024,len(data)//1024,rate,el))
    # EOT
    for _ in range(10):
        ser.write(bytes([EOT])); ser.flush()
        r=ser.read(1)
        if r and r[0]==ACK: break
    el=time.time()-t0
    print("[*] COMPLETADO: %d bloques, %d bytes en %.0fs"%(sent,len(data),el))
    # drain trailing U-Boot output
    time.sleep(1); tail=ser.read(4096)
    sys.stdout.write("[*] cola U-Boot:\n"+tail.decode('latin1','replace')+"\n")
    ser.close(); return 0

sys.exit(main())
