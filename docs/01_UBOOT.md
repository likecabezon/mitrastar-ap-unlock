# MANUAL — Bootloader MitraStar HGW-2501GN-R2 (SoC RT63368)
### Ingeniería inversa estática del dump `flash_manual.bin` (2026-12-21)

> Base de todo: `runtime = fileoffset + DELTA`.
> - **U-Boot principal**: DELTA = `0x81F38000` (binario descomprimido `uboot_re/uboot_main.bin`).
> - **Etapa ZHAL/zloader**: DELTA = `0x81F716F8` (reside en flash `0x11908..0x1b848`).

---

## 1. Arquitectura de arranque (3 etapas)

| Etapa | En flash | En RAM (runtime) | Qué es |
|-------|----------|------------------|--------|
| **Stage-0 (stub)** | `0x0..0x6200` (sin comprimir, MIPS BE) | XIP desde `0xBFC00000` | Inicializa DRAM/CPU; descomprime las otras etapas. Cabecera de offsets en `0x10..0x27`. |
| **U-Boot principal** | `0x6200..0x11905` (**LZMA**, 46853→115744 B) | `0x81F38000` | La CLI `u-boot #` con 32 comandos (md, cp, nandrd, zboot…). |
| **ZHAL / zloader** | `0x11908..0x1B848` (sin comprimir) | `0x81F83000`+ | La capa AT `ZHAL>` (26 comandos AT) **y la rutina real de arranque de Linux**. |

**Cabecera flash `0x10`:** `1310 | 6200(LZMA uboot ini) | 6200 | 11905(fin uboot) | 11908(ini ZHAL) | 1B848(fin ZHAL)`.

**Relación entre capas:** el comando `zboot` del U-Boot principal es un **trampolín** que salta a
`0x81F83000` (entrada de la shell ZHAL). `ATGU` (desde ZHAL) devuelve a la CLI `u-boot #`.

---

## 2. Mapa de particiones NAND (del log de arranque)

```
0x00000000-0x00020000  bootloader       (128K)  <- las 3 etapas de arriba
0x00020000-0x00040000  romfile          (config FastLZ; console_passwd/web_passwd vacíos)
0x00040000-0x00190832  Kernel_main      (LZMA, entrada 0x80002000)
0x00190832-0x01230832  Rootfs_main      (squashfs)
0x012279ab-0x0122dfd5  Defcfg_main
0x00040000-0x01d80000  Tclinux_main     (= Kernel_main + Rootfs_main, imagen MAIN)
0x01d80000-0x01ed07f9  kernel           (imagen SLAVE)
0x01ed07f9-0x02f807f9  rootfs           (SLAVE squashfs)
0x02f7daff-0x02f84129  defcfg
0x01d80000-0x03ac0000  tclinux          (imagen SLAVE completa)
0x03ac0000-0x03ae0000  romd
0x03ae0000-0x03b00000  second_romfile
```
Arranque **dual-image**: ATGO comprueba CRC de MAIN y si falla usa SLAVE.

---

## 3. Toolset — comandos del U-Boot principal (`u-boot #`), 32

Tabla `cmd_tbl_t` (20 B/entrada: name, maxargs, repeatable, **func**, usage) en `0x81F541A0`.

