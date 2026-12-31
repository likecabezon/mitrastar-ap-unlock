import struct,sys
from capstone import *
d=open('../flash_manual.bin','rb').read()
DELTA=0x81f716f8  # runtime = fileoff + DELTA
LO=0x11908+DELTA; HI=0x1b848+DELTA
def f2r(f): return (f+DELTA)&0xffffffff
def r2f(r): return (r-DELTA)&0xffffffff
def cstr(va):
    o=r2f(va)
    if 0<=o<len(d):
        e=d.find(b'\0',o)
        if 0<=e-o<160:
            try:
                s=d[o:e].decode('latin1')
                if all(9<=ord(c)<127 or c=='\n' for c in s): return s
            except:return None
def inrange(v): return LO<=v<HI
md=Cs(CS_ARCH_MIPS,CS_MODE_MIPS32|CS_MODE_BIG_ENDIAN)
start=int(sys.argv[1],0); ln=int(sys.argv[2],0) if len(sys.argv)>2 else 0x200
code=d[r2f(start):r2f(start)+ln]; lui={}
for ins in md.disasm(code,start):
    ops=[o.strip() for o in ins.op_str.split(',')]; ann=''
    if ins.mnemonic=='lui' and len(ops)==2: lui[ops[0]]=int(ops[1],0)<<16
    elif ins.mnemonic in('addiu','ori','addi') and len(ops)==3 and ops[1] in lui:
        imm=int(ops[2],0)
        if ins.mnemonic in('addiu','addi'): imm-=0x10000 if imm>0x7fff else 0
        a=(lui[ops[1]]+imm)&0xffffffff; s=cstr(a)
        if s: ann='  ; %r'%s
        else: ann='  ; =0x%x'%a
        lui[ops[0]]=a
    if ins.mnemonic in('jal','bal','j'):
        try: t=int(ins.op_str,0); ann='  ; ->0x%x'%t
        except: pass
    print('%08x %-7s %-24s%s'%(ins.address,ins.mnemonic,ins.op_str,ann))
