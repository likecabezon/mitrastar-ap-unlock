# 04 — Automatización (orquestador + perfiles)

Todo RAM, **sin escritura de flash**. Herramientas en `../tools/`, perfiles en `../profiles/`.

## Orquestador: `tools/router.py`

Lleva el equipo a una **etapa** y, opcional, aplica un **perfil**. Carga lenta/fiable (XMODEM @115200).

```
python3 tools/router.py /dev/ttyUSB0 --stage {hal|uboot|os-raw|os-config} \
    [--profile NAME] [--reset {none|watchdog|uboot-re}] [--log logs/x.log] \
    [--kernel uboot_re/kernel_patched.bin] [--image 1]
```

### Etapas (`--stage`)
| Valor | Deja el equipo en | Notas |
|---|---|---|
| `hal` | `ZHAL>` | bootbase/HAL crudo |
| `uboot` | `u-boot #` | U-Boot crudo (31 cmds) |
| `os-raw` | shell `#` | Linux `init=/bin/sh` sin configurar |
| `os-config` | shell `#` + perfil | aplica `--profile` tras arrancar |

### Reset (`--reset`) — volver a frío sin tocar el power
| Valor | Qué hace |
|---|---|
| `none` | usa el estado actual (detecta el prompt) |
| `watchdog` | **NO funciona** con `init=/bin/sh` (reconfirmado 2027-01-01): hay que cortar la corriente. Ver docs/07 §3 |
| `uboot-re` | desde `u-boot #`: comando `re` |

El autoboot se interrumpe solo con `ESC`+`CR` (verificado). La consola vuelve a 115200 tras resetear.

### Navegación entre etapas (implementado en `router.py`)
- OS→HAL/U-Boot: requiere power-cycle físico (lanzar antes `router.py`, que queda a la espera) + interrumpir autoboot.
- ZHAL>→u-boot #: `ATGU`.
- u-boot #→OS: `loadx` kernel + `mw.b 0x80001fff <img>` + `go 0x80002000`.

## Perfiles: `profiles/<NAME>/`

Un perfil es **configuración como código**, con parte de PC y parte de router:

```
profiles/<NAME>/
  device.sh   # comandos que se ejecutan EN EL ROUTER (por serie, linea a linea). TODO en RAM.
  host.sh     # (opcional) se ejecuta EN TU PC antes; recibe $PROFILE_DIR y $DEV.
              #   patron: servir ./files por HTTP (python3 -m http.server) para que el
              #   router baje binarios con 'wget' por el cable aislado.
  files/      # binarios/configs extra a empujar al router (pull por LAN)
  README.md   # que hace
```

- **Texto/config pequeño:** se escribe directo en `device.sh` (heredocs/echo) — va por serie.
- **Binarios nuevos (MIPS):** se sirven desde `files/` por HTTP y el router los baja con `wget`
  (busybox **no** tiene `base64`/`scp`, por eso binarios NO van por serie; van por LAN).
- Red siempre **aislada** (cable directo PC↔router, IP estática, sin DHCP/forward). Ver doc 02 §10.

### Perfil de ejemplo: `ssh-lan`
Monta vfs, crea cuenta root (password `root`) en `/tmp/etc`, levanta `eth0=10.0.0.2`,
arranca `dropbear` → `ssh root@10.0.0.2`. Es **plantilla a validar en vivo**.

## Scripts de apoyo
- `tools/xsend.py` — emisor XMODEM-1K/CRC suelto (`loadx`).
- `tools/make_patched_kernel.py` — regenera `uboot_re/kernel_patched.bin` desde `flash_manual.bin`.
- `tools/auto_boot_shell.py` — versión inicial (carga+go+setup con `postboot.cmds`); `router.py` la generaliza.

## Modos de carga rápida (FUTURO, con flags)
Hoy: solo `loadx`/XMODEM @115200 (~8 min por los 4 MB del kernel). Palancas pendientes:
- `--baud` alto (único acelerador serie; U-Boot no tiene YMODEM ni TFTP). Riesgo bajo: reset→115200.
- kernel LZMA + stub auto-extractor MIPS (~1.4 MB → ~3 min).
Recordatorio: el rootfs NO viaja por el cable (se monta de flash); solo el kernel. Y la iteración
de config NO requiere recargar el kernel: se hace en caliente en Linux / por LAN.

