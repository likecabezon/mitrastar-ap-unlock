# 05 · Estado actual y plan — handoff 2026-12-22

## Estado al cerrar hoy (el router SE QUEDA ENCENDIDO dando servicio)
Todo vive en **RAM** (no se ha escrito flash). Si se apaga/reinicia el router, se pierde y hay que
re-cargar con `router.py` (~8 min de kernel por serie).

**Corriendo ahora mismo en el router:**
- **AP WiFi `wifi_alto`** — WPA2-PSK/AES, canal 1, 2.4 GHz (Ralink rt3593/RT5390). FUNCIONA:
  clientes asocian y navegan con DHCP del router principal.
- **Bridge `br0`** = `eth0` (puerto LAN1 → switch de casa) + `ra0` (WiFi). L2 puro, sin NAT/DHCP.
  IP de gestión del bridge: `192.168.1.250`.
- **`utelnetd` en el puerto 23** = shell ROOT por LAN, SIN contraseña. (Dejado activo a propósito.)

**Para reconectar mañana (con el PC encendido y en la LAN):**
- Shell de gestión:  `telnet 192.168.1.250`   → caes en `#` root directo.
- Consola serie (siempre disponible):  `picocom -b 115200 /dev/ttyUSB0`
- ⚠️ `utelnetd` es telnet sin cifrar y sin password: aceptable SOLO en LAN de confianza.

## Qué quedó hecho hoy
- Modo **`os-base`** en `tools/router.py` (kernel → base-env → `utelnetd`). Flags `--mgmt-ip/-mask/-gw`,
  `--telnet-port`, `--with-base`. Validado en vivo (shell root por LAN).
- **dropbear (SSH) descartado**: SEGFAULTA en este firmware (2014.66/uClibc). Ver §SSH abajo.
- Perfil `ap-extender` validado; docs 02/04 actualizados; memoria actualizada.

---

## PLAN para mañana

### Fase 1 — cerrar la configuración BÁSICA  ✅ HECHA (2026-12-31)
- [x] Flujo **"un comando"**: `python3 tools/router.py --setup` (= check+fix del PC + carga del
      perfil por defecto `ap-extender` de frío). También por etapas: `--check` → `--check --fix` →
      `--stage os-config --profile <ap-extender|otro>`. Ver `README.md` (raíz).
- [x] **Portabilidad a cualquier PC con `git clone`** (decisión 2026-12-31, mismo router físico):
  - **Kernel al repo:** `uboot_re/kernel_patched.bin` ya NO está en `.gitignore` (un clon no podría
    regenerarlo: necesitaría `flash_manual.bin`). Es lo único imprescindible para arrancar.
  - **`config/local.conf`**: ahora lo **lee el flujo principal** (`router.py` lo carga e **inyecta**
    los `WIFI_*` al `device.sh`; antes estaba hardcodeado). Se **autocrea** desde `ap.conf.example`
    si falta. El ejemplo ya trae los valores VALIDADOS (canal 11 + ext abajo, 40 MHz, WMM).
  - **Clave SSH**: se **autogenera** (`config/ssh/id_router`, ed25519) en el primer arranque / con
    `--fix`. Nunca va al repo (sigue en `.gitignore`); cada usuario tiene la suya.
  - **host-ip**: se **autodetecta** hacia el gateway (ya no hay IP del PC clavada). `preflight.sh` igual.
- [ ] (Opcional) Confirmar `--stage os-base` end-to-end tras `git clone` en **otro PC** (pendiente de
      la prueba real: push a GitHub + clonar en otra máquina).

### Fase 2 — configuración CUSTOM del WiFi (foco principal)  → en `profiles/ap-extender`
Todo son campos de **`/etc/Wireless/RT2860AP/RT2860AP0.dat`** (aplicar ANTES del `insmod rt3593ap.ko`,
o recargar con rmmod+insmod). **Verificar cada clave contra ESTE driver** (`strings rt3593ap.ko`) antes de usarla.
- [ ] **Potencia de TX (↑, el usuario la necesita):** `TxPower=100` (porcentaje). Posibles claves por-chain
      `TxPower`/`TxFixedMcs`; el tope real lo marca `CountryCode`/`CountryRegion` (reglamentario).
      ⚠️ Subir TX por encima del límite legal de ES puede ser ilegal/ilegalizar interferencias — decidir.
- [ ] **Más ancho de banda (BW):** `HT_BW=1` (40 MHz en vez de 20) + `HT_EXTCHA` (canal de extensión),
      `HT_GI=1` (short GI), `HT_MCS=33`/auto. En 2.4 GHz 40 MHz necesita 2 canales libres (elegir canal
      1+ext arriba, o 11+ext abajo). Revisar también `VHT_BW` (no aplica en 2.4). Mirar `WmmCapable=1`.
- [ ] **Canal óptimo:** escanear entorno (menos congestión que el 1 si hace falta). `AutoChannelSelect`.
- [ ] **Seguridad:** ya WPA2-AES. Endurecer: `WscConfMode=0` (WPS off), valorar `HideSSID=1`,
      ACL por MAC (`AccessPolicy1`/`AccessControlList1`), rotación de clave (`RekeyInterval`).
      Cambiar la password temporal `12345678` por una fuerte. ¿WPA3/PMF? casi seguro NO soportado por este driver.
- [ ] Reaplicar en caliente: quitar `ra0` del bridge → `ifconfig ra0 down` → `rmmod rt3593ap` →
      editar AP0.dat → `insmod rt3593ap.ko` → `ifconfig ra0 up` → re-add a `br0` (ver wifi_cfg.sh / README del perfil).

### Fase 3 — (posterior) SSH real
El `ssh` moderno del PC probablemente tampoco negociaría con ese dropbear viejo (algoritmos legados
deshabilitados), **pero el problema inmediato es un SEGFAULT del binario**, no solo compatibilidad.
Camino: **cross-compilar** un dropbear/openssh reciente para **MIPS 34Kc big-endian** (toolchain
uClibc/musl o estático), subirlo por LAN (wget/tftp) a `/tmp` y lanzarlo. Da SSH cifrado + compat moderna.

### Notas / pendientes de fondo
- **Persistencia real sin PC** (sobrevivir a apagón) = escribir flash (Modelo 2). SIGUE VETADO hasta
  autorización explícita. Mientras tanto, cada arranque es por `router.py` (serie, 8 min).
- **Carga de ficheros por LAN:** el router tira del PC con `wget/tftp`; hoy falló por el **firewall del PC**
  (bloquea entrada desde la LAN), no por el router → abrir el puerto en el PC cuando se use.
- **Puerto INTERNET/WAN:** libre; se puede usar como segmento L2 aislado (otra VLAN del switch + posible
  SSID propio `ra1`/`br1`). Idea para red invitada/VPN (ver docs/04).
