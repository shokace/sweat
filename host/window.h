#import <AppKit/AppKit.h>
#import <Metal/Metal.h>
#import <QuartzCore/QuartzCore.h>

// Both presenters use the same RGBA buffer. GPU presentation stays optional.
static int window_loop(U64 max_frames) {
  @autoreleasepool {
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
    [NSApp finishLaunching];
    NSRect r = NSMakeRect(0, 0, width, height);
    NSWindow *w =
        [[NSWindow alloc] initWithContentRect:r
                                    styleMask:NSWindowStyleMaskTitled |
                                              NSWindowStyleMaskClosable |
                                              NSWindowStyleMaskMiniaturizable
                                      backing:NSBackingStoreBuffered
                                        defer:NO];
#ifdef SWT_NATIVE_CANVAS
    w.title = [NSString stringWithUTF8String:canvas_title] ?: @"Sweat";
#else
    w.title = @"Sweat";
#endif
    w.releasedWhenClosed = NO;
    NSView *v = [[NSView alloc] initWithFrame:r];
    w.contentView = v;
    id<MTLDevice> device = metal ? MTLCreateSystemDefaultDevice() : nil;
    id<MTLCommandQueue> queue = [device newCommandQueue];
    CAMetalLayer *layer = nil;
    id<MTLBuffer> upload = nil;
    NSUInteger pitch = (width * 4 + 255) & ~(NSUInteger)255;
    if (queue) {
      upload = [device newBufferWithLength:pitch * height
                                   options:MTLResourceStorageModeShared];
      if (upload) {
        layer = [CAMetalLayer layer];
        layer.device = device;
        layer.pixelFormat = MTLPixelFormatBGRA8Unorm;
        layer.framebufferOnly = NO;
        v.layer = layer;
      }
    }
    if (!layer)
      v.layer = [CALayer layer];
    v.wantsLayer = YES;
    if (layer)
      layer.drawableSize = CGSizeMake(width, height);
    [w center];
    [w makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    CGColorSpaceRef space = CGColorSpaceCreateDeviceRGB();
    int rc = 0, done = 0;
    while (!done && w.visible && (!max_frames || frame < max_frames)) {
      @autoreleasepool {
        NSEvent *event;
        while ((event = [NSApp nextEventMatchingMask:NSEventMaskAny
                                           untilDate:NSDate.distantPast
                                              inMode:NSDefaultRunLoopMode
                                             dequeue:YES])) {
          if (event.type == NSEventTypeKeyDown ||
              event.type == NSEventTypeKeyUp) {
            if (event.keyCode == 53 ||
                (event.keyCode == 12 &&
                 (event.modifierFlags & NSEventModifierFlagCommand)))
              done = 1;
            int keys[] = {123, 124, 126, 125, 49, 13, 1, 0, 2, 36};
            for (int i = 0; i < 10; i++)
              if (event.keyCode == keys[i]) {
                if (event.type == NSEventTypeKeyDown)
                  buttons |= 1ull << i;
                else
                  buttons &= ~(1ull << i);
              }
          } else
            [NSApp sendEvent:event];
        }
        if (done || !w.visible)
          break;
        if (!w.keyWindow)
          buttons = 0;
        if ((rc = step()))
          break;
        id<CAMetalDrawable> surface = [layer nextDrawable];
        if (layer && surface && surface.texture.width >= width &&
            surface.texture.height >= height) {
          U8 *dst = upload.contents;
          for (U32 j = 0; j < height; j++)
            for (U32 i = 0; i < width; i++) {
              U8 *p = pixels + 4 * (width * j + i),
                 *q = dst + pitch * j + 4 * i;
              q[0] = p[2];
              q[1] = p[1];
              q[2] = p[0];
              q[3] = 255;
            }
          id<MTLCommandBuffer> cmd = [queue commandBuffer];
          id<MTLBlitCommandEncoder> encoder = [cmd blitCommandEncoder];
          [encoder copyFromBuffer:upload
                     sourceOffset:0
                sourceBytesPerRow:pitch
              sourceBytesPerImage:pitch * height
                       sourceSize:MTLSizeMake(width, height, 1)
                        toTexture:surface.texture
                 destinationSlice:0
                 destinationLevel:0
                destinationOrigin:MTLOriginMake(0, 0, 0)];
          [encoder endEncoding];
          [cmd presentDrawable:surface];
          [cmd commit];
          [cmd waitUntilCompleted];
          if (cmd.status == MTLCommandBufferStatusError) {
            layer = nil;
            v.layer = [CALayer layer];
          }
        } else {
          if (layer) {
            layer = nil;
            v.layer = [CALayer layer];
          }
          NSData *copy = [NSData dataWithBytes:pixels
                                        length:width * height * 4];
          CGDataProviderRef provider =
              CGDataProviderCreateWithCFData((__bridge CFDataRef)copy);
          CGImageRef image =
              CGImageCreate(width, height, 8, 32, width * 4, space,
                            (CGBitmapInfo)kCGImageAlphaNoneSkipLast, provider,
                            NULL, false, kCGRenderingIntentDefault);
          [CATransaction begin];
          [CATransaction setDisableActions:YES];
          v.layer.contents = (__bridge id)image;
          [CATransaction commit];
          [CATransaction flush];
          CGImageRelease(image);
          CGDataProviderRelease(provider);
          [NSThread sleepForTimeInterval:1.0 / 60.0];
        }
        [NSApp updateWindows];
      }
    }
    if (max_frames)
      number_out(layer ? 1 : 0, '\n');
    CGColorSpaceRelease(space);
    return rc;
  }
}
