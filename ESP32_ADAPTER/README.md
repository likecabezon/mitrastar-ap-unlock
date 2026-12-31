# ESP32_ADAPTER — puente UART PC↔Router con baud dinámico

Firmware ESP-IDF (target **esp32** clásico) que hace de adaptador serie entre el PC
(USB, `UART0` → `/dev/ttyUSB0`) y el UART de debug del router (`UART2`, GPIO4=TX→RX router,
GPIO5=RX←TX router). Sustituye a un adaptador USB-UART comercial.

## Novedad (parche 2026-12-22): cambio de baud EN BANDA, sin reflashear
El `adapter.c` original era un puente transparente fijo a 115200 (la función
`cambiar_velocidad()` existía pero no se usaba). El parche añade un **protocolo de control**:
el PC inserta en el flujo hacia el ESP32 una secuencia que el ESP32 **intercepta (no reenvía)**
y usa para cambiar el baud de sus dos UARTs al vuelo.

Esto permite la **carga rápida del kernel**: `loadx <addr> <baud>` de U-Boot conmuta su consola
a baud alto; el ESP32 y el PC le siguen → XMODEM a 921600 ≈ **1 min** en vez de ~8 a 115200.

### Protocolo de control (PC → ESP32, sobre UART0)
```
  MAGIC (8 bytes) + baud (4 bytes little-endian) + checksum (1 byte = XOR de los 4 de baud)
  MAGIC = AA 55 AA 55 DE AD BE EF
```
- 8 bytes → falso disparo en datos binarios ≈ 2⁻⁶⁴ por posición (despreciable en 4 MB).
- Al validarlo, el ESP32 vacía TX y llama `uart_set_baudrate()` en UART2 (router) y UART0 (PC).
- Si el checksum falla, reinyecta los bytes como datos (transparencia intacta).
- Host que lo emite: `tools/esp_baud.py` (constante `MAGIC` idéntica).

### Latencia
`sdkconfig.defaults` fija `CONFIG_FREERTOS_HZ=1000` (tick 1 ms). El firmware viejo usaba
100 Hz (10 ms), que ahoga el XMODEM a baud alto. Buffers RX subidos a `BUF_SIZE*4`.

## Compilar y flashear (en una máquina CON ESP-IDF)
```
. $HOME/esp/esp-idf/export.sh          # activar IDF
cd ESP32_ADAPTER
rm -f sdkconfig                        # para que tome sdkconfig.defaults (tick 1kHz)
idf.py set-target esp32
idf.py build
idf.py -p /dev/ttyUSB0 flash           # flashear por el mismo USB del ESP32
```
Flashear NO afecta al router (el AP y el telnet siguen vivos; solo se corta la consola serie
un momento). Para solo flashear un `.bin` ya compilado basta `pip install esptool` + `esptool`.

## Secuencia de carga rápida (end-to-end, la orquestará `xsend.py --fast-baud`)
1. A 115200: PC → `loadx 0x80002000 921600\r`  → U-Boot conmuta su UART a 921600 y pide ENTER.
2. PC → secuencia de control (MAGIC+921600) → ESP32 pone sus 2 UARTs a 921600; PC pasa a 921600.
3. PC → `\r` (ENTER) → U-Boot empieza el XMODEM a 921600.
4. Transferencia (~1 min).
5. Al acabar U-Boot pide volver a 115200 (ESC): PC → control(MAGIC+115200), PC a 115200, PC → ESC.

Probar el puente aislado:  `python3 ../tools/esp_baud.py /dev/ttyUSB0 921600 --from 115200`

## Ficheros
- `main/adapter.c` — firmware parcheado (puente + protocolo de control).
- `main/adapter.c.orig` — original (puente transparente fijo 115200), por si hay que volver.
- `sdkconfig.defaults` — tick 1 kHz.
