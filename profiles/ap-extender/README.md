# Perfil PRIMARIO: ap-extender  — ✅ VALIDADO 2026-12-22

Convierte el equipo en **punto de acceso / extensor WiFi** (2.4 GHz 802.11n, Ralink rt3593/RT5390)
que amplía la WLAN de casa. **Todo en RAM, sin escribir flash.**

## Estado: FUNCIONANDO
- SSID `wifi_alto`, WPA2-PSK/AES, canal 1. Cliente asociado y **navegando**.
- Bridge `br0` = `eth0` (switch LAN) + `ra0` (WiFi). Verificado: ping a gateway, LAN e internet (8.8.8.8).
- El cliente coge IP por **DHCP del router principal** a través del bridge (el equipo NO es DHCP server).

## Topología (A: backhaul por cable)
```
router principal  --(cable)-->  [puerto LAN del equipo]==bridge==WiFi wifi_alto  -->  clientes
```
⚠️ **Cable a un puerto LAN, NO al puerto INTERNET/WAN.** El INTERNET se deja libre (ver docs/02 §WAN).

## Uso
La config (SSID, clave, canal...) sale de `config/local.conf` (se autocrea desde `ap.conf.example`);
`router.py` inyecta esos `WIFI_*` a `device.sh`. No hay nada hardcodeado.
```
# TODO EN UNO (recomendado): check+fix del PC + carga del perfil por defecto de frio:
python3 tools/router.py --setup                        # pedira sudo para permisos/firewall
# --- o por etapas ---
# 0) comprobar requisitos del PC (serie, pyserial, ufw 8080, IP, ficheros); --fix los arregla con sudo:
python3 tools/router.py --check                        # (o: python3 tools/router.py --check --fix)
#    equivalente standalone: tools/preflight.sh [--fix]
# 1) via iniciador (de frio a AP + SSH de serie):
python3 tools/router.py --stage os-config --profile ap-extender
# si el SSH no monto por el wget/firewall, reintenta la gestion SIN power-cycle:
#   python3 tools/router.py /dev/ttyUSB0 --only-mgmt
# o directo (empujar device.sh por serie y ejecutarlo):
#   cat > /tmp/apup.sh <<'XEOF' ... (contenido de device.sh) ... XEOF ; sh /tmp/apup.sh
```
En arranque limpio NO hace falta recargar el driver: la config se escribe en `RT2860AP0.dat`
ANTES del `insmod rt3593ap.ko`, así que emite ya con SSID/seguridad correctos.

## Claves técnicas (aprendidas)
- El driver Ralink lee **`/etc/Wireless/RT2860AP/RT2860AP0.dat`** (NO `RT2860AP.dat`). Campos
  por BSS: `SSID1`, `WPAPSK1`, `AuthMode=WPA2PSK`, `EncrypType=AES`, `Channel`, `CountryCode`.
- Orden de modulos (crítico): `module_sel → usbhost/usbledctl → tcledctrl → tccicmd → raeth → rt3593ap`.
- `/tmp` es **ramfs** (no tmpfs). `brctl` está en `/usr/bin/brctl`. `iwpriv` está en `/userfs/bin/iwpriv` (fuera del PATH); no hay `iwconfig`.
- Recargar WiFi en caliente: quitar ra0 del bridge, `ifconfig ra0 down`, `rmmod rt3593ap`, reconfigurar
  AP0.dat, `insmod rt3593ap.ko`, `ifconfig ra0 up`, re-add al bridge (ver wifi_cfg.sh).

## Pendiente / futuro
- IP de gestion de `br0`: usar una FUERA del pool DHCP del router.
- Persistencia sin PC (sobrevivir apagon) = escribir flash (Modelo 2), aparcado hasta autorizacion.
- 5 GHz (Quantenna Topaz) y repetidor por WiFi (apcli/WDS) = fases posteriores.

## Ficheros
- `device.sh` — receta validada (la que usa el iniciador).
- `apup.sh` — misma receta (instancia concreta usada en la 1a validacion).
- `host.sh` / `files/` — para empujar binarios por LAN (HTTP/wget) en el futuro.
