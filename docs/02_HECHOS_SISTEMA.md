# 02 — Hechos del sistema (datos brutos verificados en vivo)

Router **MitraStar HGW-2501GN-R2** (Movistar), SoC **RT63365/RT63368** (MIPS34Kc BE).
Todo lo de aquí está **verificado en el equipo real** vía UART (`/dev/ttyUSB0`, 115200 8N1).
Logs de referencia en `../logs/`.

---

## 1. Hardware / arranque

```
U-Boot 1.1.5 (Aug 18 2014 - 19:20:56)
CPU: RT63365
Memory Size: 128 MB
Found flash: TOSHIBA TC58NVM9S3ETA00  64 MB   (NAND)
Net:   skbuff start addr a4100000
RT63365 Switch                 <- U-Boot inicializa el switch interno
Search PHY addr and found PHY addr=0
Not found TC Phy               <- no detecta PHY externo
Hit any key to stop autoboot: N  <- cuenta atras; CUALQUIER tecla (ESC/CR) la para -> ZHAL>
```
- RAM 128 MB @ `0x80000000`. UART: **TC3162** en `0xbfbf0003` (layout propietario, NO 16550 estándar), irq 1.
- CPU rev `00019555` (MIPS 34Kc), 4 TCs/VPEs, 699 MHz. Watchdog HW TC3162 presente.
- Serial del equipo: `S150Y19115979`. MAC: `E041360B1838`. EngDebug: OFF.

## 2. Etapas de arranque (3 niveles de prompt)

| Prompt | Qué es | Cómo se llega |
|---|---|---|
| `ZHAL>` | Bootbase/HAL (set de comandos AT) | Interrumpir autoboot con una tecla |
| `u-boot #` | U-Boot real (31 comandos) | Desde `ZHAL>` con `ATGU` |
| `#` | Linux `init=/bin/sh` (shell root) | Cargar kernel parcheado + `go` (ver doc 01 §11) |

## 3. Comandos U-Boot (`help`, verbatim — ver `../logs/uboot_help.log`)

```
?        base     bdinfo   checkbb <total block>   chkmem <nand> <ddr> <len>
cmp      coninfo  cp       crc32    echo     erasepb <block> <num>
go       help     loadx    loop     markbb <block>   md   mm   mtest   mw
nander <dst> <len>   nandrd <src> <len>   nandwr <dst> <src> <len>   nm
ping     printenv re (RESET de la CPU)   readpg <page> <len>   sleep
version  writepg <page> <byte index> <value> <ecc>   zboot (run the zboot)
```
Clasificación por efecto:
- **RAM / seguros:** `md mm nm mw cp loop mtest base crc32 cmp go loadx echo sleep version coninfo bdinfo printenv`
- **Red:** `ping` (hay pila de red, PERO **NO hay `tftpboot`/`tftp`/`dhcp`/`setenv`** -> no se puede netbootear ni transferir ficheros por red desde U-Boot).
- **Lectura flash:** `nandrd readpg chkmem checkbb`
- **⚠️ ESCRITURA FLASH (PROHIBIDOS sin autorización explícita):** `nandwr erasepb markbb writepg`
- **Reset:** `re` (reset limpio de CPU desde U-Boot).
- Carga: **solo `loadx` (XMODEM-1K/CRC)**. No hay `loady`/YMODEM -> única palanca serie de velocidad = subir baud.

## 4. Comandos AT (ZHAL, verbatim parcial — ver `../logs/watchdog_reset.log`)

```
?    HELP    ATGU (go back to U-Boot cmd line)   ATUB (xmodem upload bootloader->flash)
ATBT <1|0> (Block0 write enable)   ATBR (Clear current rom file sector)
ATUR (xmodem upload router firmware->flash)   ATGO (Booting the linux kernel)
ATSH (dump manufacturer data in ROM)   ATSE (show seed of password generator)
ATEN ...
```
- Las subidas AT (`ATUB`/`ATUR`) son XMODEM **y escriben flash** -> no usar sin autorización.
- `go <handler_AT>` desde `u-boot #` ejecuta cualquier handler AT saltándose el control de privilegio del dispatcher (ver doc 01).

## 5. Credencial de fábrica

- **User Password de fábrica** (bootloader, `ATSP`): `297f2d9e` — leída de NAND manufacturer +0xA7, sobrevive al reset.
  No la usa el login de consola (que depende de `/etc/passwd`, inexistente con `init=/bin/sh`). Pegatina/web.

