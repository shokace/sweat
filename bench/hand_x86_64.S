// Use local branch targets so Mach-O can encode short jumps too.
#ifdef __APPLE__
#define SYM(name) _##name
#else
#define SYM(name) name
#endif
.text
.p2align 5
.globl SYM(hand_mix)
SYM(hand_mix):
    mov %rdi,%rax
    imul %rsi,%rax
    add %rsi,%rax
    ret
Lmix_end:
.p2align 5
.globl SYM(hand_packet)
SYM(hand_packet):
    mov (%rdx),%eax
    shr $5,%eax
    and $4095,%eax
    imul %rsi,%rax
    add %rdi,%rax
    ret
Lpacket_end:
.p2align 5
.globl SYM(hand_sum)
SYM(hand_sum):
#ifdef UNROLLED
    // RDX and RCX remain the input pointer and byte count. RAX walks
    // complete blocks. XMM0..5 are caller-saved on both desktop ABIs.
    mov %rcx,%r10
    mov %rdx,%rax
    vpxor %xmm0,%xmm0,%xmm0
    vpxor %xmm1,%xmm1,%xmm1
    shr $7,%r10
    jz Lpartial
    vpxor %xmm2,%xmm2,%xmm2
    vpxor %xmm3,%xmm3,%xmm3
    vpxor %xmm4,%xmm4,%xmm4
Lblock:
    vpsadbw (%rax),%ymm0,%ymm5
    vpaddq %ymm5,%ymm1,%ymm1
    vpsadbw 32(%rax),%ymm0,%ymm5
    vpaddq %ymm5,%ymm2,%ymm2
    vpsadbw 64(%rax),%ymm0,%ymm5
    vpaddq %ymm5,%ymm3,%ymm3
    vpsadbw 96(%rax),%ymm0,%ymm5
    vpaddq %ymm5,%ymm4,%ymm4
    sub $-128,%rax
    dec %r10
    jne Lblock
    vpaddq %ymm2,%ymm1,%ymm1
    vpaddq %ymm4,%ymm3,%ymm3
    vpaddq %ymm3,%ymm1,%ymm1
Lpartial:
    test $96,%cl
    jz Lfold
    mov %ecx,%r10d
    shr $5,%r10d
    and $3,%r10d
Lvector:
    vpsadbw (%rax),%ymm0,%ymm5
    vpaddq %ymm5,%ymm1,%ymm1
    add $32,%rax
    dec %r10d
    jne Lvector
Lfold:
    vextracti128 $1,%ymm1,%xmm2
    vpaddq %xmm1,%xmm2,%xmm1
    vpshufd $78,%xmm1,%xmm2
    vpaddq %xmm1,%xmm2,%xmm2
    vmovq %xmm2,%rax
    vzeroupper
    test $31,%cl
    jz Ldone
    mov %rcx,%r10
    and $-32,%r10
Lone:
    movzbl (%rdx,%r10),%r11d
    add %r11,%rax
    inc %r10
    cmp %rcx,%r10
    jne Lone
Ldone:
    ret
#else
    push %rcx
    push %r10
    push %r11
    mov %rdx,%r10
    mov %rcx,%r11
    xor %eax,%eax
#ifdef TUNED
    cmp $64,%r11
    jb Ltail
    vpxor %ymm0,%ymm0,%ymm0
    vpxor %ymm1,%ymm1,%ymm1
    vpxor %ymm2,%ymm2,%ymm2
Lblock:
    vpsadbw (%r10),%ymm0,%ymm3
    vpsadbw 32(%r10),%ymm0,%ymm4
    vpaddq %ymm3,%ymm1,%ymm1
    vpaddq %ymm4,%ymm2,%ymm2
    add $64,%r10
    sub $64,%r11
    cmp $64,%r11
    jae Lblock
    vpaddq %ymm2,%ymm1,%ymm1
    vextracti128 $1,%ymm1,%xmm2
    vpaddq %xmm1,%xmm2,%xmm1
    vpshufd $78,%xmm1,%xmm2
    vpaddq %xmm1,%xmm2,%xmm2
    vmovq %xmm2,%rax
    vzeroupper
#else
    cmp $32,%r11
    jb Ltail
    pxor %xmm0,%xmm0
    pxor %xmm1,%xmm1
    pxor %xmm2,%xmm2
Lblock:
    movdqu (%r10),%xmm3
    movdqu 16(%r10),%xmm4
    psadbw %xmm0,%xmm3
    psadbw %xmm0,%xmm4
    paddq %xmm3,%xmm1
    paddq %xmm4,%xmm2
    add $32,%r10
    sub $32,%r11
    cmp $32,%r11
    jae Lblock
    paddq %xmm2,%xmm1
    pshufd $78,%xmm1,%xmm2
    paddq %xmm1,%xmm2
    movq %xmm2,%rax
#endif
Ltail:
    test %r11,%r11
    jz Ldone
    add %r10,%r11
Lone:
    movzbl (%r10),%ecx
    add %rcx,%rax
    inc %r10
    cmp %r11,%r10
    jne Lone
Ldone:
    pop %r11
    pop %r10
    pop %rcx
    ret
#endif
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