---

## Arquitectura del INICIADOR por capas (modos de arranque + base compartida)

Decidido 2026-12-22. El iniciador (`router.py`) es el "cargador" de nuestro sistema y ofrece
**modos de arranque** que cada perfil elige; las capacidades comunes viven en el NÚCLEO, no se
duplican por perfil:

```
                 ┌───────────────────────── INICIADOR (router.py) ─────────────────────────┐
  modos (stage): │  hal  │  uboot  │  os-raw  │  os-base  │  (futuro) os-alt                 │
                 │                              │  os-raw + base-env compartido:             │
                 │                              │   - /tmp ramfs + /etc + mgmt IP            │
                 │                              │   - utelnetd: shell root por LAN <- MGMT   │
                 │                              │   - wget/tftp: el router TIRA ficheros     │
                 └──────────────────────────────────┬────────────────────────────────────────┘
                                                     │  (todos los perfiles heredan esto)
                     ┌───────────────────────────────┼───────────────────────────────┐
                 PERFIL ap-extender            PERFIL ssh-lan              PERFIL <custom>
                 (solo su device.sh)          (gestion)                    (su device.sh)
```

- **La gestion por LAN va en el NÚCLEO (modo `os-base`), compartida.** Todo perfil custom la hereda.
  (Decision del usuario; correcta.)
- **`os-alt` (futuro):** el iniciador carga un OS/initramfs mínimo y estándar a RAM muy rápido, levanta
  red+SSH, y deja que el perfil custom cargue por LAN un stack/OS más complejo y lo lance. Esto da a
  cada custom un entorno estándar de arranque rápido sin reinventarlo.
- Cada **perfil** declara su `base_mode` (os-raw | os-base | os-alt) + `device.sh` (+ `host.sh`/`files/`).
- Regla: binarios nuevos (MIPS) NO por serie (no hay base64) → por LAN (wget/tftp) una vez en `os-base`.

### os-base / gestión: VALIDADO 2026-12-22
- **Shell de gestión por DEFECTO = SSH cifrado** (dropbear estático recompilado, ver §"Cargador robusto").
  Validado en vivo: `ssh -i config/ssh/id_router -p 2222 root@192.168.1.250` → shell root por LAN cifrada.
  El `dropbear` del **firmware** (2014.66) sí SEGFAULTA (`Aiee, segfault!` en userauth) → por eso se usa
  el `dropbearmulti` recompilado que el router baja por http.
- **`utelnetd` = telnet OPCIONAL** (`--telnet`): `/usr/bin/utelnetd -p 23 -l /bin/sh -d`. Sin cifrar →
  SOLO LAN de confianza. También probado en vivo.
- **Carga de ficheros = el router tira del host**: `wget http://PC:puerto/f -O /tmp/f` (o `tftp`).
  OJO con el **firewall del PC** (bloquea entrada desde la LAN): abrir el puerto http (`sudo ufw allow 8080/tcp`).
- router.py: `--stage os-base` (kernel 8 min → prep_rootfs → gestión). Flags: `--mgmt-ip`, `--mgmt-mask`,
  `--mgmt-gw`, `--ssh-port`, `--telnet-port`, `--host-ip`, `--http-port`, `--mgmt ssh|telnet|none`, `--telnet`.

### Cargador ROBUSTO + SSH de serie: VALIDADO 2026-12-22
`router.py --stage os-config --profile ap-extender` lleva automáticamente de frío a AP con **SSH de
serie**, en este orden (robustez clave aprendida a base de bugs):
1. **`to_uboot` robusto** (`zhal_to_uboot`): al llegar a `ZHAL>` (que **inunda el menú de ayuda** a cada
   tecla/CR) hay que dejar amainar el flood, **limpiar el buffer** y mandar `ATGU` LIMPIO, confirmando
   `u-boot #`/`Application terminated`, con reintentos. Si no, el `ATGU` se pierde en la inundación.
2. **`sync_uboot`** antes de cada `go` (el `go` se tragaba en el getc() del handshake de baud).
3. **`prep_rootfs`** por **comandos directos** (no script empujado): la raíz es **squashfs RO**, así que
   hay que montar `/tmp` ramfs + `/proc` + `/sys` + `/dev/pts` y `cp -a /usr/etc /tmp` **ANTES** de
   empujar cualquier script (si no, `cat > /tmp/x` falla por RO). Carga módulos base (module_sel…raeth).
