#!/bin/sh
echo SSH_STOP
killall dropbearmulti 2>/dev/null
rm -f /tmp/dropbearmulti /tmp/db_ed25519 /tmp/dropbear.pid /tmp/dropbear.log
echo REMOVED
echo SSH_DONE
