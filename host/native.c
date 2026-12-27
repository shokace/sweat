// Small, ahead-of-time linked platform entry point for Sweat CPU functions.
// The platform calls swt_entry directly. No instruction loop, JIT or loader.
typedef unsigned char U8;
typedef unsigned int U32;
typedef unsigned long long U64;
extern U64 swt_entry(U64 a, U64 b, U8 *buffer, U64 length);
static const volatile U8 directory[MAP_SIZE] __attribute__((used, aligned(16))) =
    "SWT6:HOST:EMPTY!";
#define SWT_MAX_WINDOW (8u << 20)
static U8 buffer[SWT_MAX_WINDOW] __attribute__((aligned(64)));
static U32 word(U32 i) {
  return directory[i] | (U32)directory[i + 1] << 8 | (U32)directory[i + 2] << 16 |
         (U32)directory[i + 3] << 24;
}
#ifdef __APPLE__
#include <unistd.h>
static long receive(U8 *p, U32 n) { return read(0, p, n); }
static long sendout(const U8 *p, U32 n) { return write(1, p, n); }
#elif defined(_WIN32)
#define WIN __declspec(dllimport)
WIN void *GetStdHandle(U32);
WIN int ReadFile(void *, void *, U32, U32 *, void *);
WIN int WriteFile(void *, const void *, U32, U32 *, void *);
WIN char *GetCommandLineA(void);
WIN __declspec(noreturn) void ExitProcess(U32);
static long receive(U8 *p, U32 n) {
  U32 len = 0;
  // ERROR_BROKEN_PIPE for closed stdin.
  return ReadFile(GetStdHandle(-10), p, n, &len, 0) ? (long)len : 0;
}
static long sendout(const U8 *p, U32 n) {
  U32 len = 0;
  return WriteFile(GetStdHandle(-11), p, n, &len, 0) ? (long)len : -1;
}
#else
#include "linux_io.h"
#endif
static int output(const U8 *p, U32 n) {
  while (n) {
    long k = sendout(p, n);
    if (k <= 0)
      return 4;
    p += k;
    n -= (U32)k;
  }
  return 0;
}
static int same(const char *a, const char *b) {
  while (*a && *a == *b) {
    a++;
    b++;
  }
  return *a == *b;
}
static int parse(const char *s, U64 *n) {
  if (!*s)
    return 0;
  *n = 0;
  do {
    U32 d = *s++ - '0';
    if (d >= 10 || *n > (~0ull - d) / 10)
      return 0;
    *n = 10 * (*n) + d;
  } while (*s);
  return 1;
}
static int print_result(U64 value) {
  U8 str[24];
  int p = 23;
  str[p] = '\n';
  do {
    str[--p] = '0' + value % 10;
    value /= 10;
  } while (value);
  return output(str + p, 24 - p);
}
static int take(U8 *dst, U32 n) {
  U32 got = 0;
  while (got < n) {
    long k = receive(dst + got, n - got);
    if (k <= 0)
      return !got && !k ? 0 : -1;
    got += (U32)k;
  }
  return 1;
}
// Private framing for the live supervisor. Handles a stream of independent calls.
static int session(U32 span) {
  U64 h[3];
  for (;;) {
    int ok = take((U8 *)h, sizeof h);
    if (!ok)
      return 0;
    if (ok < 0 || h[2] < span || h[2] > SWT_MAX_WINDOW || take(buffer, (U32)h[2]) != 1)
      return 3;
    U64 ans = swt_entry(h[0], h[1], buffer, h[2]);
    if (output((U8 *)&ans, 8) || output(buffer, (U32)h[2]))
      return 4;
  }
}
#if defined(SWT_NATIVE_CANVAS)
#include "native_canvas.h"
#elif defined(__APPLE__)
#include "controls.h"
#endif
static int app(int argc, char **argv) {
  U32 span = word(64), controls = word(68);
  if ((word(16) & 255) != HOST_ID || !word(20) || word(20) > TEXT_SIZE || span > SWT_MAX_WINDOW ||
#if defined(SWT_NATIVE_CANVAS)
      controls || word(28) != 96 || word(24) > MAP_SIZE - 160 || !canvas_init(span))
#else
      controls > 32 || word(28) != 88 + 96 * controls || word(24) > MAP_SIZE - 64 - word(28))
#endif
    return 2;
  if (argc == 2 && same(argv[1], "--session"))
    return session(span);
#if defined(SWT_NATIVE_CANVAS)
  if (argc == 1 || same(argv[1], "--window-frames") || same(argv[1], "--frame") ||
      same(argv[1], "--frames"))
    return canvas_run(argc, argv);
#elif defined(__APPLE__)
  if (controls && (argc == 1 || (argc == 2 && same(argv[1], "--ui-test"))))
    return panel(controls, span, argc == 2);
#endif
  U64 a = 0, b = 0, times = 1;
  int in = 0, out = 0, nums = 0;
  for (int i = 1; i < argc; i++) {
    if (same(argv[i], "--stdin"))
      in = 1;
    else if (same(argv[i], "--raw"))
      out = 1;
    else if (same(argv[i], "--repeat") && i + 1 < argc) {
      if (!parse(argv[++i], &times) || !times || times > 1000000000)
        return 2;
    } else if (nums < 2 && parse(argv[i], nums ? &b : &a))
      nums++;
    else
      return 2;
  }
  U32 n = 0;
  if (in) {
    while (n < SWT_MAX_WINDOW) {
      long k = receive(buffer + n, SWT_MAX_WINDOW - n);
      if (k < 0)
        return 3;
      if (!k)
        break;
      n += (U32)k;
    }
    U8 tail;
    if ((n == SWT_MAX_WINDOW && receive(&tail, 1) != 0) || n < span)
      return 3;
  } else
    n = span;
  for (U64 i = 0; i < times; i++)
    a = swt_entry(a, b, buffer, n);
  return out ? output(buffer, n) : print_result(a);
}
#ifdef __APPLE__
int main(int argc, char **argv) { return app(argc, argv); }
#elif defined(_WIN32)
void mainCRTStartup(void) {
  static char command[32768];
  const char *source = GetCommandLineA();
  U32 i = 0;
  while (source[i]) {
    if (i + 1 >= sizeof command)
      ExitProcess(2);
    command[i] = source[i];
    i++;
  }
  char *args[32], *s = command;
  int n = 0;
  while (*s && n < 32) {
    while (*s == ' ' || *s == '\t')
      s++;
    if (!*s)
      break;
    int quote = (*s == '"');
    if (quote)
      s++;
    args[n++] = s;
    while (*s && (quote ? *s != '"' : (*s != ' ' && *s != '\t')))
      s++;
    if (*s)
      *s++ = 0;
  }
  if (*s)
    ExitProcess(2);
  ExitProcess(app(n, args));
}
#else
void sweat_start(long *s) { finish(app((int)*s, (char **)(s + 1))); }
#endif