4. **Perfil ANTES que la gestión**: `device.sh` del AP mete `eth0` en `br0` **sin IP**; por eso la IP de
   gestión y el daemon van **después** del perfil, y la IP se asigna a **`br0`** (si hay bridge) o `eth0`.
5. **SSH de serie** (dropbear estático MIPS por http) con dos requisitos aprendidos:
   - **No existe usuario `root`** en `/etc/passwd` del firmware (superusuario = `admin`, uid 0). Dropbear
     rechaza el login (`nonexistent user`). El cargador **añade `root:x:0:0:root:/tmp/root:/bin/sh`** a
     `/etc/passwd` (=`/tmp/etc/passwd`, ramfs escribible) y la clave va a `/tmp/root/.ssh/authorized_keys`.
   - El dropbear del **firmware** (2014.66) segfaulta → se usa `profiles/ssh-lan/files/dropbearmulti`
     (cross MIPS BE estático). Validado: `ssh -i config/ssh/id_router -p 2222 root@192.168.1.250`
     → `Pubkey auth succeeded for 'root'`, shell root por LAN cifrada.
6. **`telnet` opcional** (`--telnet` o `--mgmt telnet`): `utelnetd -p 23 -l /bin/sh`.

Bug corregido de paso: `push_and_run_script` devolvía **bytes** y `d.out()` hacía `bytes+str` →
`TypeError`; ahora devuelve `str`. (`--with-base` quedó **obsoleto/no-op**: `os-config` monta
prep+gestión siempre.)

**Robustez del wget/http (SSH):** en un arranque limpio el `wget` del router puede bajar **0 bytes** si
el http del PC no está sirviendo/alcanzable en ese instante (timing de bind o firewall `8080`) → dropbear
no arranca y el SSH queda rechazado sin avisar. Mitigado: `serve_ssh_files` hace **bind a `0.0.0.0`** y
**espera a que el http responda** antes de empujar; el script de gestión reintenta el `wget` **×5 con
verificación de tamaño** y, si falla, imprime **`ERR_MGMT`** y **no arranca dropbear** sobre un binario
vacío (`router.py` lo detecta → `rc=5` + aviso para abrir el 8080). Para reintentar **sin power-cycle ni
recargar kernel** sobre el shell ya vivo: `python3 tools/router.py /dev/ttyUSB0 --only-mgmt`.

### Preflight de requisitos del PC (`--check` / `--fix`)
`tools/preflight.sh` (y `router.py --check`) verifica los requisitos del **HOST** (no toca el router) y,
con `--fix`, los arregla con `sudo`. Comprueba: (1) python3 + **pyserial**; (2) `/dev/ttyUSB0` existe y es
escribible (grupo `dialout` o `chmod`); (3) **ufw**: `8080/tcp` permitido si el firewall está activo;
(4) puerto 8080 libre; (5) el PC tiene la `--host-ip` (la que el router usa para el `wget`); (6) ficheros:
`uboot_re/kernel_patched.bin`, `profiles/ssh-lan/files/dropbearmulti`, `config/ssh/id_router(.pub)`.
Imprime el **comando de arreglo** por cada ítem y un resumen OK/warn/fallo (rc≠0 si hay fallo).
```
python3 tools/router.py /dev/ttyUSB0 --check          # solo informar
python3 tools/router.py /dev/ttyUSB0 --check --fix     # arreglar con sudo
tools/preflight.sh [--dev DEV] [--http-port N] [--host-ip IP] [--fix]   # standalone
```

### Puerto INTERNET para red privada/aislada (idea)
El puerto WAN puede ser un **segmento L2 separado** (no unido a `br0`), con su propia subred e incluso
su **propio SSID** (multi-BSSID `ra1`, bridge `br1`=ra1+WAN), totalmente aislado de la LAN de casa.
Requiere configurar la VLAN del switch (ethcmd/registros). Para un **VPN cifrado** real falta tooling
(kernel 2.6.36 + busybox sin wireguard/openvpn): habria que cargar un binario MIPS por LAN (fast-load)
y ejecutarlo. Resumen: segmento aislado = factible ya; túnel cifrado = más adelante con binario extra.
