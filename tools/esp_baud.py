#!/usr/bin/env python3
"""
esp_baud.py — manda al ESP32 (firmware adapter.c parcheado) la SECUENCIA DE CONTROL
para cambiar el baud de sus dos UARTs, y opcionalmente cambia el baud del lado PC.

El ESP32 intercepta  MAGIC(8) + baud(4 LE) + checksum(1 = XOR de los 4)  y NO lo
reenvia al router: cambia UART2 (router) y UART0 (PC) al baud pedido.

Uso tipico (subir a 921600 antes de un loadx rapido):
    python3 esp_baud.py /dev/ttyUSB0 921600 --from 115200
Volver a 115200 al terminar:
    python3 esp_baud.py /dev/ttyUSB0 115200 --from 921600

OJO: este helper SOLO conmuta el puente. El handshake con el 'loadx <addr> <baud>'
de U-Boot (que pide ENTER al cambiar y ESC al volver) lo orquesta xsend.py.
"""
import sys, time, struct, argparse

MAGIC = bytes([0xAA,0x55,0xAA,0x55,0xDE,0xAD,0xBE,0xEF])  # == MAGIC[] en adapter.c

def frame(baud):
    b = struct.pack('<I', baud)               # 4 bytes little-endian
    cks = b[0]^b[1]^b[2]^b[3]
    return MAGIC + b + bytes([cks])

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('device'); ap.add_argument('baud', type=int)
    ap.add_argument('--from', dest='frm', type=int, default=115200,
                    help='baud actual del puerto (al que esta el ESP32 ahora)')
    ap.add_argument('--no-pc-switch', action='store_true',
                    help='no cambiar el baud del lado PC (solo manda la orden)')
    a = ap.parse_args()
    import serial
    ser = serial.Serial(a.device, a.frm, timeout=1)
    time.sleep(0.2)
    ser.write(frame(a.baud)); ser.flush()
    time.sleep(0.2)                            # dar tiempo al ESP32 a conmutar
    if not a.no_pc_switch:
        ser.baudrate = a.baud                  # el PC sigue al ESP32
    print("[*] enviada orden de baud=%d (desde %d). PC ahora a %d."
          % (a.baud, a.frm, ser.baudrate))
    ser.close()

if __name__ == '__main__':
    main()
