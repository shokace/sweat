# Native SWT5 canvas

A canvas gives a Sweat entry function a window and a persistent block of pixels. The executable calls that function once per frame. The function can read input, update state and draw into the same memory. The host presents the result and leaves the bytes in place for the next frame.

## Ask for a visual application

> Make a 640 × 360 SWT5 app called sky.swt. Give it a midnight background and drifting stars. Let the arrow keys change their direction. Name the star color, speed and position records so I can change them later. Verify the executable and show me frame 60 with Right held down.

An agent can use [Code Mode](MCP.md) to create the records and edit the binary. Once you have the local desktop image, run it directly. On Windows use the `.swt.exe` suffix.

```sh
sweat inspect sky.swt
sweat verify sky.swt
./sky.swt
```

Escape or the window's close button exits. A direct launch keeps the revision it loaded. Use `sweat live sky.swt` to supervise compatible edits. A change to the canvas dimensions, title or state layout needs a fresh session.

## Capture what the function draws

| Invocation | Result |
| --- | --- |
| `./sky.swt --frame 60 --buttons 2 > right.ppm` | Start at frame 1 with Right held, run through frame 60 and save only the final image. |
| `./sky.swt --frames 120 > sequence.ppm` | Save all 120 images in order, preserving state between calls. |
| `./sky.swt --window-frames 30` | Open a bounded native preview. The final output is 1 for Metal or 0 for CPU presentation. |

Frame counts range from 1 to 100,000. Each capture process starts with zeroed memory. Headless output uses binary P6 PPM with three bytes per pixel, in RGB order. The sequence contains one full PPM header per frame. Capture has no display refresh delay. Choose a playback rate when importing the images into a video tool. For example, with FFmpeg installed, this command records four seconds at 60 frames per second.

```sh
./sky.swt --frames 240 | ffmpeg -f image2pipe -framerate 60 -c:v ppm -i - -pix_fmt yuv420p sky.mp4
```

## Binary contract

Declare one module member with operation `canvas` and operands `width height caption`. Each axis accepts 1 through 4096 pixels. The caption holds 1 through 79 printable UTF-8 bytes. A program chooses one canvas or one control panel. Pixel storage and all other state together fit within the 8 MiB memory window.

| Entry value | Meaning |
| --- | --- |
| `r0` | Frame number starting at 1 |
| `r1` | Held keyboard buttons as a bit mask |
| `n` | Byte length of the memory window |
| First `4 × width × height` bytes | Top-left origin, row-major RGBA pixels with no padding |
| Remaining bytes | Persistent application state, available to named fields and indexed operations |
| Return value | Available to normal numeric calls and sessions. The presenter ignores it. |

Button bits 0 through 9 are Left, Right, Up, Down, Space, W, S, A, D and Enter. Combine them by adding their values. For example, Right and Space give 2 + 16 = 18. Headless `--buttons` takes a decimal mask and holds it for the entire capture. Losing focus clears keys in the native window.

`put32` and `at32` take a **pixel index** of `y × width + x`. A packed little-endian word is `0xAABBGGRR`. For example, `0xFFCC8040` displays red 64, green 128 and blue 204. Alpha remains in memory and presentation ignores it. For `put8` or `at8`, multiply the pixel index by four and add 0 for red, 1 for green, 2 for blue or 3 for alpha.

Check x and y before computing an index. Memory bounds cover the whole window, so a misplaced pixel can overwrite another row or application state. To erase old pixels, the function must clear them. For motion trails it can fade the previous frame in place. If the surface is resized, move trailing fields to the new end of the image and preserve their natural alignment.

A desktop canvas has a 96-byte [SWT5 descriptor](FORMAT.md). Its first 88 bytes carry the memory span, a zero control count and the zero-padded title. Two little-endian u32 values at directory offsets 152 and 156 hold width and height. The canonical document starts at offset 160. These offsets are relative to the directory inside the executable. Use named records when editing across platforms.

## Platform support

| Desktop | Presentation |
| --- | --- |
| macOS | AppKit with Metal upload when available and a Core Animation fallback |
| Linux | glibc 2.34 or later. Interactive windows load `libX11.so.6` and use an X11 or XWayland display with 32-bit little-endian BGRX storage. Headless capture does not open a display. |
| Windows | A Win32 window with a top-down GDI bitmap |

The CPU runs the application's drawing function. Metal handles presentation on supported Macs. For exported functions on other systems the caller supplies the input values and presents the RGBA memory.

## Kit maintenance

The regular `python3 build_native.py` prepares both host families. `python3 build_native.py canvas` prepares only the canvas family. Add `all` after `canvas` for all supported cross-build targets. Each desktop architecture and slot size has a dedicated `-canvas` host. Existing console and panel programs keep their original host keys. Preparing these hosts is a kit maintenance step. Application edits use the installed hosts.

Run `python3 -m unittest discover -s tests -p test_native_canvas.py -v` to check the descriptor, actual capture output, persistent state and session ABI. Set `SWEAT_WINDOW_TEST=1` on a desktop to include a three-frame window test.
