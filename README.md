> 🌐 English (this document) · **Español:** [README.es.md](README.es.md)

# ROUTER_MISTRASTAR — Movistar MitraStar HGU → Wi-Fi access point

Turn a **Movistar MitraStar HGU** (ZyXEL P660HN-T1A rebrand, RT63368 SoC) into a **bridged
Wi-Fi access point / extender** for your LAN over cable. Everything runs **in RAM** (nothing
is written to flash): each boot is driven from your PC over the serial UART.

> Requires the **UART debug** jumpers soldered (ttyS0, 115200 8N1) and a 3.3V USB-UART adapter
> (or the ESP32 bridge in `ESP32_ADAPTER/`) on `/dev/ttyUSB0` (Linux/macOS) or `COMx` (Windows).

## Quick start (one command)

On a freshly cloned machine:

```bash
git clone <your-repo> && cd mitrastar-ap-unlock
python3 tools/router.py --setup          # will ask for sudo to fix permissions/firewall (Linux)
```

`--setup` does **everything**: checks and fixes the host requirements (pyserial, serial-port
permission, firewall), auto-detects the PC IP, generates your SSH key if missing, and loads the
default profile (`ap-extender`) from cold until the Wi-Fi AP + SSH management are up. Takes ~8 min
(loading the kernel over serial is slow but reliable).

When it finishes, connect over the LAN with the one standard command (reads the IP/port/key
from your config, no need to remember anything):
```bash
python3 tools/router.py --connect
```
(equivalent to `ssh -i config/ssh/id_router -p 2222 root@192.168.1.250`). On Windows:
`python tools\router.py --connect` (needs the OpenSSH client).

A successful load also writes a `~/.ssh/config` entry for the management IP (port, `root`, and
**only** the auto-generated key), so a bare command works too:
```bash
ssh root@192.168.1.250
```
Write that entry at any time with `python3 tools/router.py --install-ssh-config`.

## Supported operating systems

Cross-platform (the host-side checks are pure Python; nothing depends on `bash`):

| OS | Serial port | Notes |
|----|-------------|-------|
| **Linux** | `/dev/ttyUSB0` | `--setup`/`--fix` use `sudo` for the `dialout` group, `chmod` and `ufw`. |
| **Windows 10/11** | `COM3`, `COM4`… | Needs Python, built-in OpenSSH (`ssh-keygen`) and Git. Pass the COM port: `python tools\router.py COM3 --setup`. Allow Python through Windows Firewall if prompted. |
| **macOS** | `/dev/tty.usbserial-*` | Like Linux without `ufw`/`dialout`. |

Requirements on any OS: **Python 3**, **ssh-keygen** (OpenSSH) and an SSH client.

> **No `pip`, no `venv` needed.** `pyserial` (pure Python) ships bundled in
> [`tools/vendor/`](tools/vendor/README.md): after `git clone` it just runs, which
> avoids the PEP 668 *"externally-managed-environment"* block on recent Linux distros.
> If the system already has `pyserial`, that one is used instead.

## Customization (easy to modify)

All configuration lives in **`config/local.conf`** (auto-created from `config/ap.conf.example`
on first run; it is in `.gitignore`, it is *yours*). Edit the SSID, Wi-Fi key, channel, bandwidth,
TX power, management IP, etc. there — nothing is hardcoded; the scripts read from it:

```bash
nano config/local.conf     # WIFI_SSID, WIFI_PSK, WIFI_CHANNEL, MGMT_IP, SERIAL_DEV...
python3 tools/router.py --setup
```

- **Serial port:** if it is not `/dev/ttyUSB0`, change `SERIAL_DEV` or pass it: `router.py /dev/ttyACM0 --setup` (Windows: `COM3`).
- **Host IP:** **auto-detected** toward the gateway; portable on any machine/network.
- **Wi-Fi key:** change `WIFI_PSK` to a strong one (≥12 chars). WPA2-AES; WPA3/PMF is not supported by the driver.

### Change the Wi-Fi settings without rebooting
Edit `config/local.conf`, then:
```
python3 tools/router.py --apply          # applies the WIFI_* settings over SSH (Wi-Fi drops ~30 s)
python3 tools/wifi_apply.py --status     # connected clients and what each one negotiated
python3 tools/wifi_apply.py --scan       # occupancy per channel
```
With `WIFI_CHANNEL="auto"` (default) the router measures and picks the least congested channel at every
boot and every `--apply`. It does not re-scan on its own, because a scan interrupts the Wi-Fi.

## Step by step (manual)

The same `router.py` lets you do it one step at a time and pick **which profile** to load:

```bash
python3 tools/router.py --check              # 1) only check host requirements (cross-platform)
python3 tools/router.py --check --fix        # 2) fix them (sudo on Linux)
python3 tools/router.py --check              # 3) re-check (should be all OK)
# 4) load a profile:
python3 tools/router.py --stage os-config --profile ap-extender   # the default one
python3 tools/router.py --stage os-config --profile <other>       # one you ship in profiles/
```

Other stages: `--stage uboot` (leaves it at `u-boot #`), `--stage os-raw` (unconfigured shell),
`--stage os-base` (shell + LAN management, no profile). Management over telnet instead of SSH: `--telnet`.
If SSH did not come up because of a firewall, retry without reloading the kernel: `python3 tools/router.py --only-mgmt`.

## Create your own profile

A profile is configuration-as-code under `profiles/<name>/`:

```
profiles/<name>/
  device.sh   # commands run ON THE ROUTER (over serial). May use ${WIFI_SSID}, etc.
  host.sh     # (optional) runs on your PC first (e.g. serve binaries over HTTP)
  files/      # binaries/configs the router fetches over LAN (wget)
  README.md
```

`router.py` **injects** the `WIFI_*` variables from `config/local.conf` into `device.sh` before
running it, so your profile can refer to `${WIFI_SSID}`, `${WIFI_PSK}`, `${WIFI_CHANNEL}`… with
default values (`: ${WIFI_SSID:=...}`) so it also works when run by hand. Load it with `--profile <name>`.

## Documentation

- `docs/` — hardware analysis, U-Boot, system, access, automation, speeds (in Spanish).
- `INFORME_01_ANALISIS.md`, `INFORME_02_VERIFICACION.md` — how it was unlocked (in Spanish).
- `docs/05_ESTADO_Y_PLAN.md` — current status and phased plan.
- `README.es.md` — this README in Spanish.

## Disclaimer

Project on **your own** hardware. Raising TX power above the legal limit (`WIFI_TXPOWER`,
`CountryCode`) may be illegal. Nothing is written to flash: a power loss wipes everything and you
reload from the PC.
