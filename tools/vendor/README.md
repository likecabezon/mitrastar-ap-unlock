# vendor/ — dependencias empaquetadas (sin instalación)

Copia íntegra de **pyserial 3.5** (`serial/`), una librería **Python puro**
(sin módulos compilados), incluida aquí para que el proyecto funcione tras un
`git clone` **sin instalar nada** (sin `pip`, sin `venv`, sin red), lo cual evita
el bloqueo de PEP 668 ("externally-managed-environment") en Debian/Ubuntu/Fedora.

`tools/router.py` usa el pyserial del sistema si está instalado; si no, añade
esta carpeta a `sys.path` y usa esta copia.

- pyserial — Copyright (c) Chris Liechti — licencia **BSD-3-Clause**.
- Proyecto: https://github.com/pyserial/pyserial
- Para actualizar: reemplaza `serial/` por el de una versión más reciente
  (sigue siendo Python puro) y actualiza esta nota.
