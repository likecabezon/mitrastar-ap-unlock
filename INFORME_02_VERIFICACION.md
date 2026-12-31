# Informe 02 — Verificación sobre binarios + bootloader U-Boot

Fecha: 2026-12-21
Pregunta de @luis: *"mira el binario original e intenta emular o seguir la pista
a ver si tu solución lleva a buen puerto"*.

**Veredicto: SÍ, la solución (consola serie `admin`/`1234` → root) se sostiene
tras analizar los binarios reales.** Además aparece el U-Boot, que abre una vía
alternativa por si acaso. Detalle abajo.

---

## 1. Qué binarios había realmente

- `flash_manual.bin` → **volcado completo del NAND, 64 MiB** (reapareció; antes el
  symlink estaba roto).
- `u-boot.bin` → **128 KiB, el bootloader MitraStar/U-Boot** (nuevo).

### Mapa del flash de 64 MiB (magics encontrados)
| Offset | Contenido |
|---|---|
| `0x00000` | **U-Boot** (bootloader, 128 KiB) con menú de comandos AT |
| `0x06200`, `0x40200` | kernels LZMA (banco 1) + cabecera `MSTC` en `0x40100` |
| `0x190832` | **squashfs rootfs** banco 1 (build 2016-12-09) |
| `0x1D80100/200` | cabecera `MSTC` + kernel LZMA (banco 2) |
| `0x1ED07F9` | **squashfs rootfs** banco 2 (build 2018-01-23) |
| `0x12279e4`, `0x2F7DB38`, `0x3AE0039` | **config viva** (`<ROMFILE>`, 3 slots, `ConfigVersion=20160309`) en **formato comprimido propietario** MitraStar (no se lee en claro) |

---

## 2. Prueba de que la consola serie usa `admin`/`1234` (no la clave de Movistar)

El busybox del firmware **está modificado por MitraStar**: referencia `tcapi_get`,
`libtcapi` y la cadena `console_passwd`. Eso hizo sospechar que el `login` validara
contra la `console_passwd` de la config cifrada (lo que sería el verdadero candado).
Se desensambló el busybox (MIPS32 BE, con capstone) para comprobarlo:

1. `console_passwd` (vaddr `0x481860`) se referencia **una sola vez**, en `0x450c08`.
2. Esa instrucción vive en una función (`0x450b90`) que lee `web_passwd` +
   `console_passwd` vía tcapi y abre `/etc/passwd.conf`. **La llama una única
   función**, desde `0x45120c`.
3. Esa función llamante (`0x450f40`+) resultó ser el applet **`passwd` (cambio de
   contraseña)**: usa `bb_askpass "Re-enter new password:"`, `"Passwords do not
   match."`, genera salt `$1$` y llama `pw_encrypt`. Es la ruta de **CAMBIAR**
   clave, que sincroniza `/etc/passwd` ↔ `console_passwd` de tcapi.
4. El **`login`** usa las rutas estándar sobre `/etc/passwd` (refs en `0x4684ac`,
   `0x4686cc`), **no** la máquina de `console_passwd`.

Y en el arranque **nada reescribe** `/tmp/etc/passwd`:
- `rcS` copia `/usr/etc → /tmp` (queda `admin:$1$$iC.dUsGpxNNJGeOm1dFio/`).
- Las líneas de `rcS` que fijan `console_passwd 1234` están dentro del bloque
  `TTNET_UNLOCK_FIRMWARE`, que en `profile.cfg` está **`is not set`** → no se ejecutan.
- `maceui` sólo se invoca en los scripts WAN para convertir MACs, no para passwd.
- `cfg_manager` sólo **lee** `/etc/passwd` (para samba), no lo reescribe.

> **Conclusión:** en un arranque limpio, `getty` en `ttyS0` → `login` → `/etc/passwd`
> estático ⇒ **usuario `admin`, contraseña `1234`, UID 0, `/bin/sh`**. El hash
> `$1$$iC.dUsGpxNNJGeOm1dFio/` ya se verificó criptográficamente = `1234`.
> La `console_passwd` que cambia Movistar afecta a la **web** y, como mucho, a
> `/tmp/etc/passwd` **en caliente**; tras reiniciar vuelve a `admin/1234`.

No hizo falta emular en QEMU: la prueba criptográfica del hash + el desensamblado
del flujo de autenticación son concluyentes. (Si quieres demo en vivo, se puede
montar `qemu-mips` con el rootfs, pero no aporta más certeza.)

---

## 3. El U-Boot (tu idea original del bootloader)

El `u-boot.bin` trae el **menú de comandos AT** típico de MitraStar. Comandos
relevantes (texto literal del binario):

```
ATGU  go back to U-Boot command line mode
ATEN <EngDebugFlag>,<Password>   set BootExtension Debug Flag
ATSE  show the seed of password generator
ATUP <User Password>   write user password to flash ROM
      show User Password
ATSN <Serial Number>   write Serial Number
ATWZ <MAC>,<CountryCode>,<EngDebugFlag>,<MainFeatureBit>
ATSH  dump manufacturer related data (MRD) in ROM
ATWP <key> / ATSW     WPA-PSK key escribir / mostrar
ATMT <1|0>            HTP switch
ATMB <time>           Multiboot
ATUR                  xmodem upload router firmware to flash
ATLC/ATUB/ATBT...     upload bootloader / config / block-enable
```

Observaciones:
- La línea de comandos está **protegida**: aparece `product cmdkey error`. Para
  habilitar el prompt AT hay que pasar la *cmdkey* correcta (derivada del
  producto/seed). `ATSE` muestra el **seed** del generador; el `<Password>` de
  `ATEN` se deriva de ese seed con el algoritmo MitraStar.
- `ATEN 1,<pass>` activa el **EngDebug Flag** (flag de ingeniería). No es
  necesario para la consola Linux (que ya da shell con `admin/1234`), pero sí
  desbloquea funciones extra del firmware.
- `ATUR` permite **reflashear por xmodem** un firmware propio → vía de rescate si
  algún día la consola fallara.

### Mi valoración de tu enfoque de bootloader
Sigue siendo **plan B**. Parchear RAM/direcciones desde U-Boot tiene sentido sólo
si la consola Linux estuviera realmente tapiada, y hemos demostrado que **no lo
está**. El orden sensato no cambia:

1. Conectar UART (115200 8N1), arrancar, **pulsar ENTER** cuando aparezca
   *"Please press Enter to activate this console."* y entrar con **`admin`/`1234`**.
2. Si no hubiera prompt de consola (p. ej. firmware más nuevo que este volcado):
   interrumpir el U-Boot, y usar `ATSE`→seed→`ATEN` para debug, o `ATUR` para
   reflashear un rootfs modificado (ya tenemos el squashfs para rehacerlo).

---

## 4. Lo que me falta para cerrar del todo

- **Log de arranque UART real** (para ver banner de U-Boot, versión de Bootbase,
  tecla de interrupción y si pide cmdkey).
- Si `admin/1234` no entrara: el **seed de `ATSE`** para calcular la clave `ATEN`,
  o decidir reflasheo por `ATUR`.
- (Opcional) descompresor del `romfile` propietario para leer la `console_passwd`
  real de Movistar — innecesario para entrar por consola.

## 5. Siguiente paso hacia el objetivo (AP WiFi puenteado)
Sin cambios respecto al Informe 01: con shell root, pasar a bridge (WLAN+LAN en
`br0`, sin WAN/NAT/DHCP) vía `tcapi set/commit`. Documentable como Informe 03.
