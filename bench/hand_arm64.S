// Independent assembler reference, assembled by Clang only during benchmarking.
#ifdef __APPLE__
#define SYM(name) _##name
#else
#define SYM(name) name
#endif
.text
#ifdef TUNED
.arch_extension dotprod
#endif
.p2align 5
.globl SYM(hand_mix)
SYM(hand_mix):
    madd x0,x0,x1,x1
    ret
Lmix_end:
.p2align 5
.globl SYM(hand_packet)
SYM(hand_packet):
    ldr w4,[x2]
    ubfx x4,x4,#5,#12
    madd x0,x4,x1,x0
    ret
Lpacket_end:
.p2align 5
.globl SYM(hand_sum)
SYM(hand_sum):
    mov x9,x2
    mov x10,x3
    mov x11,#0
    cmp x10,#64
    b.lo tail
#ifdef PAIRWISE
    // At most 128 pairs of bytes in each u16 lane, then widen to u32.
    mov x13,#128
chunk:
    lsr x12,x10,#6
    cmp x10,#8192
    csel x12,x12,x13,lo
    sub x10,x10,x12,lsl #6
    movi v0.8h,#0
    movi v1.8h,#0
    movi v2.8h,#0
    movi v3.8h,#0
block:
    ldp q4,q5,[x9]
    ldp q6,q7,[x9,#32]
    uadalp v0.8h,v4.16b
    uadalp v1.8h,v5.16b
    uadalp v2.8h,v6.16b
    uadalp v3.8h,v7.16b
    add x9,x9,#64
    subs x12,x12,#1
    b.ne block
    uaddlp v0.4s,v0.8h
    uaddlp v2.4s,v2.8h
    uadalp v0.4s,v1.8h
    uadalp v2.4s,v3.8h
    add v0.4s,v0.4s,v2.4s
    uaddlv d0,v0.4s
    fmov x12,d0
    add x11,x11,x12
    cmp x10,#64
    b.hs chunk
#else
    movi v0.4s,#0
    movi v1.4s,#0
    movi v2.4s,#0
    movi v3.4s,#0
#ifdef TUNED
    movi v16.16b,#1
#endif
block:
    ldp q4,q5,[x9]
    ldp q6,q7,[x9,#32]
#ifdef TUNED
    udot v0.4s,v4.16b,v16.16b
    udot v1.4s,v5.16b,v16.16b
    udot v2.4s,v6.16b,v16.16b
    udot v3.4s,v7.16b,v16.16b
#else
    uaddlp v4.8h,v4.16b
    uaddlp v5.8h,v5.16b
    uaddlp v6.8h,v6.16b
    uaddlp v7.8h,v7.16b
    uadalp v0.4s,v4.8h
    uadalp v1.4s,v5.8h
    uadalp v2.4s,v6.8h
    uadalp v3.4s,v7.8h
#endif
    add x9,x9,#64
    sub x10,x10,#64
    cmp x10,#64
    b.hs block
    add v0.4s,v0.4s,v1.4s
    add v2.4s,v2.4s,v3.4s
    add v0.4s,v0.4s,v2.4s
    uaddlv d0,v0.4s
    fmov x11,d0
#endif
tail:
    cbz x10,done
one:
    ldrb w12,[x9],#1
    add x11,x11,x12
    subs x10,x10,#1
    b.ne one
done:
    mov x0,x11
    ret

Lsum_end:

// Distances exclude alignment padding and remain valid after linking.
#ifdef __APPLE__
.section __TEXT,__const
#else
.section .rodata
#endif
.p2align 2
.globl SYM(hand_lengths)
SYM(hand_lengths):
    .long Lmix_end - SYM(hand_mix)
    .long Lpacket_end - SYM(hand_packet)
    .long Lsum_end - SYM(hand_sum)
#ifndef __APPLE__
.section .note.GNU-stack,"",%progbits
#endif
