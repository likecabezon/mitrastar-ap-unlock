# 07 · Velocidad de carga del kernel (baud alto y compresión)

Objetivo: acelerar el `loadx` del kernel (4 176 992 B) que hoy tarda ~6-8 min a 115200.
Todo verificado empíricamente el **2026-12-22**. Nada escribe flash.

## TL;DR
- **U-Boot SÍ acepta cambiar de baud en `loadx`** (`loadx <addr> <baud>`), verificado en vivo.
- **El puente ESP32+CH340 NO transporta >115200** (230400 / 460800 / 921600 fallan: la `C` de XMODEM
  no vuelve). ⇒ con este puente el tope real es **115200**. Un **FTDI/CP2102 3.3V directo** al UART del
  router debería desbloquear el baud alto (y además no necesita el protocolo MAGIC del ESP32).
- **La compresión "cargar comprimido + U-Boot descomprime en RAM" NO es viable** en este U-Boot
  (no hay `bootm`; `zboot` es un trampolín a flash sin dirección; no hay comando `unzip`/`unlzma`).
  La única vía sería un **kernel auto-extraíble** (`vmlinuz` que se descomprime solo al `go`).
- Integrado en `tools/router.py`: `--fast-baud N` (opcional) + **fix crítico del `go`** (`sync_uboot`).

## 1. Cambio de baud en `loadx` — U-Boot lo soporta
`loadx 0x80002000 921600` imprime:
```
## Switch baudrate to 921600 bps and press ENTER ...
```
NO imprime `## Baudrate ... not supported`. Confirmado contra el binario: `do_load_serial_bin`
(cadenas `## Switch baudrate to %d bps and press ENTER/ESC ...`, `## Ready for binary (xmodem)
download to 0x%08lX at %d bps...`) **no valida** el baud contra la tabla. La tabla
`{9600,19200,38400,57600,115200,0}` (big-endian, en el U-Boot descomprimido @0x17370) y el mensaje
`## Baudrate %d bps not supported` pertenecen al handler de `setenv baudrate`, **no** al `loadx`.

**Handshake de baud de U-Boot (do_load_serial_bin):**
1. `loadx <addr> <baud>` → imprime "press ENTER" (a 115200), conmuta SU UART al baud nuevo, y espera un **`\r`**.
2. Mandas `\r` al baud nuevo → empieza XMODEM (envía `C`).
3. Al terminar imprime `## Switch baudrate to 115200 bps and press ESC ...`, conmuta SU UART de vuelta a
   115200, y espera un **ESC (0x1b)**.

**Obtener el U-Boot descomprimido** (para RE): es LZMA 'alone' dentro de `u-boot.bin`:
```python
import lzma; d=open('u-boot.bin','rb').read()
out=lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(d[0x6200:0x14000])  # 115744 B
```

## 2. El puente ESP32+CH340 es el cuello de botella
El adaptador UART es un **ESP32** (firmware propio `ESP32_ADAPTER`) cuyo chip USB-serie es un
**CH340** (QinHeng `1a86:7523`, driver `ch341`). Protocolo de baud dinámico del ESP32: frame
`MAGIC(AA55AA55DEADBEEF) + baud(4 LE) + XOR` que el ESP32 consume y usa para conmutar sus DOS UARTs.

Resultados en vivo (`loadx <addr> <baud>` + MAGIC + cambio de baud del PC):
| Baud   | ¿U-Boot acepta? | ¿Llega la `C`? | Resultado |
|--------|-----------------|----------------|-----------|
| 921600 | sí              | **no** (1 byte basura) | fallback 115200 |
| 460800 | sí              | **no** (0 bytes)       | fallback 115200 |
| 230400 | sí              | **no** (0 bytes)       | fallback 115200 |
| 115200 | n/a             | sí                     | OK, 10.9 KiB/s, ~373 s |

`PC→ESP32` sí funciona a baud alto (el MAGIC se detecta a 921600). Falla el sentido **`ESP32→PC`**
(no vuelve la `C`), y falla **a cualquier baud alto**, incluido 230400 (trivial sobre jumpers) ⇒ no es
integridad de señal ni precisión de baud: es el CH340/driver. **Veredicto: comprar un USB-UART TTL
3.3V decente** (FTDI FT232/FT232H o CP2102/CP2104) y conectarlo **directo** al UART del router
(sin ESP32 en medio); con eso `--fast-baud 921600` daría ~1 min. ⚠️ **TTL 3.3V, NO RS232** (±12V quema).

## 3. Reinicio: NO hay reset por software con `init=/bin/sh`
Con el kernel parcheado (`init=/bin/sh`) **no hay forma software de reiniciar** (corrige la nota del
índice sobre "reset por watchdog"):
- El kernel **ignora señales a PID 1** desde userspace → `kill -9 1` no hace nada.
- busybox v1.00 `reboot` **no resetea** (uso: `reboot [-d<delay>]`, sin `-f`; señaliza a init = /bin/sh).
- Abrir `/dev/watchdog` y no alimentarlo **no muerde** (probado ~90 s).
- `cat /proc/watchdog_reset` no reinicia. `/proc/sys/kernel/panic = 0` (panic cuelga, no reinicia; no hay sysrq).

