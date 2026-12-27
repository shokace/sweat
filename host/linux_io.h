// Minimal Linux console adapter. Only standard input, output and process exit.
#if defined(__aarch64__)
__asm__(".global _start\n_start:\nmov x0,sp\nbl sweat_start\n");
static long console(long op, long fd, const void *p, U32 n) {
  register long x8 __asm__("x8") = op;
  register long x0 __asm__("x0") = fd;
  register const void *x1 __asm__("x1") = p;
  register long x2 __asm__("x2") = n;
  __asm__ volatile("svc 0"
                   : "+r"(x0)
                   : "r"(x8), "r"(x1), "r"(x2)
                   : "memory", "cc");
  return x0;
}
#define READ_OP 63
#define WRITE_OP 64
#define EXIT_OP 93
#elif defined(__x86_64__)
__asm__(".global _start\n_start:\nmov %rsp,%rdi\ncall sweat_start\n");
static long console(long op, long fd, const void *p, U32 n) {
  __asm__ volatile("syscall"
                   : "+a"(op)
                   : "D"(fd), "S"(p), "d"((long)n)
                   : "rcx", "r11", "memory", "cc");
  return op;
}
#define READ_OP 0
#define WRITE_OP 1
#define EXIT_OP 60
#else
#error Unsupported Linux CPU
#endif
static long receive(U8 *p, U32 n) { return console(READ_OP, 0, p, n); }
static long sendout(const U8 *p, U32 n) { return console(WRITE_OP, 1, p, n); }
static void finish(int status) {
  console(EXIT_OP, status, 0, 0);
  __builtin_unreachable();
}
