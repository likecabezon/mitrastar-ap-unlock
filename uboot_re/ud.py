import struct,sys
from capstone import *
d=open('uboot_main.bin','rb').read(); N=len(d); BASE=0x81f38000
def cstr(va):
    o=va-BASE
    if 0<=o<N:
        e=d.find(b'\0',o)
        if 0<=e-o<160:
            try:return d[o:e].decode('latin1')
            except:return None
def inrange(v): return BASE<=v<BASE+N
md=Cs(CS_ARCH_MIPS,CS_MODE_MIPS32|CS_MODE_BIG_ENDIAN)
start=int(sys.argv[1],0); ln=int(sys.argv[2],0) if len(sys.argv)>2 else 0x200
code=d[start-BASE:start-BASE+ln]; lui={}
for ins in md.disasm(code,start):
    ops=[o.strip() for o in ins.op_str.split(',')]; ann=''
    if ins.mnemonic=='lui' and len(ops)==2: lui[ops[0]]=int(ops[1],0)<<16
    elif ins.mnemonic in('addiu','ori','addi') and len(ops)==3 and ops[1] in lui:
        imm=int(ops[2],0)
        if ins.mnemonic=='addiu' or ins.mnemonic=='addi': imm-=0x10000 if imm>0x7fff else 0
        a=(lui[ops[1]]+imm)&0xffffffff
        s=cstr(a)
        if s is not None and s!='' : ann='  ; %r'%s
        elif inrange(a): ann='  ; ->0x%x'%a
        else: ann='  ; =0x%x'%a
        lui[ops[0]]=a
    if ins.mnemonic in('jal','bal','j'):
        try:
            t=int(ins.op_str,0); ann='  ; call 0x%x'%t
        except: pass
    print('%08x %-7s %-26s%s'%(ins.address,ins.mnemonic,ins.op_str,ann))
