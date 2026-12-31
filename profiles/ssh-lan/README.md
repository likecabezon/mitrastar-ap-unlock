# Perfil ssh-lan — SSH moderno por LAN (✅ VALIDADO 2026-12-22)

Shell root **cifrada** por LAN con un **dropbear moderno (2026.95) cross-compilado**, en sustitución
del telnet (`utelnetd`, sin cifrar) y del dropbear del firmware (2014.66, que **segfaultea**). Todo en RAM.

## Estado: FUNCIONANDO
- `ssh -i config/ssh/id_router -p 2222 root@192.168.1.250` → shell root (auth por **clave ed25519**).
- Binario: `files/dropbearmulti` — ELF MIPS32 **big-endian, ESTÁTICO** (no depende de la uClibc vieja).

## Por qué el dropbear del firmware fallaba, y el nuevo también al principio
1. **Firmware (2014.66):** segfault tras el KEX (uClibc vieja). Descartado.
2. **Primer intento nuevo:** compilado con toolchain Bootlin **2026** → usa **`time_t` de 64 bits** →
   llama a syscalls `*_time64` (p.ej. `pselect6_time64`) que **solo existen en Linux ≥ 5.1**. El kernel
   es **2.6.36** → `select()` devuelve `ENOSYS` → "Early exit: Listening socket error".
3. **Solución:** compilar con toolchain **antiguo de 32-bit `time_t`** (Bootlin
   `mips32--uclibc--stable-2020.02`, gcc 8.4) → syscalls clásicos → funciona.

## Cómo se compiló (en el PC, x86_64)
```
# toolchain: toolchains.bootlin.com  ->  mips32--uclibc--stable-2020.02-1  (¡32-bit time_t!)
# fuente:    dropbear-2026.95
export PATH=<toolchain>/bin:$PATH
CC=mips-linux-gcc CFLAGS="-Os -no-pie -fno-pie" LDFLAGS="-static -no-pie" \
  ./configure --host=mips-linux --disable-zlib --disable-wtmp --disable-lastlog
make PROGRAMS="dropbear dropbearkey dbclient scp" MULTI=1
mips-linux-strip dropbearmulti          # ~583 KB
```
`-no-pie` evita el choque PIE/CRT de MIPS. `MULTI=1` = un binario con todos los applets (argv[0]).

## Cómo se despliega (en vivo, sin flash) — `tools/ssh_deploy.py`
Requiere: shell root por LAN ya activo (telnet `utelnetd`) + `http.server` del PC en el dir `files/`
+ el puerto HTTP abierto en el firewall del PC (`sudo ufw allow 8080/tcp`).
```
# arrancar el server en el PC:
( cd profiles/ssh-lan/files && python3 -m http.server 8080 ) &
# desplegar / reintentar / parar:
python3 tools/ssh_deploy.py            # el router hace wget del binario + de la clave, y lanza dropbear :2222
python3 tools/ssh_deploy.py --stop     # mata dropbear y borra el binario (iterar en RAM con otra build)
```
La **clave pública se instala por `wget`** (NO por `echo`): el shell del router **filtra comandos largos**
("is forbidden!") y el `echo <clave>` se perdía dejando una authorized_keys vieja → auth fallaba.

## Claves aprendidas
- Login root por **clave** (no password): el `/tmp/etc/passwd` vivo es `root:x:...` sin shadow usable.
- `getaddrinfo`/`socket`/`bind`/`listen` del binario estático van bien (verificado con un test aparte);
  el único escollo era el `select`→`time64`.
- dropbear necesita `/dev/pts` + `/dev/ptmx` (devpts) para PTY — los monta el modo os-base.

## Siguiente
- Jubilar el telnet: dejar SOLO SSH (quitar `utelnetd` del núcleo os-base cuando confiemos).
- Integrar el arranque de dropbear en el núcleo os-base (como alternativa cifrada a utelnetd).
- Persistir (flash) = Modelo 2, vetado hasta autorización.

## Ficheros
- `files/dropbearmulti` — binario estático MIPS BE (producción).
- `files/authorized_keys.pub` — copia de `config/ssh/id_router.pub` (la sirve el http para el wget).
- `device.sh` — receta de bring-up para el flujo por serie (router.py).
