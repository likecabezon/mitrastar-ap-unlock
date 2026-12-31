# Informe 01 — Análisis del firmware MitraStar (Movistar HGU)

Fecha: 2026-12-21
Autor: análisis asistido (Claude) sobre el volcado de @luis

---

## 0. Resumen ejecutivo (lo importante primero)

- **No hace falta parchear el bootloader ni la RAM para entrar.** El firmware tiene
  una vía de entrada limpia ya presente.
- La consola serie (UART `ttyS0`, **115200 8N1**) arranca un `getty` → `login`
  de BusyBox contra un `/etc/passwd` **estático dentro del squashfs**:

  ```
  admin:$1$$iC.dUsGpxNNJGeOm1dFio/:0:0:root:/:/bin/sh
  ```

- Ese hash MD5-crypt está **roto**:  usuario **`admin`**, contraseña **`1234`**,
  UID 0 (**root**), shell **`/bin/sh`** (shell real, NO el restringido `cmdsh`).
- **No existe `/etc/securetty` ni `/etc/nologin`** → root permitido en la serie.
- `busybox init` lee la inittab de ruta fija **`/usr/etc/inittab`**, que contiene:
  ```
  ::sysinit:/usr/etc/init.d/rcS
  ::askfirst:/sbin/getty -L ttyS0 115200 vt100
  ```
  `askfirst` ⇒ hay que **pulsar ENTER** para que aparezca el prompt de login.

> Conclusión: a nivel de software la consola **no está capada**. Si al conectar
> por UART no entras con `admin`/`1234`, el bloqueo está **antes** (bootloader que
> no entrega consola, banco activo distinto, o firmware más nuevo empujado por
> TR-069 que el que hay en este volcado). Ver §5.

---

## 1. Identificación del equipo

| Dato | Valor |
|---|---|
| Marca | **MitraStar** (OEM), vendido por Movistar como HGU |
| Base / linaje | **ZyXEL P660HN-T1A** (string `P660HNT1A` en romfile) |
| SoC | **RT63368** (TrendChip/EcoNet TC3262, MIPS 34Kc, 1 núcleo) |
| Kernel | Linux **2.6.36** (uClibc), SDK TrendChip |
| RAM | DDR2 128 MB (= "1 Gbit") |
| Flash | NAND Toshiba (`TCSUPPORT_BB_NAND=y`, `TCSUPPORT_BOOT_LZMA=y`) |
| Switch | chip externo (refs `MT7530`/`ethcmd`) |
| Web server | **Boa** (`/userfs/bin/boa -c /boaroot`) |
| Config API | **`tcapi`** (base de datos tipo XML, `romfile.cfg`) |
| Perfil | `SPAIN_DEFAULT_CONFIG=y`, `ZYXEL_SSH_DROPBEAR=y` |
| Cifrado config | MD5/propietario con clave **`EncryptKey="MSTC"`** |

Es un HGU **xDSL** (hay `adslstat`, `vtspr`, `w dmt2 set largeD`), no GPON.

---

## 2. Qué contiene el volcado

```
flash_manual.bin           (symlink ROTO → volcado_definitivo/, ya no existe)
filesystem.squashfs        (symlink ROTO)
segundo_fs.bin             (symlink ROTO)
*.extracted/               <- único contenido disponible (binwalk)
```

**Aviso:** los `.bin` originales ya no existen (los symlinks apuntan a
`/home/luis/Desktop/Esp32_uart_router/volcado_definitivo/`, carpeta ausente).
Sólo queda lo que binwalk extrajo. Para analizar el **bootloader** (offset 0) y
la **partición de config viva** hace falta recuperar esos `.bin`.

### Bancos de firmware encontrados (rootfs squashfs)
| Ruta extraída | Build | /etc/passwd |
|---|---|---|
| `flash_manual.bin.extracted/190832/squashfs-root` | 2016-12-09 | admin/1234 |
| `flash_manual.bin.extracted/1ED07F9/squashfs-root` | 2018-01-23 | admin/1234 |
| `filesystem.squashfs.extracted/2B/squashfs-root` | 2016-12-09 | admin/1234 |

Los tres son idénticos en passwd, inittab y ausencia de `ra_menu`/`securetty`.
Offsets (hex) vistos por binwalk: kernels LZMA en `0x6200` y `0x40200`,
rootfs en `0x190832` y `0x1ED07F9` (doble banco típico fw1/fw2).

---

## 3. Vías de acceso (superficie de ataque)

