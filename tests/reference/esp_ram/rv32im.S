/* RV32IM RAM-only test harness. See xtensa.S for the table and reply. */
.text
.option norvc
.option norelax
.global ram_entry
.balign 4
.space 20
.long 0x811c9dc5, 0x01000193
.space 4
ram_entry:
    auipc s0, 0
    lw sp, -32(s0)
    lw s1, -28(s0)
    lw a0, 0(s1)
    lw a1, 4(s1)
    addi a2, s1, 64
    lw a3, 8(s1)
    lw t0, -24(s0)
    csrr s2, mcycle
    jalr ra, t0, 0
    csrr t0, mcycle
    sub t0, t0, s2
    sw a0, 52(s1)
    sw t0, 56(s1)
    lw t0, -12(s0)
    lw t1, -8(s0)
    addi a2, s1, 64
    lw a3, 8(s1)
    beqz a3, hashed
hash:
    lbu a0, 0(a2)
    xor t0, t0, a0
    mul t0, t0, t1
    addi a2, a2, 1
    addi a3, a3, -1
    bnez a3, hash
hashed:
    sw t0, 60(s1)
    lw t0, -16(s0)
wait:
    addi t0, t0, -1
    bnez t0, wait
    lw t0, -20(s0)
    lw t1, 12(s1)
    lw t2, 16(s1)
    addi s1, s1, 40
send:
#ifdef SWEAT_USB_JTAG
    lw t3, -16(s0)
poll:
    fence iorw, iorw
    lw t4, 4(t0)
    andi t4, t4, 2
    bnez t4, ready
    addi t3, t3, -1
    bnez t3, poll
    j done
ready:
#endif
    lbu a0, 0(s1)
    fence iorw, iorw
    sw a0, 0(t0)
    addi s1, s1, 1
    addi t1, t1, -1
    bnez t1, send
    beqz t2, done
    fence iorw, iorw
    sw t2, 4(t0)
done:
    fence iorw, iorw
    j done
