# 06 · Red, velocidades y optimización del AP — 2026-12-22

> Config editable y secretos en **`config/local.conf`** (gitignored). Este doc es el
> análisis/datos; los scripts (`tools/wifi_apply.py`) leen la config de `local.conf`.

## 1. Diagnóstico del tope de ~40 Mbit

**Causa = el WiFi, NO el Ethernet.** Verificado en vivo (telnet root, `/proc/tc3162/`).

### Ethernet / switch
- Switch = **Realtek RTL8367B** (confirmado por strings de `raeth.ko`: `rtl8367b_*`,
  `rtl8368MB_gmac_poll_func`, PHYs `RTL8211/8212` gigabit). ⇒ **puertos LAN y WAN = GIGABIT (10/100/1000)**.
- `/proc/tc3162/gsw_link_st` en vivo:
  ```
  Port0 = 100M/Full Duplex     <- aquí está el cable backhaul
  Port1..5 = Down
  Port6 = 1000M/Full           <- trunk interno SoC<->switch
  Port7 = 1000M/Full           <- trunk interno SoC<->switch
  ```
- El SoC habla con el switch a **1 Gbit** (Port6/7). El puerto físico con el cable
  negoció **100M** ⇒ lo limita el **cable** o el **puerto del router principal**, no este equipo.
- A 100M full-dúplex el techo TCP es ~94 Mbit. Como el tope observado (40) < 94, **el Ethernet NO es el cuello hoy**.

### WiFi
- RF = **Ralink RT5390 = 1T1R (un solo stream)**. Techo PHY 2.4 GHz:
  - 20 MHz, short GI, MCS7 = **72 Mbit** → throughput real **~40 Mbit**  ← coincide con lo medido
  - 40 MHz, short GI, MCS7 = **150 Mbit** → throughput real **~80–90 Mbit**
- Config que tenía (`RT2860AP0.dat`): **`WmmCapable=0`** y **`HT_EXTCHA=0`** con canal 1.
  - `WmmCapable=0` ⇒ 802.11n **sin agregación A-MPDU** (WMM es obligatorio para HT) → se desploma a ~40 Mbit.
  - `HT_EXTCHA=0` (extensión "abajo") es inválido en canal 1 ⇒ el driver cae a **20 MHz**.
  - Resultado: operaba de facto a **20 MHz sin agregación** = exactamente los 40 Mbit.

## 2. Optimización aplicada (2026-12-22, en caliente, en RAM)
Cambios en `RT2860AP0.dat` vía `tools/wifi_apply.py` (recarga del driver sin tocar flash):

| Clave | Antes | Ahora | Efecto |
|-------|-------|-------|--------|
| `WmmCapable` | 0 | **1** | habilita A-MPDU (802.11n real) — **el fix grande** |
| `HT_EXTCHA` | 0 | **1** | extensión arriba → **40 MHz** válido en canal 1 |
| `HT_BW` | 1 | 1 | 40 MHz (ya estaba) |
| `HT_GI` | 1 | 1 | short GI (ya estaba) |
| `TxBurst` | 1 | 1 | TX burst (ya estaba) |
| `TxPower` | 100 | 100 | 100% = máx. legal según CountryCode=ES |
| `WscConfMode` | — | **0** | WPS desactivado (seguridad) |

Esperado tras el cambio: subir de ~40 a **~70–90 Mbit** por WiFi (tope del chip 1-stream a 40 MHz).
**Pendiente: test real con el móvil** para confirmar.

## 3. ¿Comprar un cable Cat5e?  → **NO (para el extensor WiFi)**
- El WiFi 2.4 GHz de este equipo **nunca pasará de ~90 Mbit** (RT5390, 1 stream). El enlace
  Ethernet actual a **100M (~94 Mbit) ya supera ese techo** → el cable no es el cuello.
- **Sí compensaría Cat5e solo si:**
  1. El router principal tiene puerto **gigabit** y el cable actual es viejo/2-pares/dañado,
     **y** quieres >100 Mbit por **CABLE** a un PC enchufado a un puerto LAN de este equipo
     (uso como switch gigabit, no como AP). Entonces Cat5e desbloquearía gigabit.
  2. En el futuro se levante el **5 GHz** (Quantenna Topaz), que sí puede dar cientos de Mbit.
- Para confirmar la causa del 100M (cable vs. router): probar otro cable Cat5e bueno entre
  este equipo y el router; si `gsw_link_st` pasa a `Port0=1000M`, era el cable.

## 4. Cómo leer el estado en vivo
```
telnet 192.168.1.250                       # shell root por LAN
cat /proc/tc3162/gsw_link_st               # velocidad negociada por puerto del switch
cat /tmp/etc/Wireless/RT2860AP/RT2860AP0.dat   # config WiFi activa
```
Reaplicar config tras editar `config/local.conf`:  `python3 tools/wifi_apply.py`

## 5. La velocidad depende del dispositivo cliente
`python3 tools/wifi_apply.py --status` muestra lo que ha negociado cada cliente:

| Lo que se ve | Significado | Enlace máximo |
|---|---|---|
| `BW 40M`, `MCS 7`, `SGI 1` | el cliente aprovecha todo el chip | 150 Mbit |
| `BW 20M`, `MCS 7` | el cliente no usa 40 MHz en 2.4 GHz: límite suyo, no del router | 72 Mbit |
| `MCS` bajo y `RSSI` por debajo de unos -70 | mala señal: acercar o reubicar el equipo | variable |

Un cliente lento también resta velocidad a los demás, porque ocupa más tiempo de aire.

## 6. Elegir canal (`wifi_apply.py --scan`)
Usa `iwpriv ra0 set AutoChannelSel=2` + `get_channel_info`. `Dirty` solo se rellena al terminar el barrido
(~6 s); antes todo lee 0. `SiteSurvey` no devuelve nada en modo AP. Es una puntuación del driver basada en las
redes vecinas, no una medida de Mbit. Un barrido suelto se pierde redes (canal 1: 0 en 2 de 5 barridos, ~200 en el
resto), por eso `--scan` y `WIFI_CHANNEL="auto"` hacen 4 y toman el máximo de cada canal. El barrido corta el WiFi unos segundos; la red por cable no se ve afectada.