### 3.1 Consola UART — **vía principal, limpia**
`getty 115200` → `login` (BusyBox) → `/etc/passwd` estático ⇒ `admin` / `1234`
= **root** con `/bin/sh`. Sin securetty. Pulsar ENTER (askfirst).

### 3.2 Telnet (23) y SSH (22) — bloqueados por ACL, no por credenciales
`rcS` lanza **siempre** `utelnetd -l /bin/login -p 23` y `dropbear` (p22).
Pero el romfile trae un **firewall por ACL** que sólo admite gestión desde
IPs de Movistar/Telefónica:
```
SSH_22  : 80.58.63.128 , 172.20.25.1 , 172.20.45.1 , 193.152.37.192
Telnet  : entrada equivalente
```
Por eso "los backdoors de los foros por ssh/telnet" **no responden desde tu LAN**:
el demonio está vivo pero el cortafuegos descarta tu origen. Si consigues shell
(3.1), basta borrar/editar esas reglas ACL con `tcapi` y reiniciar el firewall
para abrir telnet/ssh desde la LAN.

### 3.3 Web (Boa, `maceui`) — cuentas `admin`/`supervisor`/`1234`
Passwords en la config viva (cifradas con clave `MSTC`). En el romfile de fábrica
van vacías; en tu equipo las habrá fijado Movistar.

### 3.4 Bootloader TrendChip — plan B (ver §5)

---

## 4. Valoración de tu planteamiento (bootloader / parchear RAM)

Tu instinto de usar el bootloader para parchear direcciones/RAM y "entrar
limpiamente" es una técnica válida, pero aquí es **sobreingeniería**: se reserva
para cuando la consola está realmente tapiada (shell sustituido por menú,
`securetty` bloqueando root, login sin credenciales conocidas…). **Nada de eso
ocurre en este firmware.** La entrada limpia ya existe (admin/1234 → root).

Orden recomendado de menor a mayor esfuerzo/riesgo:

1. **Probar la consola** con `admin`/`1234` (ENTER primero). Coste: 0.
2. Si la consola no da prompt ⇒ mirar **qué imprime el bootloader** al arrancar
   y si deja interrumpir (plan B, §5).
3. Sólo si todo lo anterior falla ⇒ **reflashear** un rootfs modificado
   (p.ej. `inittab` con `::respawn:/bin/sh` sin login, o `init=/bin/sh`).

El parcheo de RAM en caliente desde el bootloader es la última opción, no la primera.

---

## 5. Plan B: bootloader TrendChip (si la consola no entrega shell)

Los SoC TC3262/RT63368 llevan el bootloader "tc"/"ras". Al encender imprime algo
como `Bootbase`, tamaño de RAM y una cuenta atrás tipo *"Press any key..."*.
Opciones habituales una vez dentro de su menú/CLI:
- Arranque por **TFTP** de un kernel/imagen propia (sin tocar la NAND).
- Escritura en NAND de una imagen modificada.
- Fijar/añadir bootargs del kernel con `init=/bin/sh` o `console=ttyS0`.

**Dato que falta para concretar esto:** el volcado del **bootloader** (primeros
~128 KB del flash) y el **log de arranque real por UART**. Con eso identifico la
tecla de interrupción, si está protegido por contraseña y qué comandos ofrece.

---

## 6. Objetivo final: convertirlo en punto de acceso WiFi puenteado a tu LAN

Una vez con shell root (vía §3.1), el plan es config-only (sin recompilar):
1. Deshabilitar WAN/PPPoE y el servidor DHCP del router.
2. Poner las interfaces en **bridge**: WLAN + puertos LAN en `br0`, sin NAT.
3. Dar al `br0` una IP fija dentro de tu LAN (o DHCP de tu red principal).
4. Conectar un **puerto LAN** del MitraStar (no el WAN) a tu switch/router.
5. Configurar SSID/clave WPA2 vía `tcapi` o la web.

Todo esto se hace con `tcapi set/commit` + reinicio de servicios, o desde la web
`maceui` ya con sesión. Detallable en un Informe 02 cuando tengas shell.

---

## 7. Próximos pasos propuestos

- [ ] **Recuperar los `.bin` originales** (symlinks rotos) para poder analizar
      bootloader y la partición de config viva.
- [ ] Capturar y pegar el **log de arranque UART** completo.
- [ ] Probar login de consola `admin` / `1234`.
- [ ] (Con shell) volcar la ACL y la config viva; preparar el modo AP/bridge.
```
```