| Comando | func | args | Clase | Qué hace |
|---------|------|------|-------|----------|
| `md` | 0x81f3eff0 | 3 | **RAM lee** | memory display (volcar RAM) |
| `mm` | 0x81f3efc4 | 2 | **RAM escribe** | modify auto-incremental |
| `nm` | 0x81f3ef98 | 2 | **RAM escribe** | modify dirección constante |
| `mw` | 0x81f3eca4 | 4 | **RAM escribe** | fill (`mw addr val [count]`) |
| `cp` | 0x81f3e9a4 | 4 | **RAM escribe** | memory copy |
| `cmp` | 0x81f3ead8 | 4 | RAM lee | memory compare |
| `crc32` | 0x81f3e56c | 4 | RAM lee | checksum de un rango RAM |
| `base` | 0x81f3e520 | 2 | util | offset base de direcciones |
| `loop` | 0x81f3e854 | 3 | RAM lee | bucle infinito sobre rango |
| `mtest` | 0x81f3e628 | 4 | **RAM escribe** | test de RAM |
| `go` | 0x81f3d0a0 | 16 | **ejecuta** | salta a `addr` como aplicación |
| `loadx` | 0x81f3ded8 | 3 | **RAM escribe** | **carga binario por XMODEM** (¡clave!) |
| `nandrd` | 0x81f407bc | 3 | NAND lee | `nandrd <src> <len>` (máx <1000 B; dump hex) |
| `nander` | 0x81f405dc | 3 | NAND lee | `nander <dst> <len>` (lee con ECC) |
| `readpg` | 0x81f408bc | 3 | NAND lee | `readpg <page> <len>` |
| `chkmem` | 0x81f40434 | 4 | lee | compara NAND vs DDR |
| `bdinfo` | 0x81f3cf80 | 1 | lee | info de placa |
| `coninfo` | 0x81f3d670 | 3 | lee | info de consola |
| `printenv` | 0x81f3fd70 | 16 | lee | entorno (mínimo: solo bootdelay/baudrate/ethaddr) |
| `version` | 0x81f4025c | 1 | lee | versión del monitor |
| `ping` | 0x81f3f320 | 2 | red | ICMP echo |
| `sleep` | 0x81f3f250 | 2 | util | retardo |
| `echo` | 0x81f40288 | 16 | util | eco |
| `help` / `?` | 0x81f40068 | 16 | util | ayuda |
| `re` | 0x81f4f068 | 1 | **reset** | reinicia la CPU |
| `zboot` | 0x81f3ff60 | 1 | **arranca** | trampolín → `0x81F83000` (shell ZHAL) |
| **`mw` `nm` `mm` `cp` `mtest` escriben RAM** → permitidos (RAM). | | | | |
| **`nandwr` 0x81f40364, `nander`(dst) , `erasepb` 0x81f40a98, `markbb` 0x81f40b80, `writepg` 0x81f409a0 → ESCRIBEN FLASH → PROHIBIDOS** | | | | |

> Nota: `nandrd` NO toma destino RAM; lee página(s) a un buffer interno y vuelca hex a consola
> (limitado a <1000 bytes/llamada). Para volcar la config usamos troceado (ver INFORME_03).

---

## 4. Toolset — comandos AT de la shell `ZHAL>`, 26

Tabla (20 B/entrada: name, **func**, flag_priv, help, 0) en `0x81F8AEE4`.
`flag=0x1000000` ⇒ requiere modo debug/privilegio (EngDebug via `ATEN`).

| AT | func | Priv | Qué hace |
|----|------|------|----------|
| `ATGU` | 0x81f841c8 | no | vuelve a la CLI `u-boot #` |
| `ATGO` | 0x81f84e1c | no | **arranca el kernel Linux** (ver §5) |
| `ATSH` | 0x81f8549c | no | vuelca datos de fabricante en ROM |
| `ATSE` | 0x81f8534c | no | muestra el *seed* del generador de contraseñas (requiere arg = modelo "ZyXEL/…") |
| `ATSP` | 0x81f8441c | no | **"show User Password"**: imprime `[mfr_data+0xA7]` (hasta 8 B) |
| `ATEN` | 0x81f84594 | no | `ATEN <flag>,<pass>` set BootExtension Debug Flag |
| `ATBT` | 0x81f846b0 | no | `ATBT <1|0>` Block0 write enable |
| `ATMB` | 0x81f84c28 | no | `ATMB <seg>` multiboot |
| `ATWZ` | 0x81f85980 | priv | wizard |
| `ATSN` | 0x81f850c0 | priv | **escribe** Serial Number (flash) |
| `ATUP` | 0x81f851dc | priv | **escribe** User Password (flash) |
| `ATWP` | 0x81f84ac0 | priv | **escribe** WPA-PSK key (flash) |
| `ATSW` | 0x81f8427c | priv | show WPA-PSK key |
| `ATMT` | 0x81f844a0 | priv | HTP switch |
| `ATTF` | 0x81f84aa0 | priv | enable tftp server |
| `ATGE`/`ATGI` | 0x81f843dc/0x81f8439c | priv | leer registros switch RTL8368MB / internos |
| `ATDR`/`ATWR` | 0x81f842e8/0x81f8411c | priv | dump / **write** registros switch |
| `ATUB` | 0x81f84fbc | no | **escribe** bootloader (XMODEM→flash) |
| `ATUR` | 0x81f85054 | no | **escribe** firmware router (XMODEM→flash) |
| `ATUW` | 0x81f84ed8 | priv | **escribe** imagen flash (XMODEM→flash) |
| `ATLC` | 0x81f84e5c | priv | **escribe** config por defecto (XMODEM→flash) |
| `ATBR` | 0x81f84bb4 | no | **borra** sector rom file |
| `HELP`/`?` | 0x81f84200 | no | ayuda |

