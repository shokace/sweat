// Native host pack ABI 1. Only the fixed data page varies by application.
typedef unsigned char U8;
typedef unsigned int U32;
typedef unsigned long long U64;
typedef signed long long I64;
#define SWT_PAGE_SIZE 32768
#define MAX_N 256
#define SWT_INPUT_CAP (8u << 20)
#define MAX_PIXELS (4096u * 1024u)
#ifndef HOST_ID
#error HOST_ID required
#endif

// Distinct immutable section, no application-supplied addresses or executable
// bytes.
static const volatile U8 embedded[SWT_PAGE_SIZE]
    __attribute__((aligned(16), used)) = {'S', 'W', 'T', '4', ':',    'P',
                                          'O', 'R', 'T', 'A', 'B',    'L',
                                          'E', ':', 'v', '1', HOST_ID};
static const volatile U8 *page = embedded;
static U8 replacement[SWT_PAGE_SIZE];
typedef struct {
  U32 id;
  unsigned short op, n;
  U32 args[6];
  U64 immediate;
  U8 label[24];
} Record;
_Static_assert(sizeof(Record) == 64, "bad ABI");
static Record nodes[MAX_N];
static U64 values[MAX_N], state[MAX_N], input, frame, buttons;
static U32 width, height, count, root, variant, metal, length;
static U8 data[SWT_INPUT_CAP], pixels[MAX_PIXELS * 4], row[4096 * 3];
static int pick;
static U32 pickX, pickY, picked;

