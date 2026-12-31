# INFORME 03 — Acceso al router MitraStar HGW-2501GN-R2 (Movistar) para uso como AP

**Fecha:** 2026-12-21 (sesión UART en vivo + análisis offline del firmware)
**Objetivo:** desbloquear el equipo para usarlo como punto de acceso WiFi puenteado a la LAN.
**Estado corto:** ✅ Acceso total al **bootloader U-Boot** logrado. ✅ Config del router **descifrable/legible offline** (FastLZ, no cifrado). ❌ Contraseña de **consola Linux** aún sin resolver (ver §6-7). Plan para cerrarlo en §8.

---

## 1. Datos del equipo (comando `ATSH` en vivo)

| Campo | Valor |
|---|---|
| Modelo | **HGW-2501GN-R2** (MitraStar) |
| MAC (First) | **E0:41:36:0B:18:38** |
| Serial | S150Y19115979 |
| Bootbase | V2.08 (18/08/2014) |
| Firmware | V1.13(WJI.0)b29 / ES_113WJI0b29 |
| SoC | RT63368 (MIPS BE), 128 MB RAM, NAND Toshiba 64 MB |
| Checksums | Kernel d5e87bb2 · RootFS 73acc6a2 · RomFile 3e82a724 |

---

## 2. Acceso al bootloader (REPRODUCIBLE, es la vía de oro)

1. Dejar la terminal serie grabando **antes** de dar corriente:
   `screen -L -Logfile logs/uboot_$(date +%s).log /dev/ttyUSB0 115200`
2. Enchufar y, en `Hit any key to stop autoboot: 4 3 2 1 0`, **pulsar ENTER** repetidamente.
3. Aparece el menú AT con prompt **`ZHAL>`**.
4. Teclear **`ATGU`** → cae al **U-Boot real completo**: prompt **`u-boot #`**.

> `ATSE` (seed para la password de `ATEN`/EngDebug) da **ERROR** con y sin argumento de modelo, y `EngDebugFlag=00`. **No hace falta**: `ATGU` ya da U-Boot completo, que es más potente.

### Comandos U-Boot disponibles
- Lectura: `md` `mm` `nm` `cmp` `crc32` `nandrd <src> <len>` `readpg` `nander` `printenv` `bdinfo` `version`
- **Escritura (RIESGO)**: `mw` `cp` `nandwr <dst> <src> <len>` `writepg` `erasepb <block> <num>` `markbb`
- Carga/boot: `loadx` (xmodem a RAM) · `go` · **`zboot`** (arranca Linux)
- `printenv`: entorno mínimo (bootdelay=5, baudrate=115200, ethaddr…). **No hay `setenv` ni `bootargs`** → no se puede inyectar `init=/bin/sh` por entorno. El cmdline (`es=1 console=ttyS0 rootfstype=squashfs`) lo fija la capa ZHAL y el kernel va LZMA-comprimido (no parcheable en claro).
- `bdinfo`: memstart 0x80000000, memsize 0x08000000 (128MB).

### Volver a arrancar el sistema
Desde `u-boot #`: **`zboot`** (arranca la imagen Slave, ~90 s hasta `Login:`).

---

## 3. Conexión serie (host Linux del usuario)

- Puerto **`/dev/ttyUSB0`**, 115200 8N1, `chmod 666` (acceso sin sudo).
- Interacción no-interactiva usada en el análisis:
  - Lector en 2º plano: `cat /dev/ttyUSB0 > captura.txt &`
  - Enviar: `printf 'COMANDO\r' > /dev/ttyUSB0`

---

## 4. Mapa de particiones NAND (del log de arranque)

| Partición | Offset NAND | Contenido |
|---|---|---|
| `romfile` | 0x20000–0x40000 | **Config activo** (running) |
| `Tclinux_main` | 0x40000–0x1d80000 | Kernel+rootfs **Master** (squashfs en file 0x1908F2) |
| `tclinux` | 0x1d80000–0x3ac0000 | Kernel+rootfs **Slave** (squashfs en file 0x1ECF8B9) — **es el que arranca** |
| `second_romfile` | 0x3ae0000–0x3b00000 | Config secundario/backup |

