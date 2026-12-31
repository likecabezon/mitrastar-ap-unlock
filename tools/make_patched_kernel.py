#!/usr/bin/env python3
# Regenera kernel_patched.bin desde flash_manual.bin (imagen SLAVE).
# Uso: python3 make_patched_kernel.py <flash_manual.bin> <salida.bin>
import sys, lzma, struct
flash, out = sys.argv[1], sys.argv[2]
d = open(flash,'rb').read()
koff = 0x1d80200                       # LZMA del kernel SLAVE (part. 'kernel' 0x1d80000 + 0x200)
blob = d[koff:0x1ed07f9]
k = bytearray(lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(blob))
off = 0x3F08B4
old = b'console=ttyS0 rootfstype=squashfs'
assert bytes(k[off:off+len(old)]) == old, "cmdline no encontrada!"
new = b'console=ttyS0 rootfstype=squashfs init=/bin/sh\x00'
assert all(b==0 for b in k[off+len(old):off+len(new)]), "no hay padding de ceros!"
k[off:off+len(new)] = new
open(out,'wb').write(k)
print("OK:", out, len(k), "bytes; cmdline:", bytes(k[off:k.index(b'\0',off)]))
