// The first width*height RGBA pixels and all trailing state belong to the
// application. Presenters must never change this memory between calls.
static U32 width, height, canvas_span;
static U64 frame, buttons;
static U8 *const pixels = buffer;
static char canvas_title[81] = "Sweat";

static int canvas_init(U32 span) {
  canvas_span = span;
  width = word(152);
  height = word(156);
  if (!width || width > 4096 || !height || height > 4096 || width * height > span / 4)
    return 0;
  if (directory[72])
    for (U32 j = 0; j < 80; j++)
      canvas_title[j] = (char)directory[72 + j];
  return 1;
}

static int step(void) {
  (void)swt_entry(++frame, buttons, buffer, canvas_span);
  return 0;
}

static int number_out(U64 n, U8 suffix) {
  U8 str[24];
  int p = 23;
  str[p] = suffix;
  do {
    str[--p] = '0' + n % 10;
    n /= 10;
  } while (n);
  return output(str + p, 24 - p);
}

static int ppm(void) {
  static U8 rgb[3 * 16384];
  if (output((const U8 *)"P6\n", 3) || number_out(width, ' ') || number_out(height, '\n') ||
      output((const U8 *)"255\n", 4))
    return 4;
  for (U32 offset = 0; offset < width * height; offset += 16384) {
    U32 n = width * height - offset;
    if (n > 16384)
      n = 16384;
    for (U32 i = 0; i < n; i++)
      for (U32 k = 0; k < 3; k++)
        rgb[3 * i + k] = pixels[4 * (offset + i) + k];
    if (output(rgb, 3 * n))
      return 4;
  }
  return 0;
}

#ifdef __APPLE__
static const U32 metal = 1;
#include "window.h"
#else
static void key(U32 code, const U32 keys[10], int down) {
  for (U32 i = 0; i < 10; i++)
    if (keys[i] == code) {
      if (down)
        buttons |= 1ull << i;
      else
        buttons &= ~(1ull << i);
    }
}
#if defined(_WIN32)
// Win64 LLP64, both x64 and ARM64. No SDK or C runtime in the blank host.
typedef unsigned short Wide;
typedef long long Result;
typedef struct {
  U32 style;
  Result (*proc)(void *, U32, U64, Result);
  int class_bytes, window_bytes;
  void *instance, *icon, *cursor, *brush;
  const Wide *menu, *name;
} WindowClass;
typedef struct {
  void *window;
  U32 id;
  U64 w;
  Result l;
  U32 time;
  int x, y;
  U32 reserved;
} Message;
typedef struct {
  int left, top, right, bottom;
} Rect;
typedef struct {
  U32 size;
  int width, height;
  Wide planes, bpp;
  U32 format, bytes, xres, yres, colors, important;
  U32 masks[3];
} Bitmap;
_Static_assert(sizeof(WindowClass) == 72 && sizeof(Message) == 48 && sizeof(Bitmap) == 52,
               "Win64 ABI mismatch");
WIN void *GetModuleHandleW(const Wide *);
WIN int MultiByteToWideChar(U32, U32, const char *, int, Wide *, int);
WIN void Sleep(U32);
WIN U64 GetTickCount64(void);
WIN Wide RegisterClassW(const WindowClass *);
WIN void *CreateWindowExW(U32, const Wide *, const Wide *, U32, int, int, int, int, void *, void *,
                          void *, void *);
WIN Result DefWindowProcW(void *, U32, U64, Result);
WIN int DestroyWindow(void *);
WIN int AdjustWindowRect(Rect *, U32, int);
WIN int PeekMessageW(Message *, void *, U32, U32, U32);
WIN int TranslateMessage(const Message *);
WIN Result DispatchMessageW(const Message *);
WIN void *GetDC(void *);
WIN int ReleaseDC(void *, void *);
WIN void *LoadCursorW(void *, const Wide *);
WIN int StretchDIBits(void *, int, int, int, int, int, int, int, int, const void *, const Bitmap *,
                      U32, U32);

static int closed;
static Result window_proc(void *window, U32 id, U64 w, Result l) {
  if (id == 2) { // WM_DESTROY
    closed = 1;
    return 0;
  }
  if (id == 8) // WM_KILLFOCUS
    buttons = 0;
  if (id == 0x100 || id == 0x101) { // WM_KEYDOWN / WM_KEYUP
    static const U32 keys[] = {37, 39, 38, 40, 32, 'W', 'S', 'A', 'D', 13};
    if (w == 27 && id == 0x100)
      DestroyWindow(window);
    else
      key((U32)w, keys, id == 0x100);
    return 0;
  }
  return DefWindowProcW(window, id, w, l);
}

