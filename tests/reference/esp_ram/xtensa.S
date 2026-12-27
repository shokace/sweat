/* Fixed RAM-only test harness. No linker or assembler on the application path.
   The preceding table supplies stack, control, entry, TX FIFO and delay count.
   Up to 32 bytes follow SWR1, eight tag bytes, result, ticks and window FNV. */
.text
.global ram_entry
.balign 4
stack:    .long 0
control:  .long 0
target:   .long 0
tx:       .long 0
delay:    .long 0
basis:    .long 0x811c9dc5
factor:   .long 0x01000193
.space 4
ram_entry:
    _l32r a1, stack
    _l32r a8, control
    _l32i a2, a8, 0
    _l32i a3, a8, 4
    _addi a4, a8, 64
    _l32i a5, a8, 8
    _l32r a9, target
    _rsr.ccount a10
    _s32i a10, a8, 20
    _callx0 a9
    _rsr.ccount a10
    _l32r a8, control
    _l32i a9, a8, 20
    _sub a10, a10, a9
    _s32i a2, a8, 52
    _s32i a10, a8, 56
    _l32r a2, basis
    _l32r a3, factor
    _addi a4, a8, 64
    _l32i a5, a8, 8
    _beqz a5, hashed
hash:
    _l8ui a6, a4, 0
    _xor a2, a2, a6
    _mull a2, a2, a3
    _addi a4, a4, 1
    _addi a5, a5, -1
    _bnez a5, hash
hashed:
    _s32i a2, a8, 60
    _l32r a9, delay
wait:
    _addi a9, a9, -1
    _bnez a9, wait
    _l32r a9, tx
    _l32i a10, a8, 12
    _l32i a11, a8, 16
    _addi a8, a8, 40
send:
#ifdef SWEAT_USB_JTAG
    _l32r a4, delay
poll:
    _memw
    _l32i a3, a9, 4
    _bbsi a3, 1, ready
    _addi a4, a4, -1
    _bnez a4, poll
    _j done
ready:
#endif
    _l8ui a2, a8, 0
    _memw
    _s32i a2, a9, 0
    _addi a8, a8, 1
    _addi a10, a10, -1
    _bnez a10, send
    _beqz a11, done
    _memw
    _s32i a11, a9, 4
done:
    _memw
    _j done