`flash_manual.bin` (64 MiB exactos, sin OOB) mapea 1:1: la partición romfile = file offset 0x20000.
Master y Slave rootfs son **idénticos** (mismo busybox, mismo `/usr/etc/passwd`, mismo romfile).

---

## 5. Config del router: FastLZ (NO cifrado) — legible y editable offline

- Formato: cabecera ASCII `<compressed len=N>` + 16 bytes de cabecera binaria (0x28–0x37) + **stream FastLZ nivel 1** que empieza en el byte **0x38**.
- Descompresor (verificado, produce el XML completo de 90901 bytes):
  ```python
  def fastlz1(data, maxout):
      ip=0; op=bytearray(); ctrl=data[ip]&31; ip+=1
      while True:
          if ctrl>=32:
              length=(ctrl>>5)-1; ofs=(ctrl&31)<<8
              if length==6: length+=data[ip]; ip+=1
              ref=len(op)-ofs-data[ip]-1; ip+=1
              for _ in range(length+3): op.append(op[ref]); ref+=1
          else:
              cnt=ctrl+1; op+=data[ip:ip+cnt]; ip+=cnt
          if ip>=len(data) or len(op)>=maxout: break
          ctrl=data[ip]; ip+=1
      return bytes(op)
  # stream = romfile_main.bin[0x38:0x38+26113]
  ```
- `EncryptKey="MSTC"` (clave declarada; el contenido NO está cifrado, solo comprimido).
- **Hallazgo:** el config volcado está en **estado de fábrica / wizard pendiente**: `web_passwd=""`, `console_passwd=""`, WiFi `PreSharedKey=""`, `first_access="1"`, `wizard="1"`. Es decir, NO contiene credenciales provisionadas por Movistar.
- Cuentas (`<Account> <Common EncryptKey="MSTC"/>`): `Entry0 username="1234"`, `Entry1 username="admin"`, `Entry2 username="supervisor"` — las tres con `web_passwd=""` y `console_passwd=""`.
- El checksum de cabecera (p.ej. `ca8f9e24`) **no** es CRC32 ni suma simple del stream/XML → algoritmo propio (`updateRomfileChecksumAndVersion` en `cfg_manager`). **Pendiente de RE** para poder reescribir el config (ver §8).

---

## 6. Cómo funciona el login de consola (ingeniería inversa de binarios)

- `inittab`: `::askfirst:/sbin/getty -L ttyS0 115200 vt100` → getty (busybox) → **busybox `login`** → autentica contra **`/etc/passwd`** (`/etc` → `/tmp/etc`, tmpfs).
- `busybox` está **parcheado** (importa `libtcapi.so.1`: `tcapi_get/set/commit`, strings `console_passwd`, `/etc/passwd.conf`; mensaje propio `Authorization failed after trying 3 times!!!`).
- `correct_password` (0x469990) es estándar: `crypt(entrada, hash_guardado)` y compara con el hash de `/etc/passwd` (MD5-crypt `$1$`). Hash vacío = login sin contraseña.
- **`/usr/etc/passwd` estático** (Master y Slave): `admin:$1$$iC.dUsGpxNNJGeOm1dFio/:0:0:root:/:/bin/sh`. Verificado: ese hash = **crypt("1234")**. Pero `/etc`=tmpfs, así que este fichero se **regenera** en arranque.
- `cfg_manager` (no stripped, con símbolos) genera `/etc/passwd`:
  - `account_write` (0x47c41c): formato de línea `username:HASH:0:0:root:/:/bin/cmdsh` (shell restringido `cmdsh`) o `/bin/sh`. HASH = `crypt(console_passwd, "$1$")`.
  - **Si `console_passwd` está vacío → sustituye por la literal `mstcMSTC`** y la cifra (branch 0x47cafc→crypt).
  - Cuenta cableada condicional **`telefonica` / `telefonica`** (uid 0, `/bin/cmdsh`) cuando un flag `WanSecurity`=="1".
  - Cuenta samba `samba` con password `1234` (uid 500), y otra con `mstcMSTC`.
  - `account_boot` (0x47d688) solo normaliza el config (lee console_passwd/web_passwd, compara con `1234`, `setAttrValue`), **no** escribe `/etc/passwd` ni usa `crypt`.