> `[mfr_data]` lo provee `0x81f86130`: lee de NAND a RAM `~0x80020000` y devuelve `0x8003FF00+off`.
> `ATSP` ⇒ campo en `+0xA7`. `ATSH` vuelca todo el bloque (incluye MAC, SN, etc.).

**Read-only seguros a probar:** `ATSH`, `ATSP`, `ATSE <arg>`, `ATSW`, `ATGE`/`ATGI`/`ATDR`.
**A NO tocar (escriben flash):** `ATUP, ATWP, ATSN, ATUB, ATUR, ATUW, ATLC, ATBR, ATWR`.

---

## 5. Flujo de arranque de Linux (ruta `ATGO` / `0x81f84e1c`)

```
ATGO (0x81f84e1c): LEDs/GPIO (0x81f85bd0) → core 0x81f84724
  0x81f84724:
    - mtc0 Status (limpia IE), apaga watchdog (writes 0 a 0xBFB40004/0xBFBF0100/0xBFB50088)
    - "Dual image: checking and selecting FW..."  (CRC main/slave: 0x81f85f20/0x81f863b8)
    - selecciona MAIN o SLAVE
    - 0x81f899c0  : lee la imagen kernel de NAND a buffer
    - 0x81f8a918  : "Uncompressing [LZMA] ..."  descomprime kernel → 0x80002000
                    (a0=dst=0x80002000, a1=0x80600000, a2=0x80700000)
    - jalr 0x80002000  ← SALTA A LA ENTRADA DEL KERNEL
```

**Dirección de entrada del kernel: `0x80002000` (KSEG0).**
**El bootloader NO pasa cmdline** (no hay `bootargs`, ni cadena `console=/root=/init=` en todo
el bootloader). La línea de comandos está **compilada dentro del kernel**:

> `console=ttyS0 rootfstype=squashfs`  (en el kernel descomprimido, offset `0x3F08B4`
> ⇒ runtime `0x803F28B4` una vez cargado en 0x80002000). Tras ella hay padding de ceros:
> hay sitio para añadir ` init=/bin/sh`.

---

## 6. Plan para arrancar Linux a una shell (SOLO RAM, sin tocar flash)

Objetivo: entrar con una shell root sin login, para inspeccionar en vivo y preparar el equipo.

**Problema:** la descompresión del kernel y el salto a `0x80002000` son atómicos dentro de ATGO;
no se puede patchear la cmdline entre medias, y no hay comando de descompresión LZMA suelto.

**Opción A (preferida) — `loadx` de kernel parcheado:**
1. Offline: descomprimir `Kernel_main` (ya hecho: `uboot_re/kernel_main.bin`, 4176992 B), parchear
   la cmdline en `0x3F08B4` a `console=ttyS0 rootfstype=squashfs init=/bin/sh`, guardar.
2. En `u-boot #`: `loadx 0x80002000` → subir el kernel parcheado por XMODEM (≈4 MB, ~8-10 min @115200).
3. `go 0x80002000` (replicando el estado que deja ATGO: IE off, watchdog off, caches flush).
   - Riesgo: `go` puede no replicar exactamente el setup de ATGO. Reversible con power-cycle.

**Opción B — vía credencial:** probar `ATSP`/`ATSE`/`ATSH` por si revelan una contraseña usable
(ver §4). Más barato; a validar dinámicamente.