#ifdef __APPLE__
#include <stdlib.h>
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
  U32 r = 0;
  ReadFile(GetStdHandle(-10), p, n, &r, 0);
  return (long)r;
}
static long sendout(const U8 *p, U32 n) {
  U32 r = 0;
  WriteFile(GetStdHandle(-11), p, n, &r, 0);
  return (long)r;
}
#else
#include "linux_io.h"
#endif
static int output(const U8 *p, U32 n) {
  while (n) {
    long k = sendout(p, n);
    if (k <= 0)
      return 1;
    p += k;
    n -= (U32)k;
  }
  return 0;
}
static int number_out(U64 n, U8 suffix) {
  U8 buf[24];
  int i = 23;
  buf[i] = suffix;
  do {
    buf[--i] = (U8)('0' + n % 10);
    n /= 10;
  } while (n);
  return output(buf + i, 24 - i);
}
static int same(const char *a, const char *b) {
  while (*a && *a == *b) {
    a++;
    b++;
  }
  return *a == *b;
}
static int parse(const char *s, U64 *v) {
  if (!*s)
    return 0;
  *v = 0;
  while (*s) {
    U32 d = *s++ - '0';
    if (d >= 10 || *v > (~0ull - d) / 10)
      return 0;
    *v = 10 * (*v) + d;
  }
  return 1;
}
static U32 u32(U32 i) {
  return page[i] | (U32)page[i + 1] << 8 | (U32)page[i + 2] << 16 |
         (U32)page[i + 3] << 24;
}
static U32 index_of(U32 id) {
  for (U32 i = 0; i < count; i++)
    if (nodes[i].id == id)
      return i;
  return count;
}
static int initialize(void) {
  static const U8 arity[] = {0, 0, 0, 0, 1, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2,
                             2, 3, 0, 0, 1, 1, 5, 4, 3, 2, 2, 1, 1, 1, 1, 1};
  variant = u32(20);
  metal = u32(24);
  width = u32(144);
  height = u32(148);
  count = u32(152);
  if (u32(16) != HOST_ID || variant > 2 || metal > 1 || !count ||
      count > MAX_N || width > 4096 || height > 4096 || (!width) != (!height) ||
      width * height > MAX_PIXELS || u32(28) < 96 + 64 * count ||
      u32(28) > SWT_PAGE_SIZE - 64)
    return 0;
  for (U32 i = 0; i < count; i++) {
    Record *r = &nodes[i];
    for (U32 j = 0; j < 64; j++)
      ((U8 *)r)[j] = page[160 + 64 * i + j];
    if (!r->id || (i && r->id <= nodes[i - 1].id) || r->op >= sizeof arity ||
        arity[r->op] != r->n)
      return 0;
    if ((r->op >= 22 && r->op <= 25 && !width) || (r->op == 32 && width))
      return 0;
    state[i] = r->immediate;
  }
  root = index_of(u32(156));
  for (U32 i = 0; i < count; i++) {
    Record *r = &nodes[i];
    for (U32 j = 0; j < r->n; j++) {
      U32 id = index_of(r->args[j]);
      if (id >= count || (r->op != 21 && id >= i))
        return 0;
      r->args[j] = id;
    }
  }
  return root < count;
}
// Three independently measurable kernels, including a portable packed-byte sum.
static __attribute__((noinline)) U64 total(U32 mode, const U8 *p, U32 n) {
  U64 a = 0, b = 0, c = 0, d = 0;
  U32 i = 0;
  if (mode == 1) {
    for (; i + 4 <= n; i += 4) {
      a += p[i];
      b += p[i + 1];
      c += p[i + 2];
      d += p[i + 3];
    }
  } else if (mode == 2) {
    const U64 mask = 0x00ff00ff00ff00ffull;
    while (i + 8 <= n) {
      U32 chunks = (n - i) / 8;
      if (chunks > 128)
        chunks = 128;
      U64 lanes = 0;
      for (U32 j = 0; j < chunks; j++, i += 8) {
        U64 x;
        __builtin_memcpy(&x, p + i, 8);
        lanes += (x & mask) + ((x >> 8) & mask);
      }
      a += (unsigned short)lanes + (unsigned short)(lanes >> 16) +
           (unsigned short)(lanes >> 32) + (lanes >> 48);
    }
  }
  for (; i < n; i++)
    a += p[i];
  return a + b + c + d;
}
static U32 clip(I64 v, U32 cap) { return v < 0 ? 0 : v > cap ? cap : (U32)v; }
static void paint(U32 id, int op, I64 x, I64 y, U64 a, U64 b, U32 rgb) {
  if (op == 22) {
    x = 0;
    y = 0;
    a = width;
    b = height;
  }
  if (op == 25) {
    a = 1;
    b = 1;
  }
  if (x < -65536 || y < -65536 || x > 65536 || y > 65536 || a > 65536 ||
      b > 65536)
    return;
  I64 r = op == 24 ? (I64)a : 0;
  U32 l = clip(x - r, width), t = clip(y - r, height);
  U32 right = clip(x + (I64)a + (op == 24), width),
      bottom = clip(y + (op == 24 ? r + 1 : (I64)b), height);
  for (U32 j = t; j < bottom; j++)
    for (U32 i = l; i < right; i++) {
      I64 dx = i - x, dy = j - y;
      if (op == 24 && dx * dx + dy * dy > r * r)
        continue;
      U8 *q = pixels + 4 * (width * j + i);
      q[0] = rgb >> 16;
      q[1] = rgb >> 8;
      q[2] = rgb;
      q[3] = 255;
      if (pick && i == pickX && j == pickY)
        picked = id;
    }
}
static int step(void) {
  U64 sum = 0;
  int summed = 0;
  frame++;
  picked = 0;
  if (width)
    for (U32 j = 0; j < width * height; j++) {
      U8 *p = pixels + 4 * j;
      p[0] = p[1] = p[2] = 0;
      p[3] = 255;
    }
  for (U32 i = 0; i < count; i++) {
    Record *r = &nodes[i];
    U64 a = r->n ? values[r->args[0]] : 0,
        b = r->n > 1 ? values[r->args[1]] : 0,
        c = r->n > 2 ? values[r->args[2]] : 0;
    U64 x = 0;
    switch (r->op) {
    case 0:
      x = r->immediate;
      break;
    case 1:
      x = input;
      break;
    case 2:
      x = length;
      break;
    case 3:
      if (!summed) {
        sum = total(variant, data, length);
        summed = 1;
      }
      x = sum;
      break;
    case 4:
      if (a >= length)
        return 3;
      x = data[a];
      break;
    case 5:
      x = a + b;
      break;
    case 6:
      x = a - b;
      break;
    case 7:
      x = a * b;
      break;
    case 8:
      x = b ? a / b : 0;
      break;
    case 9:
      x = b ? a % b : a;
      break;
    case 10:
      x = a & b;
      break;
    case 11:
      x = a | b;
      break;
    case 12:
      x = a ^ b;
      break;
    case 13:
      x = a << (b & 63);
      break;
    case 14:
      x = a >> (b & 63);
      break;
    case 15:
      x = a == b;
      break;
    case 16:
      x = a < b;
      break;
    case 17:
      x = (I64)a < (I64)b;
      break;
    case 18:
      x = a ? b : c;
      break;
    case 19:
      x = frame;
      break;
    case 20:
      x = buttons;
      break;
    case 21:
      x = state[i];
      break;
    case 22:
      paint(r->id, 22, 0, 0, 0, 0, (U32)a);
      break;
    case 23:
      paint(r->id, 23, a, b, c, values[r->args[3]], (U32)values[r->args[4]]);
      break;
    case 24:
      paint(r->id, 24, a, b, c, 0, (U32)values[r->args[3]]);
      break;
    case 25:
      paint(r->id, 25, a, b, 0, 0, (U32)c);
      break;
    case 26:
      x = a < b ? a : b;
      break;
    case 27:
      x = a > b ? a : b;
      break;
    case 28:
      x = __builtin_popcountll(a);
      break;
    case 29:
      x = __builtin_bswap64(a);
      break;
    case 30:
    case 31: {
      if (length < 4 || a > length - 4)
        return 3;
      U32 word;
      __builtin_memcpy(&word, data + a, 4);
      x = r->op == 30 ? word : __builtin_bswap32(word);
      break;
    }
    case 32: {
      U8 byte = (U8)a;
      if (output(&byte, 1))
        return 4;
      x = byte;
      break;
    }
    default:
      return 2;
    }
    values[i] = x;
  }
  for (U32 i = 0; i < count; i++)
    if (nodes[i].op == 21)
      state[i] = values[nodes[i].args[0]];
  return 0;
}
static int ppm(void) {
  if (output((const U8 *)"P6\n", 3) || number_out(width, ' ') ||
      number_out(height, '\n') || output((const U8 *)"255\n", 4))
    return 4;
  for (U32 j = 0; j < height; j++) {
    for (U32 i = 0; i < width; i++)
      for (U32 k = 0; k < 3; k++)
        row[3 * i + k] = pixels[4 * (j * width + i) + k];
    if (output(row, 3 * width))
      return 4;
  }
  return 0;
}
#ifdef __APPLE__
#include "window.h"
#endif
// A local editor can drive a continuous session over inherited stdio.
// Accept only data records. Execution always stays in this host.
static int exact(U8 *dst, U32 size) {
  while (size) {
    long n = receive(dst, size);
    if (n <= 0)
      return 0;
    size -= (U32)n;
    dst += n;
  }
  return 1;
}
static int session(void) {
  static U32 previous[MAX_N];
  static U64 saved[MAX_N];
  for (;;) {
    U8 request;
    if (!exact(&request, 1) || !request)
      return 0;
    if (request > 2)
      return 2;
    if (request == 2) {
      U32 n = count, w = width, h = height;
      for (U32 j = 0; j < n; j++) {
        previous[j] = nodes[j].op == 21 ? nodes[j].id : 0;
        saved[j] = state[j];
      }
      if (!exact(replacement, SWT_PAGE_SIZE))
        return 2;
      for (int j = 64; j < 80; j++)
        if (embedded[j] != replacement[j])
          return 2;
      page = replacement;
      if (!initialize() || width != w || height != h)
        return 2;
      for (U32 i = 0; i < count; i++)
        if (nodes[i].op == 21)
          for (U32 j = 0; j < n; j++)
            if (previous[j] == nodes[i].id)
              state[i] = saved[j];
    }
    if (!exact((U8 *)&input, 8) || !exact((U8 *)&buttons, 8))
      return 2;
    for (U32 i = 0; i < count; i++)
      if (nodes[i].op == 32)
        return 2;
    int e = step();
    if (e)
      return e;
    if (width) {
      if (ppm())
        return 4;
    } else if (number_out(values[root], '\n'))
      return 4;
  }
}
static int app(int argc, char **argv) {
  if (!initialize())
    return 2;
  if (argc == 2 && same(argv[1], "--session"))
    return session();
  U64 frames = 1;
#ifdef __APPLE__
  U64 max_frames = 0;
#endif
  int batch = 0, stdin_mode = 0, number = 0, stream = 0;
  for (U32 i = 0; i < count; i++)
    if (nodes[i].op == 32)
      stream = 1;
  for (int i = 1; i < argc; i++) {
#ifdef __APPLE__
    if (same(argv[i], "--window-frames") && i + 1 < argc) {
      if (!parse(argv[++i], &max_frames) || !max_frames || max_frames > 100000)
        return 2;
      continue;
    }
#endif
    if (same(argv[i], "--stdin"))
      stdin_mode = 1;
    else if (same(argv[i], "--frame") && i + 1 < argc) {
      if (!parse(argv[++i], &frames) || !frames || frames > 100000)
        return 2;
      batch = 1;
    } else if (same(argv[i], "--buttons") && i + 1 < argc) {
      if (!parse(argv[++i], &buttons))
        return 2;
    } else if (same(argv[i], "--pick") && i + 2 < argc) {
      U64 x, y;
      if (!parse(argv[++i], &x) || !parse(argv[++i], &y) || x >= width ||
          y >= height)
        return 2;
      pick = 1;
      pickX = x;
      pickY = y;
      batch = 1;
    } else if (!number && parse(argv[i], &input))
      number = 1;
    else
      return 2;
  }
  if (stdin_mode) {
    while (length < SWT_INPUT_CAP) {
      long n = receive(data + length, SWT_INPUT_CAP - length);
      if (n < 0)
        return 2;
      if (!n)
        break;
      length += n;
    }
    U8 tail;
    if (length == SWT_INPUT_CAP && receive(&tail, 1) != 0)
      return 2;
  }
#ifdef __APPLE__
  if (width && !batch)
    return window_loop(max_frames);
#else
  (void)batch;
#endif
  for (U64 i = 0; i < frames; i++) {
    int e = step();
    if (e)
      return e;
  }
  if (pick)
    return number_out(picked, '\n');
  if (width)
    return ppm();
  return stream ? 0 : number_out(values[root], '\n');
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