static int window_loop(U64 max_frames) {
  static const Wide name[] = L"SweatCanvas";
  Wide title[81];
  if (!MultiByteToWideChar(65001, 0, canvas_title, -1, title, 81))
    return 5;
  void *instance = GetModuleHandleW(0);
  WindowClass cls = {0, window_proc, 0, 0, instance, 0, LoadCursorW(0, (const Wide *)32512),
                     0, 0, name};
  const U32 style = 0x10ca0000; // visible, titled, system menu, minimize
  Rect rect = {0, 0, (int)width, (int)height};
  if (!RegisterClassW(&cls) || !AdjustWindowRect(&rect, style, 0))
    return 5;
  void *w = CreateWindowExW(0, name, title, style, (int)0x80000000u, (int)0x80000000u,
                            rect.right - rect.left, rect.bottom - rect.top, 0, 0, instance, 0);
  if (!w)
    return 5;
  // BI_BITFIELDS accepts RGBA bytes directly. A negative height selects top-down rows.
  Bitmap image = {40, (int)width, -(int)height, 1, 32, 3, 0, 0, 0, 0, 0,
                  {0x0000ff, 0x00ff00, 0xff0000}};
  int rc = 0;
  while (!closed && (!max_frames || frame < max_frames)) {
    U64 start = GetTickCount64();
    Message msg;
    while (PeekMessageW(&msg, 0, 0, 0, 1)) {
      TranslateMessage(&msg);
      DispatchMessageW(&msg);
    }
    if (closed)
      break;
    step();
    void *dc = GetDC(w);
    if (!dc)
      return 5;
    int rows = StretchDIBits(dc, 0, 0, width, height, 0, 0, width, height, pixels, &image, 0,
                             0x00cc0020); // SRCCOPY
    ReleaseDC(w, dc);
    if (rows == -1) {
      rc = 5;
      break;
    }
    U64 elapsed = GetTickCount64() - start;
    if (elapsed < 16)
      Sleep((U32)(16 - elapsed));
  }
  if (!closed)
    DestroyWindow(w);
  return rc || !max_frames ? rc : number_out(0, '\n');
}
#else
// Linux LP64. Bind Xlib only when a window is requested. Xlib handles display
// selection, authentication, keyboard mapping and the X11 / XWayland transport.
extern void *dlopen(const char *, int);
extern void *dlsym(void *, const char *);
extern int dlclose(void *);
typedef struct {
  long sec, ns;
} Time;
extern int clock_gettime(int, Time *);
extern int nanosleep(const Time *, Time *);
typedef unsigned long XID;
typedef union {
  int type;
  long pad[24];
  struct {
    int type;
    unsigned long serial;
    int sent;
    void *display;
    XID window, message;
    int format;
    long data[5];
  } client;
} XEvent;
typedef struct {
  int width, height, offset, format;
  char *data;
  int order, unit, bit_order, pad, depth, stride, bpp;
  unsigned long red, green, blue;
} XImagePrefix;
typedef struct {
  long flags;
  int x, y, width, height, min_w, min_h, max_w, max_h, rest[9];
} SizeHints;

static U64 now_ns(void) {
  Time time;
  if (clock_gettime(1, &time)) // CLOCK_MONOTONIC
    return 0;
  return (U64)time.sec * 1000000000 + time.ns;
}