- El bloque de rcS que pondría `console_passwd=1234` está dentro de `TTNET_UNLOCK_FIRMWARE` **y** exige `CustomerSoftwareVersion=="1.02(VBA.0)E0"`; el nuestro es `1.13(WJI.0)b29` → **no se ejecuta**.

---

## 7. Pruebas de login EN VIVO (todas fallan) y misterio abierto

Probadas por consola sobre el equipo arrancado (imagen Slave):

| Usuario | Contraseña | Resultado |
|---|---|---|
| admin | (vacío) | Login incorrect |
| admin | 1234 | Login incorrect |
| admin | mstcMSTC | Login incorrect |
| admin | admin | Login incorrect |
| 1234 | mstcMSTC | Login incorrect |
| 1234 | 1234 | Login incorrect |
| supervisor | supervisor | Login incorrect |
| telefonica | telefonica | Login incorrect |

**Contradicción sin resolver:** el config vivo tiene `console_passwd=""` y el passwd estático sería `1234`, pero el `/etc/passwd` **efectivo** en `/tmp/etc` no corresponde a ninguno de los valores derivables offline (ni vacío, ni 1234, ni mstcMSTC, ni telefonica). Falta observar el `/tmp/etc/passwd` **real** del equipo vivo, que no se puede leer sin shell (está en tmpfs/RAM) ni se alcanza U-Boot sin reiniciar.

Hipótesis a comprobar (§8): (a) el config vivo ACTUAL difiere del volcado y tiene un `console_passwd` real; (b) `cfg_manager` escribe el passwd por una ruta aún no identificada (`login_main` parcheado se llama vía GOT, no localizado); (c) hay un paso que copia/transforma a `/tmp/etc/passwd` distinto.

---

## 8. Plan para cuando vuelvas (requiere que puedas dar/quitar corriente)

El router quedó **arrancado** (en `Login:`). Para volver a U-Boot hay que **apagar/encender** e interrumpir el autoboot (§2).

### Experimento decisivo (confirmar la contraseña real)
1. Power-cycle → U-Boot (`u-boot #`).
2. **Volcar el config vivo ACTUAL** (solo lectura): `nandrd 0x20000 0x20000` (o `readpg`), capturar por serie, y descomprimir con el FastLZ de §5. Leer el `console_passwd`/`web_passwd` reales de AHORA (quizá difieren del volcado viejo).

### Ruta A — Reescribir el config con credenciales conocidas + modo AP (potente, requiere escritura NAND)
- Offline: descomprimir config → editar XML (`console_passwd`/`web_passwd` a un valor conocido; además poner bridge/AP: desactivar WAN/PPPoE, LAN IP fija, DHCP off) → **recomprimir FastLZ + recomputar checksum** (RE pendiente de `updateRomfileChecksumAndVersion`) → `nandwr` sobre partición `romfile`.
- Reversible: tenemos `flash_manual.bin` completo y la partición `second_romfile` de respaldo.

### Ruta B — Interfaz web (cero riesgo, PROBAR PRIMERO)
- Como el config está en estado de fábrica (`web_passwd=""`, wizard pendiente), conectar Ethernet, PC en 192.168.1.x, abrir `http://192.168.1.1` y probar `admin` con contraseña vacía o la de la **pegatina**. Si entra, configurar bridge/AP desde la web (y de paso leer/fijar credenciales).

### Ruta C — Shell root por U-Boot
- Más invasiva; el kernel va comprimido y no hay `setenv`, así que inyectar `init=/bin/sh` no es trivial. Última opción.

---

## 9. Notas

- Anomalía de tooling (benigna): un script de análisis se llamó `dis.py` y tapaba el módulo estándar `dis` de Python (lo importa `capstone` vía `inspect`), provocando reejecuciones raras. Renombrado. No es malware.
- Credenciales/curiosidades halladas en binarios (no funcionaron como login de consola, documentadas por si sirven en web/telnet): `mstcMSTC`, `telefonica/telefonica`, samba `1234`.
- Telnet(23)/SSH están tras ACL de Movistar (no entran desde LAN) — ver informes 01/02.

