#!/usr/bin/env python3
"""
ssh_deploy.py — carga y prueba un dropbear moderno (SSH) EN RAM en el router, sin tocar flash.
Iterable: --start descarga+arranca; --stop mata el demonio y borra el binario (para probar otra build).

Flujo --start:
  1) el router hace wget del binario desde el PC (http.server servido por host.sh / manual)
  2) instala tu clave publica (config/ssh/id_router.pub) en /tmp/root/.ssh/authorized_keys
  3) genera host key ed25519 en RAM y lanza dropbear en el puerto SSH_PORT
Luego, desde el PC:  ssh -i config/ssh/id_router -p <PORT> root@<MGMT_IP>

Requiere: shell root por LAN (telnet utelnetd) ya activo, y el puerto HTTP del PC abierto en el firewall.
"""
import os, sys, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONF = os.path.join(ROOT, "config", "local.conf")
RTCMD = os.environ.get("RTCMD", "/tmp/claude-1000/s/887353377404/scratchpad/rtcmd.py")
PCIP = os.environ.get("PCIP", "192.168.1.69")
HTTP_PORT = os.environ.get("HTTP_PORT", "8080")
SSH_PORT = os.environ.get("SSH_PORT", "2222")
BIN = "dropbearmulti"

def load_conf(path):
    c = {}
    for ln in open(path):
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, v = ln.split("=", 1); c[k.strip()] = v.split("#",1)[0].strip().strip('"').strip("'")
    return c

def start_script(pubkey):
    return "\n".join([
        "#!/bin/sh", "echo SSH_START",
        "R=/tmp/%s" % BIN,
        "if [ ! -s $R ]; then wget -q -O $R http://%s:%s/%s; fi" % (PCIP, HTTP_PORT, BIN),
        "if [ ! -s $R ]; then echo WGET_FAIL; exit 1; fi",
        "chmod +x $R",
        "echo BIN_OK_$(wc -c < $R)",
        # clave publica de luis (via wget: el filtro de comandos largos del shell
        # tumba el 'echo <clave>' porque la linea es larga -> la bajamos por HTTP)
        "mkdir -p /tmp/root/.ssh", "chmod 700 /tmp/root /tmp/root/.ssh",
        "wget -q -O /tmp/root/.ssh/authorized_keys http://%s:%s/authorized_keys.pub" % (PCIP, HTTP_PORT),
        "chmod 600 /tmp/root/.ssh/authorized_keys",
        "echo AKEYS_$(wc -c < /tmp/root/.ssh/authorized_keys)",
        # host key en RAM
        "if [ ! -s /tmp/db_ed25519 ]; then $R dropbearkey -t ed25519 -f /tmp/db_ed25519 2>&1 | grep -i finger; fi",
        # (re)lanzar
        "killall %s 2>/dev/null; sleep 1" % BIN,
        "$R dropbear -p %s -r /tmp/db_ed25519 -E -P /tmp/dropbear.pid 2>/tmp/dropbear.log &" % SSH_PORT,
        "sleep 2",
        "echo LISTEN:; netstat -lnt 2>/dev/null | grep :%s" % SSH_PORT,
        "echo LOG:; cat /tmp/dropbear.log 2>/dev/null | tail -3",
        "echo SSH_DONE",
    ]) + "\n"

def stop_script():
    return "\n".join([
        "#!/bin/sh", "echo SSH_STOP",
        "killall %s 2>/dev/null" % BIN,
        "rm -f /tmp/%s /tmp/db_ed25519 /tmp/dropbear.pid /tmp/dropbear.log" % BIN,
        "echo REMOVED", "echo SSH_DONE",
    ]) + "\n"

def push_run(script, remote):
    out = os.path.join(HERE, "..", "profiles", "ssh-lan", "_%s.gen.sh" % os.path.basename(remote).replace('.sh',''))
    open(out, "w").write(script)
    subprocess.run([sys.executable, RTCMD, "--pushfile", out, remote], check=True, capture_output=True)
    r = subprocess.run([sys.executable, RTCMD, "--run", "sh %s 2>&1" % remote], capture_output=True, text=True)
    return r.stdout

def main():
    if "--stop" in sys.argv:
        print(push_run(stop_script(), "/tmp/ssh_stop.sh")); return
    # dejar la pub en el dir servido por http para que el router la baje
    import shutil
    files_dir = os.path.join(ROOT, "profiles", "ssh-lan", "files")
    shutil.copy(os.path.join(ROOT, "config", "ssh", "id_router.pub"),
                os.path.join(files_dir, "authorized_keys.pub"))
    pub = open(os.path.join(ROOT, "config", "ssh", "id_router.pub")).read().strip()
    print(push_run(start_script(pub), "/tmp/ssh_start.sh"))

if __name__ == "__main__":
    main()