**Opción C — investigar `ATMB`/EngDebug (`ATEN`)**: puede habilitar un arranque/consola alternativos.

---

## 7. Mapa de memoria RAM (runtime) — referencia rápida

| Rango | Contenido |
|-------|-----------|
| `0x80002000` | entrada del kernel Linux (destino de descompresión) |
| `~0x80020000` | buffer de datos de fabricante (ATSH/ATSP), devuelto como `0x8003FF00+off` |
| `0x80600000 / 0x80700000` | args pasados al descompresor LZMA del kernel |
| `0x81F38000` | U-Boot principal (texto/datos; `0x81F541A0` = tabla de comandos) |
| `0x81F83000` | etapa ZHAL (entrada; `0x81F8AEE4` = tabla AT) |
| `0xBFB40004 / 0xBFBF0100 / 0xBFB50088` | watchdog / reset (periféricos — NO escribir) |
| `0xBFB0008C` | registro leído por el descompresor (periférico) |

---

## 8. Checklist de verificación dinámica (solo lectura)

En `u-boot #`:
- [ ] `version` — confirmar versión del monitor
- [ ] `bdinfo` — DRAM size/base, clocks
- [ ] `md 0x81f541a0 20` — confirmar la tabla de comandos en RAM == análisis estático
- [ ] `md 0x81f38000 8` — confirmar base del U-Boot principal
- [ ] `crc32 0x81f38000 0x1c420` — comparar con el crc del `uboot_main.bin` offline

En `ZHAL>` (tras arrancar / sin ATGU):
- [ ] `ATSH` — datos de fabricante
- [ ] `ATSP` — User Password almacenado
- [ ] `ATSE ...` — seed (probar arg)

> Todo lo anterior es read-only. Ningún comando de escritura en flash se ejecuta sin
> autorización explícita del usuario, nombrándolo.

---

## 9. VERIFICACIÓN DINÁMICA (router en vivo, 2026-12-21) — TODO CONFIRMADO

- `version` → **U-Boot 1.1.5 (Aug 18 2014 - 19:20:56)**. Bootbase V2.08.
- `bdinfo` → memstart `0x80000000`, **memsize `0x08000000` (128 MB)**, ethaddr `E0:41:36:0B:18:38`,
  boot_params `0x8775EFB0`. ⇒ kernel en `0x80002000` encaja.
- `md 0x81f541a0 8` → `81f50670 00000001 00000001 81f3cf80 | 81f50678 81f506f0 00000010 00000001`
  = **coincide EXACTO** con la tabla de comandos estática (bdinfo + go). Base `0x81f38000` ✓.
- `md 0x81f83000` → `27bdffc0 00a02021` = `addiu $sp,-0x40; move $a0,$a1` = **coincide** con la
  entrada de la etapa ZHAL. Mapeo `0x81F716F8` ✓.

### Técnica verificada: llamar handlers AT desde `u-boot #` con `go <func>`
`go 0x81f8441c` (ATSP) → retorna `rc=0x0` y ejecuta el handler. Sirve para TODOS los AT read-only
sin salir de U-Boot (evita re-entrar en ZHAL y arriesgar un autoboot).

### Datos del equipo (ATSP + ATSH)
- **User Password (fábrica, bloque mfr NAND +0xA7): `297f2d9e`**  ← independiente del reset del config
- Serial `S150Y19115979`, MAC `E041360B1838..3F`, Country `D5`
- FW `V1.13(WJI.0)b29`, **Boot Module Debug Flag = 00** (EngDebug OFF; ATEN lo pondría, pero escribe flash)
- Checksums: Kernel `d5e87bb2`, RootFS `73acc6a2`, RomFile `3e82a724`

---

## 10. FASE B — Extracción exhaustiva vía `go <func>` (2026-12-21)

### 10.1 Técnica central: `go <handler>` (verificada)
Desde `u-boot #`, `go 0x<func>` ejecuta cualquier handler AT y **retorna limpio** (`rc=0x0`).
**Bonus:** salta el control de privilegio del dispatcher ZHAL (los AT marcados `priv`/`0x1000000`
se ejecutan igual). Confirmado: `ATSW` (priv) corrió por `go`. ⇒ **todos los AT read-only son
accesibles** sin EngDebug y sin salir de U-Boot.
> AVISO: NO usar `zboot`. Re-entra en ZHAL (`0x81f83000`) y lanza el countdown de autoboot
> (`0x81f880a0`, 4 s); si no se pulsa tecla, **autoarranca Linux (ATGO)** y se pierde U-Boot.

