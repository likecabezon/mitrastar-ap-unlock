> 🌐 **English:** [README.md](README.md) · Español (este documento)

# ROUTER_MISTRASTAR — MitraStar HGU de Movistar → punto de acceso WiFi

Convierte un **MitraStar HGU de Movistar** (ZyXEL P660HN-T1A rebrand, SoC RT63368) en un
**punto de acceso / extensor WiFi puenteado** a tu LAN por cable. Todo corre **en RAM**
(no se escribe flash): cada arranque se hace desde el PC por el puerto serie UART.

> Requiere los jumpers de **UART debug** soldados (ttyS0, 115200 8N1) y un adaptador
> USB‑UART 3.3V (o el puente ESP32 de `ESP32_ADAPTER/`) en `/dev/ttyUSB0`.

## Arranque rápido (un comando)

En un PC Linux recién clonado:

```bash
git clone <tu-repo> && cd ROUTER_MISTRASTAR
python3 tools/router.py --setup          # pedirá sudo para arreglar permisos/firewall
```

`--setup` hace **todo**: comprueba y arregla los requisitos del PC (pyserial, permiso del
puerto serie, firewall), autodetecta la IP del PC, genera tu clave SSH si no existe, y carga
el perfil por defecto (`ap-extender`) de frío hasta dejar el AP WiFi + SSH de gestión.
Tarda ~8 min (la carga del kernel por serie es lenta pero fiable).

> **Sin `pip` ni `venv`.** `pyserial` (Python puro) va **empaquetado** en
> [`tools/vendor/`](tools/vendor/README.md): tras `git clone` funciona sin instalar nada,
> evitando el bloqueo de PEP 668 (*"externally-managed-environment"*) en los Linux recientes.
> Si el sistema ya tiene `pyserial` instalado, se usa ese. Solo necesitas **Python 3**,
> **ssh-keygen** (OpenSSH) y un cliente SSH.

Al terminar, conéctate por LAN con un único comando estándar (lee IP/puerto/clave de tu
config, sin recordar nada):
```bash
python3 tools/router.py --connect
```
(equivale a `ssh -i config/ssh/id_router -p 2222 root@192.168.1.250`). En Windows:
`python tools\router.py --connect` (necesita el cliente OpenSSH).

Una carga correcta también escribe una entrada en `~/.ssh/config` para la IP de gestión (puerto,
usuario `root` y **solo** la clave autogenerada), así que también vale el comando a secas:
```bash
ssh root@192.168.1.250
```
Esa entrada se puede crear cuando quieras con `python3 tools/router.py --install-ssh-config`.

## Personalización (fácil de modificar)

Toda la configuración vive en **`config/local.conf`** (se autocrea desde `config/ap.conf.example`
en el primer arranque; está en `.gitignore`, es *tuyo*). Edita ahí SSID, clave WiFi, canal,
ancho de banda, potencia, IP de gestión, etc. — los scripts leen de ahí, no hay nada hardcodeado:

```bash
nano config/local.conf     # WIFI_SSID, WIFI_PSK, WIFI_CHANNEL, MGMT_IP, SERIAL_DEV...
python3 tools/router.py --setup
```

- **Puerto serie:** si no es `/dev/ttyUSB0`, cámbialo en `SERIAL_DEV` o pásalo: `router.py /dev/ttyACM0 --setup`.
- **IP del PC (host-ip):** se **autodetecta** hacia el gateway; portable en cualquier equipo/red.
- **Clave WiFi:** cambia `WIFI_PSK` por una fuerte (≥12 car.). WPA2‑AES; WPA3/PMF no lo soporta el driver.

### Cambiar el WiFi sin reiniciar
Edita `config/local.conf` y ejecuta:
```
python3 tools/router.py --apply          # aplica los WIFI_* por SSH (el WiFi se corta ~30 s)
python3 tools/wifi_apply.py --status     # clientes conectados y qué ha negociado cada uno
python3 tools/wifi_apply.py --scan       # ocupación por canal
```
Con `WIFI_CHANNEL="auto"` (por defecto) el router mide y elige el canal menos saturado en cada arranque y en
cada `--apply`. No vuelve a medir por su cuenta, porque el barrido corta el WiFi.

## Por etapas (manual)

El mismo `router.py` permite hacerlo paso a paso, y elegir **qué perfil** cargar:

```bash
python3 tools/router.py --check              # 1) solo comprobar requisitos del PC
python3 tools/router.py --check --fix        # 2) arreglarlos con sudo
python3 tools/router.py --check              # 3) re-comprobar (debe salir todo OK)
# 4) cargar un perfil:
python3 tools/router.py --stage os-config --profile ap-extender   # el de por defecto
python3 tools/router.py --stage os-config --profile <otro>        # uno tuyo distribuido en profiles/
```

Otras etapas: `--stage uboot` (deja en `u-boot #`), `--stage os-raw` (shell sin configurar),
`--stage os-base` (shell + gestión por LAN, sin perfil). Gestión por telnet en vez de SSH: `--telnet`.
Si el SSH no montó por el firewall, reintenta sin recargar el kernel: `python3 tools/router.py --only-mgmt`.

## Crear tu propio perfil

Un perfil es configuración como código en `profiles/<nombre>/`:

```
profiles/<nombre>/
  device.sh   # comandos que se ejecutan EN EL ROUTER (por serie). Puede usar ${WIFI_SSID}, etc.
  host.sh     # (opcional) se ejecuta en tu PC antes (p.ej. servir binarios por HTTP)
  files/      # binarios/configs que el router baja por LAN (wget)
  README.md
```

`router.py` **inyecta** las variables `WIFI_*` de `config/local.conf` al `device.sh` antes de
ejecutarlo, así que tu perfil puede referirse a `${WIFI_SSID}`, `${WIFI_PSK}`, `${WIFI_CHANNEL}`…
con valores por defecto (`: ${WIFI_SSID:=...}`) para que también funcione a mano. Cárgalo con
`--profile <nombre>`.

## Documentación

- `docs/` — análisis del hardware, U‑Boot, sistema, acceso, automatización, velocidades.
- `INFORME_01_ANALISIS.md`, `INFORME_02_VERIFICACION.md` — cómo se desbloqueó.
- `docs/05_ESTADO_Y_PLAN.md` — estado actual y plan por fases.

## Aviso

Proyecto sobre hardware **propio**. Subir la potencia de TX por encima del límite legal (`WIFI_TXPOWER`,
`CountryCode`) puede ser ilegal. Nada escribe flash: un apagón borra todo y hay que recargar desde el PC.
