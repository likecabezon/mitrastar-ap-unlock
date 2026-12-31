# Router MitraStar HGW-2501GN-R2 — Documentación

Desbloqueo del HGU (Movistar, SoC RT63365/RT63368) vía UART para usarlo como AP WiFi.
**Logro base:** shell root por RAM, sin login y sin escribir flash.
Regla de seguridad vigente: **NO escritura de flash ni periféricos** sin autorización explícita.
Todo lo operativo vive en **RAM (volátil)**: un apagón lo borra.

## Manuales
- **[01_UBOOT.md](01_UBOOT.md)** — RE del bootloader de 3 etapas, tablas de comandos U-Boot/AT,
  flujo de arranque de Linux, mapa de memoria, y §11 **runbook de reproducción** de la shell root.
- **[02_HECHOS_SISTEMA.md](02_HECHOS_SISTEMA.md)** — datos brutos verificados en vivo: HW, etapas,
  `help` de U-Boot, comandos AT, applets busybox, `/usr/sbin`, particiones NAND, métodos de reset,
  red, credencial de fábrica.
- **[03_ACCESO.md](03_ACCESO.md)** — hallazgos previos de login/config/FastLZ.
- **[04_AUTOMATIZACION.md](04_AUTOMATIZACION.md)** — orquestador `router.py` (stages + reset),
  arquitectura de perfiles (host+device+files), modos de carga futura.

## Carpetas
- `../tools/` — `router.py` (orquestador), `xsend.py`, `make_patched_kernel.py`, `auto_boot_shell.py`, `postboot.cmds`.
- `../profiles/` — perfiles de configuración (ej. `ssh-lan`).
- `../logs/` — capturas UART (arranques, `help`, reset watchdog…).
- `../uboot_re/` — binarios RE (`uboot_main.bin`, `kernel_*.bin`, `kernel_patched.bin`, desensambladores).

## Objetivo principal
**Hotspot/AP WiFi para extender la WLAN de casa lejos del router principal** (repetidor/extensor).
El perfil objetivo es **`profiles/ap-extender/`**. `ssh-lan` es solo un perfil de gestión/apoyo.
Reto central: el WiFi es un subsistema **Quantenna Topaz** (qcsapi); sin `rcS` hay que levantarlo a mano.

## Estado actual del trabajo
- ✅ Shell root por RAM reproducible (loadx kernel parcheado + go).
- ✅ Interrupción de autoboot (ESC+CR) → ZHAL> → ATGU → u-boot #.
- ⚠️ **Con `init=/bin/sh` NO hay reset por software** (init ignora señales, `reboot` no resetea, watchdog
  no muerde): el reinicio es **power-cycle físico**. Ver [07](07_VELOCIDAD_CARGA.md) §3.
- ✅ U-Boot: solo `loadx` para cargar (sin TFTP/YMODEM); `ping`+switch sí, pero sin transferencia por red.
- 🔧 En curso: orquestador con stages/perfiles; Opción A (carga + shell).
- ⏭️ Siguiente: con la shell, **investigar bring-up del WiFi Quantenna** (call_qcsapi/vah/celld) y el
  bridge LAN↔WiFi para el AP; validar `ssh-lan` como gestión; evaluar baud alto.

- [05 · Estado actual y plan (handoff)](05_ESTADO_Y_PLAN.md) — qué corre ahora, cómo reconectar, plan de mañana (WiFi TX/BW/seguridad, SSH futuro)
- [06 · Red, velocidades y optimización del AP](06_RED_Y_VELOCIDADES.md) — switch RTL8367B (gigabit), causa del tope 40 Mbit (WiFi 1-stream + WMM off), config aplicada, veredicto Cat5e. Config en `config/local.conf` (gitignored).
- [07 · Velocidad de carga (baud alto y compresión)](07_VELOCIDAD_CARGA.md) — U-Boot acepta cambiar baud en `loadx` (verificado) pero el puente ESP32+CH340 no pasa de 115200; fix crítico del `go` perdido; `--fast-baud` en `router.py`; compresión en RAM NO viable (sin `bootm`), solo kernel auto-extraíble. Comprar FTDI/CP2102 3.3V directo.