## 6. Linux (kernel que arranca)

```
Linux version 2.6.36 (stan@SW1-202) (gcc 4.3.4) #1 SMP Tue Jan 23 16:29:11 CST 2018
Kernel command line:  es=1 console=ttyS0 rootfstype=squashfs init=/bin/sh   (parcheado)
VFS: Mounted root (squashfs filesystem) readonly on device 31:7
```
- Kernel LZMA en flash (~1.38 MB comprimido, 4176992 B / 0x3FBC60 descomprimido). Entry `0x80002000`.
- cmdline interna en offset `0x3F08B4` del kernel descomprimido (parcheable; 12262 ceros de padding detrás).
- Byte selector de imagen en `0x80001FFF` (0=main, 1=slave). El kernel monta mtdblock del rootfs según imagen.
- **`init=/bin/sh` => `rcS` NO corre** => sin `/tmp/etc`, sin `/etc/passwd`, sin red, sin DHCP, sin router behaviour. Equipo INERTE en red hasta configurar a mano. (Esto es lo que hace seguro conectar ethernet.)

## 7. Mapa de particiones NAND (del kernel, verbatim — ver `../logs/boot_patched_kernel.log`)

```
0x000000000000-0x000000020000 : "bootloader"
0x000000020000-0x000000040000 : "romfile"
0x000000040000-0x000000190832 : "Kernel_main"      (RO)
0x000000190832-0x000001230832 : "Rootfs_main"      (RO)
0x0000012279ab-0x00000122dfd5 : "Defcfg_main"      (RO)
0x000000040000-0x000001d80000 : "Tclinux_main"
0x000001d80000-0x000001ed07f9 : "kernel"           (slave, RO)
0x000001ed07f9-0x000002f807f9 : "rootfs"           (slave, RO)  -> mtdblock7, el que montamos
0x000002f7daff-0x000002f84129 : "defcfg"           (RO)
0x000001d80000-0x000003ac0000 : "tclinux"          (slave)
0x000003ac0000-0x000003ae0000 : "romd"
0x000003ae0000-0x000003b00000 : "second_romfile"
```
- Config persistente vive en `romfile`/`second_romfile`/`romd`. Escribir ahí = persistencia real (Modelo 2) = flash = PROHIBIDO por ahora.

## 8. Rootfs (solo-lectura, squashfs) — contenido relevante

`/` : `bin boaroot dev etc->/tmp/etc lib linuxrc->bin/busybox proc sbin sys tmp userfs usr var->/tmp/var`

**busybox v1.00** (2018-01-23). Applets (verbatim):
```
[, addgroup, adduser, adslstat, arp, ash, awk, basename, brasinfo, busybox, cat, chmod,
cp, crond, cut, date, dd, delgroup, deluser, dirname, dmesg, echo, env, expr, false, free,
ftpget, ftpput, getty, grep, gzip, head, hostname, ifconfig, igmp, init, insmod, ipcs, kill,
killall, klogd, ln, login, ls, lsmod, maceui, mdev, mkdir, more, mount, mv, netstat, nice,
nslookup, passwd, pidof, pidofzombie, ping, ping6, pppstat, printf, ps, pwd, reboot, rm,
rmdir, rmmod, route, run-parts, sed, sh, sleep, sysctl, syslogd, tail, tar, taskset, test,
tftp, top, touch, traceroute, traceroute6, true, udhcpc, udhcpd, udhcpipq, umount, uname,
uncompress, unzip, uptime, usleep, vi, wc, wget, wlan, yes
```
- Útiles para nosotros: `tftp`, `wget`, `ftpget/ftpput` (pull de binarios por LAN), `ifconfig`/`route`/`arp` (red), `udhcpc` (cliente), `insmod`/`rmmod`/`lsmod` (módulos), `vi`, `dd`, `tar`, `getty`, `login`, `passwd`.
- **NO hay:** `id`, `tr`, `base64`, `telnetd`, `dropbear` (como applet), `brctl`, `ip`, `scp`. (base64 ausente => para empujar binarios por serie no vale `base64 -d`; usar LAN+tftp/wget.)