⇒ **Reinicio = POWER-CYCLE físico.** Se captura el arranque interrumpiendo el autoboot con ESC → `ZHAL>`
→ `ATGU` → `u-boot #`.

## 4. FIX CRÍTICO: perder el `go` tras un `loadx` con baud
**Bug observado:** tras un `loadx <addr> <baud>` (o un intento rápido fallido), U-Boot queda en un
`getc()` esperando ENTER o ESC. Si el script manda `go`/`mw.b` sin volver antes a un prompt `u-boot #`,
esos comandos **se los traga ese bucle** y el kernel NO arranca (el router queda en U-Boot y el AP no vuelve).

**Solución (en `router.py`): `sync_uboot(d)`** — converge a un `u-boot #` **confirmado leyéndolo**
(CAN aborta XMODEM + ESC sale de "press ESC" + ENTER), reintentando. Regla: **nunca emitir `go`/`mw.b`
sin `sync_uboot` previo**. `boot_os()` lo llama antes de `mw.b`/`go`. Validado: tras un intento rápido
fallido, el kernel arrancó y el AP se restauró correctamente.

## 5. Gotchas del arranque desde RAM (`go`)
- La raíz es **squashfs de solo lectura** ⇒ hay que `mount -t ramfs ramfs /tmp` (y `mount -t proc
  proc /proc`) **ANTES** de empujar/ejecutar cualquier script (p.ej. `device.sh`). Sin `/tmp` rw, ni
  siquiera se puede escribir el script. Sin `/proc`, `netstat`/`ifconfig` dan avisos y telnet va raro.
- Al abrir el puerto serie desde el PC: **`dtr=False, rts=False` ANTES de `open()`** (y re-afirmar tras
  abrir). Si no, pyserial activa DTR/RTS y **resetea/retiene el ESP32** → el puente no reenvía ("0 bytes").
- Un `loadx` que falla por "no llega `C`" **NO corrompe** `0x80002000` (XMODEM ni empezó): se puede
  recuperar `u-boot #` y hacer `go` del kernel que ya estaba cargado.

## 6. Integración en `tools/router.py`
- `Dev.__init__`: abre el puerto con DTR/RTS bajos (no resetea el ESP32). Guarda `base_baud`.
- `Dev.set_bridge_baud(baud)`: manda el frame MAGIC (conmuta el ESP32) y sigue el PC. Inocuo con un
  adaptador normal (los 13 bytes van al router como datos; U-Boot en `getc()` los ignora).
- `sync_uboot(d)`: ver §4.
- `_xmodem_send(d,data,nb)`: envío XMODEM-1K factorizado.
- `load_kernel(d, kernel, fast_baud=0)`: `fast_baud=0` → 115200 clásico. `fast_baud>0` → handshake de
  baud; si U-Boot lo rechaza o no vuelve la `C`, **cae a 115200** y SIEMPRE regresa a `u-boot #` confirmado.
- `boot_os(..., fast_baud=0)`: `sync_uboot` antes de `mw.b`/`go`.
- CLI: `--fast-baud N` (0=off). `--baud` = baud de consola (115200).
- Uso: `python3 tools/router.py /dev/ttyUSB0 --stage os-config --profile ap-extender --fast-baud 921600`
  (con el puente ESP32 actual caerá a 115200; con un FTDI directo debería ir a ~1 min).

## 7. Compresión del kernel — por qué NO es un simple "manual test" aquí
Idea (elegante): transferir el kernel comprimido (~1,5 MB LZMA vs 4,1 MB) y descomprimir en RAM.
**Bloqueado por el U-Boot de este equipo:**
- **No hay `bootm`** (no está en la tabla de 32 comandos).
- **`zboot`** tiene maxargs=1 y es un **trampolín a `0x81F83000`** (shell ZHAL de flash); NO arranca una
  imagen cargada en RAM ni acepta dirección.
- No hay comando `unzip`/`imxtract`/`unlzma` que descomprima un blob en RAM. El motor de imágenes
  (`gzip compressed`/`uncompressed`/inflate/`RAMDisk Image`) está compilado pero no expuesto por comando.
- El LZMA que descomprime el kernel de flash vive en el **bootbase**, y arranca desde **flash**, no RAM.

**Única vía de compresión sin escribir flash:** un **kernel auto-extraíble** (estilo `vmlinuz` de
`arch/mips/boot/compressed`): un stub descompresor MIPS + el kernel comprimido, que `go <addr>` ejecuta;
el stub descomprime a `0x80002000` y salta. Es un **mini-proyecto de build** (toolchain MIPS BE +
stub/decompresor), no una prueba manual. Pendiente de decisión: con un FTDI directo (`--fast-baud`
~1 min) la compresión aporta poco; sobre el puente CH340 (115200 fijo) sí recortaría a la mitad.