static int present_x11(void *lib, U64 max_frames) {
#define LOAD(ret, name, ...)                                                                     \
  ret(*name)(__VA_ARGS__) = (ret(*)(__VA_ARGS__))dlsym(lib, #name);                             \
  if (!name)                                                                                    \
    return 5
  LOAD(void *, XOpenDisplay, const char *);
  LOAD(int, XCloseDisplay, void *);
  LOAD(int, XDefaultScreen, void *);
  LOAD(XID, XDefaultRootWindow, void *);
  LOAD(void *, XDefaultVisual, void *, int);
  LOAD(int, XDefaultDepth, void *, int);
  LOAD(void *, XDefaultGC, void *, int);
  LOAD(XID, XCreateSimpleWindow, void *, XID, int, int, U32, U32, U32, XID, XID);
  LOAD(int, XSelectInput, void *, XID, long);
  LOAD(int, XMapWindow, void *, XID);
  LOAD(int, XStoreName, void *, XID, const char *);
  LOAD(XID, XInternAtom, void *, const char *, int);
  LOAD(int, XChangeProperty, void *, XID, XID, XID, int, int, const U8 *, int);
  LOAD(int, XSetWMProtocols, void *, XID, XID *, int);
  LOAD(void, XSetWMNormalHints, void *, XID, SizeHints *);
  LOAD(XImagePrefix *, XCreateImage, void *, void *, U32, int, int, char *, U32, U32, int, int);
  LOAD(int, XDestroyImage, XImagePrefix *);
  LOAD(int, XPutImage, void *, XID, void *, XImagePrefix *, int, int, int, int, U32, U32);
  LOAD(int, XFlush, void *);
  LOAD(int, XPending, void *);
  LOAD(int, XNextEvent, void *, XEvent *);
  LOAD(XID, XLookupKeysym, XEvent *, int);
#undef LOAD
  void *d = XOpenDisplay(0);
  if (!d)
    return 5;
  int screen = XDefaultScreen(d);
  int depth = XDefaultDepth(d, screen);
  void *visual = XDefaultVisual(d, screen);
  void *gc = XDefaultGC(d, screen);
  // Convert in small stripes so presentation needs no second full framebuffer.
  static U8 tile[65536];
  U32 rows = sizeof(tile) / (4 * width);
  if (rows > height)
    rows = height;
  XImagePrefix *image =
      XCreateImage(d, visual, depth, 2, 0, (char *)tile, width, rows, 32, 4 * width);
  int rc = 5;
  if (!image || image->order || image->bpp != 32 || image->stride != (int)width * 4 ||
      image->red != 0xff0000 || image->green != 0xff00 || image->blue != 0xff)
    goto end;
  XID w = XCreateSimpleWindow(d, XDefaultRootWindow(d), 0, 0, width, height, 0, 0, 0);
  if (!w)
    goto end;
  XStoreName(d, w, canvas_title);
  int n = 0;
  while (canvas_title[n])
    n++;
  XChangeProperty(d, w, XInternAtom(d, "_NET_WM_NAME", 0), XInternAtom(d, "UTF8_STRING", 0), 8,
                  0, (const U8 *)canvas_title, n);
  XID protocols = XInternAtom(d, "WM_PROTOCOLS", 0), close = XInternAtom(d, "WM_DELETE_WINDOW", 0);
  XSetWMProtocols(d, w, &close, 1);
  SizeHints hints = {(1 << 4) | (1 << 5), 0, 0, 0, 0, width, height, width, height, {0}};
  XSetWMNormalHints(d, w, &hints);
  XSelectInput(d, w, 3 | (1L << 17) | (1L << 21)); // keys, structure, focus
  XMapWindow(d, w);
  rc = 0;
  while (!max_frames || frame < max_frames) {
    U64 start = now_ns();
    while (XPending(d)) {
      XEvent event;
      XNextEvent(d, &event);
      if (event.type == 17 || (event.type == 33 && event.client.message == protocols &&
                              event.client.format == 32 && (XID)event.client.data[0] == close))
        goto end;
      if (event.type == 10)
        buttons = 0;
      if (event.type == 2 || event.type == 3) {
        static const U32 keys[] = {0xff51, 0xff53, 0xff52, 0xff54, 32, 'w', 's', 'a', 'd', 0xff0d};
        U32 code = (U32)XLookupKeysym(&event, 0);
        if (code == 0xff1b && event.type == 2)
          goto end;
        key(code, keys, event.type == 2);
      }
    }
    step();
    for (U32 y = 0; y < height; y += rows) {
      U32 lines = height - y < rows ? height - y : rows;
      const U8 *src = pixels + 4 * y * width;
      for (U32 i = 0; i < width * lines; i++) {
        tile[4 * i] = src[4 * i + 2];
        tile[4 * i + 1] = src[4 * i + 1];
        tile[4 * i + 2] = src[4 * i];
        tile[4 * i + 3] = 255;
      }
      XPutImage(d, w, gc, image, 0, 0, 0, y, width, lines);
    }
    XFlush(d);
    U64 elapsed = now_ns() - start;
    if (elapsed < 16666667) {
      Time delay = {0, (long)(16666667 - elapsed)};
      nanosleep(&delay, 0);
    }
  }
end:
  if (image) {
    image->data = 0; // the tile has static storage
    XDestroyImage(image);
  }
  XCloseDisplay(d);
  return rc || !max_frames ? rc : number_out(0, '\n');
}

static int window_loop(U64 max_frames) {
  void *lib = dlopen("libX11.so.6", 2);
  if (!lib)
    return 5;
  int rc = present_x11(lib, max_frames);
  dlclose(lib);
  return rc;
}
#endif
#endif

static int canvas_run(int argc, char **argv) {
  if (argc == 1)
    return window_loop(0);
  U64 frames;
  if (argc < 3 || !parse(argv[2], &frames) || !frames || frames > 100000)
    return 2;
  if (same(argv[1], "--window-frames"))
    return argc == 3 ? window_loop(frames) : 2;
  if (argc != 3 && (argc != 5 || !same(argv[3], "--buttons") || !parse(argv[4], &buttons)))
    return 2;
  int stream = same(argv[1], "--frames");
  while (frame < frames) {
    step();
    if ((stream || frame == frames) && ppm())
      return 4;
  }
  return 0;
}
