// Fixed executable slot. Never mapped writable. The editor fills it on disk.
#ifdef __APPLE__
.section __TEXT,__text,regular,pure_instructions
.globl _swt_entry
.p2align 5
_swt_entry:
#else
.text
.globl swt_entry
.p2align 5
swt_entry:
#endif
.ascii "SWT5:TEXT:SLOT!!"
.space TEXT_SIZE-16
#if defined(__linux__)
.section .note.GNU-stack,"",%progbits
#endif