**`/usr/sbin` (verbatim, binarios sueltos):**
```
ConfigFilter  automount.sh  call_qcsapi_sockrpc  cell_*  celld  crond->busybox
dhcpdetector  dropbear (371264 B)  email4log  link_updown  mpstat  rmt_qcsapi
rmt_qcsmngr  sftp (172781)  sftp-server (96660)  smbd (1541620)  ssh (493360)
sysdiagd  topaz-linux.lzma.img (4237565)  u-boot.bin (68748)  udhcpd->busybox
udhcpipq->busybox  vah  vahcmd
```
- **`/usr/sbin/dropbear` EXISTE** (servidor SSH real) + `ssh` + `sftp`/`sftp-server` + `smbd` (Samba). -> SSH para "modo rápido" por LAN es viable (configurar con clave temporal, todo en RAM).
- `topaz-linux.lzma.img` + `call_qcsapi`/`rmt_qcsapi`/`celld`/`vah`: subsistema WiFi **Quantenna Topaz** (el WiFi va en un chip aparte con su propio Linux). Relevante para el modo AP.

## 9. Métodos de reset (para volver a U-Boot sin tocar el power)

| Método | ¿Funciona? | Nota |
|---|---|---|
| `reboot` (busybox) | ❌ | Señaliza a init=/bin/sh; no resetea. v1.00 sin `-f`. |
| `/proc/sysrq-trigger` | ❌ | No existe (CONFIG_MAGIC_SYSRQ off). |
| **`/dev/watchdog`** | ✅ | `(exec 3>/dev/watchdog; sleep N)&` y no alimentar -> "watchdog timer interrupt" -> reset en pocos s. |
| U-Boot **`re`** | ✅ | Reset limpio desde `u-boot #`. |

Tras cualquier reset la consola vuelve a **115200** sola.

## 10. Red (resumen para el modo rápido)

- U-Boot: tiene `ping` y switch, **pero no transferencia** -> inútil para cargar kernel.
- Linux crudo: interfaces vía `ifconfig`; pull de ficheros con `tftp -g`/`wget`/`ftpget`. Switch funcional.
- **Seguro para tu LAN:** usar **cable directo PC↔router** (punto a punto), IP estática en subred aislada (p.ej. `10.0.0.1/24`↔`10.0.0.2`), SIN `udhcpd`, SIN `ip_forward`. El equipo no hace de router porque rcS no corre.

---

## 11. WiFi / AP (validado 2026-12-22)
- Radio: **Ralink rt3593ap.ko** (RF RT5390), **2.4 GHz 802.11n** (Phy Mode 9), PCIe 0000:01:00.0.
- Interfaz: **`ra0`**. Config que lee el driver: **`/etc/Wireless/RT2860AP/RT2860AP0.dat`**
  (¡NO `RT2860AP.dat`!). Campos por BSS: `SSID1`, `WPAPSK1`, `AuthMode=WPA2PSK`, `EncrypType=AES`,
  `Channel`, `CountryCode`, `CountryRegion`. El driver lee el .dat en el `insmod`.
- Orden de modulos (resuelto con readelf, imprescindible):
  `module_sel → usbhost/usbledctl → tcledctrl → tccicmd → raeth(=>eth0) → rt3593ap(=>ra0)`.
- `eth0` = CPU hacia el switch LAN. `brctl` en `/usr/bin/brctl`. `/tmp` = **ramfs**. `iwpriv` SÍ existe: `/userfs/bin/iwpriv` (fuera del PATH); no hay iwconfig.
- Bridge AP: `brctl addbr br0; addif br0 eth0; addif br0 ra0; stp off`. Bridge L2 puro (sin DHCP/NAT).
- Verificado: cliente WPA2-AES asociado; `br0` con IP de gestion pingo gateway (192.168.1.1),
  LAN (192.168.1.140) e internet (8.8.8.8). Cliente WiFi coge DHCP del router principal via bridge.

## 12. Puertos físicos: LAN vs INTERNET(WAN)
- **Backhaul del extensor = puerto LAN** (va a `eth0`/bridge). El puerto **INTERNET** es el WAN
  (al ONT cuando el equipo es router); en modo extensor se deja libre.
- Como `rcS` no corre, la separacion VLAN WAN/LAN del switch NO esta configurada. Para usar el
  puerto INTERNET como **segmento aislado** habria que configurar la VLAN del switch (p.ej. con
  `/userfs/bin/ethcmd` o el tool de registros del switch) y NO unirlo a `br0`.
- `/sys/class/net/eth0/speed` no soportado por raeth; la velocidad de puerto se lee via switch
  (ethcmd / registros), pendiente de confirmar 1G vs 100M.