---

## SESIÓN 2026-12-21 (tarde) — ORIGEN DEL /etc/passwd VIVO (RE estática)

### Pregunta resuelta: ¿de dónde sale el fichero de credenciales en RAM?
**100% de NAND. No hay fuses/OTP ni registros de periférico implicados.**
Verificado: ni `cfg_manager` ni `busybox` leen `/dev/mem`, efuse u OTP para
credenciales (solo `/dev/mtd*` para flash; `dotp/totp` = contadores de paquetes).

`/etc` → symlink a `/tmp/etc` (tmpfs, RAM). Nace de **dos fuentes NAND**, en orden:
1. **Esqueleto**: `rcS:20` → `/bin/busybox cp -a /usr/etc /tmp`. Copia el
   `/usr/etc/passwd` estático del squashfs = `admin:$1$$iC.dUsGpxNNJGeOm1dFio/:0:0:root:/:/bin/sh`
   = **crypt("1234")**.
2. **Regeneración**: `rcS:71` → `cfg_manager &`. Lee las entradas `Account_Entry*`
   del **romfile (NAND @0x20000)** vía tcapi y, con `account_write`, reescribe
   líneas `usuario:HASH:0:0:root:/:/bin/cmdsh` (o `/bin/sh`), HASH=`crypt(console_passwd,"$1$")`.

### account_write @0x47c41c — lógica exacta de la contraseña (verificada)
- `lw $a0,4($s3)` = puntero a `console_passwd`; `lbu $v0,($a0)`; `beqz $v0,0x47cafc`.
- **console_passwd vacío** (0x47cafc): `$a0='mstcMSTC'` → salta a `crypt` →
  `crypt("mstcMSTC","$1$")`. Es decir, con `console_passwd=""`, la contraseña de
  TODAS las cuentas pasa a ser literalmente **`mstcMSTC`**.
- console_passwd no vacío: `crypt(console_passwd,"$1$")`.
- Cuentas en el config dumpeado: Entry0 `1234`, Entry1 `admin`, Entry2 `supervisor`,
  las tres con `console_passwd=""` y `<Common EncryptKey="MSTC" />`.

### login_main de busybox (parcheado por MitraStar) — HALLAZGO CLAVE
- `correct_password`@0x469990 = estándar: `crypt(tecleado)` vs `pw->pw_passwd`, `strcmp`.
- **login_main abre `/etc/usertty` (fopen, 0x4506e4) y lo recorre con `fgetpwent`**
  como base de cuentas (no getpwnam directo sobre /etc/passwd).
- Si `/etc/usertty` NO abre → sintetiza usuario `"UNKNOWN"` con passwd `"!"` →
  **ningún login de consola puede tener éxito**.
- `/etc/usertty` NO existe en el squashfs y NADIE lo crea (ni rcS ni cfg_manager).
  → Hipótesis fuerte, A CONFIRMAR EN VIVO: tras el reset de fábrica, la consola
  rechaza cualquier credencial porque no hay fichero de cuentas que leer.
  (Contrasta con memoria "consola admin/1234"; la rama usertty hay que confirmarla
  empíricamente — posible lectura invertida de delay-slot o usertty creado bajo
  condición no alcanzada.)

### Conclusión operativa
Tanto `admin/1234` (estático) como `admin/mstcMSTC` (predicho) fallaron en vivo.
Por tanto: o la NAND viva difiere de nuestro dump, o el `/etc/passwd`/`usertty`
vivo está vacío. **Resolución limpia y SIN escribir flash**: arrancar Linux desde
U-Boot con `init=/bin/sh` (setenv en RAM, SIN `saveenv`) → root inmediato sin login;
leer en vivo `/etc/passwd`, `/etc/usertty`, el config, y configurar modo AP.
Primer paso en U-Boot: `printenv` (solo lectura) para ver `bootcmd`/`bootargs`.