### 10.2 Tools de RAM (verificados en vivo, direcciones ABSOLUTAS, `base`=0)
| Comando | Sintaxis | Comprobado |
|---------|----------|-----------|
| `md` | `md <addr> <n_words>` | lee n palabras de 32 bits |
| `mw` | `mw <addr> <val32> <n_words>` | **escribió** `deadbeef`×4 en `0x80f00000` ✓ |
| `cp` | `cp <src> <dst> <n_words>` | copió 4 palabras ✓ |
| `cmp` | `cmp <a> <b> <n_words>` | compara |
| `crc32`| `crc32 <addr> <len>` | (no imprime valor por serie; usar con cuidado) |
| `base` | `base [off]` | offset global de direcciones (=0) |
> Zona de scratch segura usada: `0x80F00000` (lejos de U-Boot `0x81F38000` y del kernel `0x80002000`).

### 10.3 Datos en vivo extraídos (todo read-only)
- **ATSP** → `User Password: 297f2d9e`
- **ATSH** → FW `V1.13(WJI.0)b29` · Bootbase `V2.08 08/18/2014` · Modelo `HGW-2501GN-R2` ·
  Serial `S150Y19115979` · MAC `E041360B1838..3F` (8) · Country `D5` · **EngDebugFlag `00`** ·
  Checksums Kernel `d5e87bb2` / RootFS `73acc6a2` / RomFile `3e82a724`
- **ATSW** → `WPA PSK Key:` **vacía** (reset de fábrica)
- **ATSE** → `ERROR` (challenge-response, requiere arg correcto + generador externo)

### 10.4 La credencial `297f2d9e`
- Es la **User Password de fábrica** en el bloque MRD (NAND mtd0, offset `0xA7`), gestionada por
  el bootloader (`ATSP` lee, `ATUP` escribe). **Sobrevive al reset** del romfile.
- El firmware Linux (`cfg_manager`) lee de la MRD solo CountryCode/modelId/chipId/SerialNumber
  (`MRDread`, `getSerialNumFromMRD`); **no se halló que use este password para el login de consola**
  (la consola usa `console_passwd` del config → vacío → `mstcMSTC`, ver INFORME_03).
- Conclusión: `297f2d9e` es casi seguro la **contraseña tipo pegatina / supervisor web** de fábrica.
  Su uso efectivo SOLO se confirma arrancando Linux y probándola (web descartada por el usuario;
  consola pendiente del asunto `/etc/usertty`).

### 10.5 Algoritmo del generador de contraseñas (ATSE/ATEN) — RE completa
```
# ATSE muestra un SEED aleatorio de 24 bits (challenge).  ATEN valida así:
count = mrd[0x4d] & 7                      # byte de la MAC
v = (seed24 + 0x10f0a563) & 0xffffffff
for _ in range(count): v = rotr32(v, 1)    # rotación derecha
expected = v ^ seed24                       # <- contraseña que espera ATEN
# ATEN <flag>,<expected>  activa EngDebug  (flag: 1 o 2)
```
> **ATEN ESCRIBE FLASH**: su rutina final `0x81f860b4` borra+escribe la MRD
> ("Can't erase/write MRD Data in flash") ⇒ **PROHIBIDO** bajo la restricción solo-RAM.
> Además, el EngDebugFlag en RAM no afectaría a un Linux que lo lee de NAND.

### 10.6 Resto de comandos AT (clasificación final)
- **Read-only (seguros por `go`)**: `ATSP, ATSH, ATSW, ATSE<arg>, ATGE<reg>, ATGI<reg>, ATDR`.
- **Arranque/ctrl**: `ATGU`(→u-boot#), `ATGO`(boot Linux), `ATMB <s>`(countdown autoboot), `ATBT <1|0>`(Block0 wp).
- **ESCRIBEN FLASH — PROHIBIDOS**: `ATEN, ATUP, ATWP, ATSN, ATUB, ATUR, ATUW, ATLC, ATBR, ATWR`.

### 10.7 Estado para el plan de shell (sigue en pie, solo-RAM)
`loadx 0x80002000` (kernel parcheado con `init=/bin/sh` en off 0x3F08B4) + `go 0x80002000`.
RAM confirmada como escribible (`mw`/`cp`). Pendiente: preparar el binario y evaluar el setup de
caché que necesita el salto.

---

## 11. ✅ REPRODUCCIÓN COMPLETA — shell root por RAM (sin tocar flash)

**Logrado 2026-12-21.** Da una shell root en ttyS0 sin login y sin escribir nada en flash.
Log de arranque de referencia: `logs/boot_patched_kernel.log`.

### Prerrequisitos (hardware/host)
- Jumpers soldados al UART debug (ttyS0, **115200 8N1**) → `/dev/ttyUSB0` (con `chmod 666`).
- Host con Python3 + `pyserial`, y `capstone` para el RE.

### Artefactos durables (ya generados)
- `uboot_re/kernel_patched.bin` — kernel SLAVE descomprimido con cmdline parcheada.
- `tools/make_patched_kernel.py` — lo regenera desde `flash_manual.bin`.
- `tools/xsend.py` — emisor XMODEM-1K/CRC (pyserial).

### Paso 0 — (re)generar el kernel parcheado si hiciera falta
```
python3 tools/make_patched_kernel.py flash_manual.bin uboot_re/kernel_patched.bin
# cmdline: console=ttyS0 rootfstype=squashfs init=/bin/sh   (parche en offset 0x3F08B4)
```

### Paso 1 — entrar en U-Boot
1. Encender el router e **interrumpir el autoboot** (pulsar tecla) → prompt `ZHAL>`.
2. `ATGU` → prompt `u-boot #` (U-Boot real, 32 comandos).
   > El entorno no tiene bootcmd/bootargs; el arranque está cableado (ATGO). `go` NO verifica
   > integridad; el kernel NO lee argv (fw_arg es dead-store) → hay que parchear la imagen.

### Paso 2 — cargar el kernel parcheado a RAM (XMODEM)
Con NADA leyendo `/dev/ttyUSB0` (matar cualquier `cat`/picocom):
```
python3 tools/xsend.py uboot_re/kernel_patched.bin /dev/ttyUSB0 --loadaddr 0x80002000
```
`xsend.py` manda `loadx 0x80002000`, espera la `'C'` y transfiere (~8 min @115200, 0 reintentos).
Fin: U-Boot imprime `## Total Size = 0x003fbc60 = 4176992 Bytes`.

### Paso 3 — marcar imagen y verificar (opcional pero recomendado)
```
mw.b 0x80001fff 01 1        # imagen SLAVE (kernel monta mtdblock7 = rootfs slave)
md 0x80002000 4             # debe ser: 0800194c 00000000 00000000 00000000
md 0x803f28b4 12            # debe mostrar: console=ttyS0 rootfstype=squashfs init=/bin/sh
```

### Paso 4 — saltar al kernel
```
go 0x80002000
```
Arranca **Linux 2.6.36**, monta el squashfs (RO) y, por `init=/bin/sh`, da prompt **`#`** root.
`/proc/cmdline` muestra `... console=ttyS0 rootfstype=squashfs init=/bin/sh`.

### Notas importantes
- Todo en **RAM volátil**: si se corta la corriente, repetir desde el Paso 2.
- **Flash intacta** en todo el proceso.
- Como `init=/bin/sh`, **`rcS` NO corre** → no hay `/tmp/etc`, ni `/etc/passwd`, ni red configurada.
  busybox es mínimo (sin `id`, `tr`…). Para un entorno usable: `mount -t proc proc /proc`,
  `mount -t sysfs sysfs /sys`, montar `/tmp` (tmpfs), etc.
- Direcciones clave: kernel entry `0x80002000`, cmdline `0x803F28B4`, flag imagen `0x80001FFF`.
- Credencial de fábrica (bootloader, `ATSP`): `297f2d9e` (no usada por el login de consola).
