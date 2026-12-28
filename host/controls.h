// The executable owns the UI. Each control binds to a little-endian u32 in
// the same memory window passed to the function. Buttons send the event ID.
#import <AppKit/AppKit.h>
#define ROW(i) (152u + 96u * (i))
static NSString *caption(U32 at, U32 cap) {
  U8 s[81];
  U32 i = 0;
  while (i < cap && directory[at + i]) {
    s[i] = directory[at + i];
    i++;
  }
  s[i] = 0;
  return [NSString stringWithUTF8String:(const char *)s] ?: @"";
}
static void put32(U32 offset, U32 n) {
  for (int j = 0; j < 4; j++)
    buffer[offset + j] = (U8)(n >> (8 * j));
}
static U32 get32(U32 offset) {
  U32 n = 0;
  for (int j = 0; j < 4; j++)
    n |= (U32)buffer[offset + j] << (8 * j);
  return n;
}
@interface TearsPanel : NSObject <NSWindowDelegate>
@property(strong) NSWindow *window;
@property(strong) NSMutableArray<NSView *> *views;
@property U32 count;
@property U32 span;
@property U64 result;
- (void)change:(NSControl *)sender;
@end
@implementation TearsPanel
- (void)windowWillClose:(NSNotification *)notification {
  (void)notification;
  [NSApp terminate:nil];
}
- (void)change:(NSControl *)sender {
  U32 event = 0, value = 0;
  if (sender) {
    U32 row = ROW((U32)sender.tag), kind = word(row);
    event = word(row + 8);
    if (kind == 1)
      value = 1;
    else {
      NSInteger input = kind == 3 ? ((NSButton *)sender).state : sender.integerValue;
      value = (U32)MAX((NSInteger)word(row + 12), MIN(input, (NSInteger)word(row + 16)));
      put32(word(row + 4), value);
    }
  }
  self.result = swt_entry(event, value, buffer, self.span);
  for (U32 i = 0; i < self.count; i++) {
    U32 row = ROW(i), kind = word(row), n = get32(word(row + 4));
    id v = self.views[i];
    if (kind == 1)
      continue;
    if (kind == 3)
      [(NSButton *)v setState:n ? NSControlStateValueOn : NSControlStateValueOff];
    else if (kind == 6)
      [(NSProgressIndicator *)v setDoubleValue:n];
    else
      [(NSControl *)v setIntegerValue:n];
  }
}
@end
static int panel(U32 count, U32 span, int test) {
  @autoreleasepool {
    if (span < 4)
      return 2;
    for (U32 i = 0; i < count; i++) {
      U32 row = ROW(i);
      if (word(row) < 1 || word(row) > 6 || word(row + 4) > span - 4)
        return 2;
      if (word(row) >= 2 && word(row) <= 4)
        put32(word(row + 4), word(row + 20));
    }
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:test ? NSApplicationActivationPolicyProhibited
                                    : NSApplicationActivationPolicyRegular];
    TearsPanel *ui = [TearsPanel new];
    ui.count = count;
    ui.span = span;
    ui.views = [NSMutableArray arrayWithCapacity:count];
    CGFloat height = count * 42 + 36;
    NSRect rect = NSMakeRect(0, 0, 480, MIN(height, 650));
    NSWindow *window =
        [[NSWindow alloc] initWithContentRect:rect
                                    styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                              NSWindowStyleMaskMiniaturizable
                                      backing:NSBackingStoreBuffered
                                        defer:NO];
    window.releasedWhenClosed = NO;
    ui.window = window;
    window.delegate = ui;
    window.title = caption(72, 80);
    NSScrollView *list = [[NSScrollView alloc] initWithFrame:rect];
    list.hasVerticalScroller = height > 650;
    NSView *body = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 454, height)];
    list.documentView = body;
    window.contentView = list;
    for (U32 i = 0; i < count; i++) {
      U32 row = ROW(i), kind = word(row);
      CGFloat y = height - 48 - i * 42;
      NSString *title = caption(row + 24, 72);
      if (kind != 1 && kind != 3) {
        NSTextField *label = [NSTextField labelWithString:title];
        label.frame = NSMakeRect(22, y + 3, 185, 22);
        label.lineBreakMode = NSLineBreakByTruncatingTail;
        [body addSubview:label];
      }
      NSView *v = nil;
      switch (kind) {
      case 1:
        v = [NSButton buttonWithTitle:title target:ui action:@selector(change:)];
        break;
      case 2:
        v = [NSSlider sliderWithValue:word(row + 20)
                             minValue:word(row + 12)
                             maxValue:word(row + 16)
                               target:ui
                               action:@selector(change:)];
        break;
      case 3:
        v = [NSButton checkboxWithTitle:title target:ui action:@selector(change:)];
        break;
      case 4:
        v = [NSTextField textFieldWithString:@""];
        break;
      case 5:
        v = [NSTextField labelWithString:@""];
        break;
      case 6: {
        NSProgressIndicator *bar = [NSProgressIndicator new];
        bar.indeterminate = NO;
        bar.minValue = word(row + 12);
        bar.maxValue = word(row + 16);
        v = bar;
        break;
      }
      }
      if (kind <= 4) {
        NSControl *c = (NSControl *)v;
        c.tag = i;
        c.target = ui;
        c.action = @selector(change:);
        if (kind == 2)
          c.continuous = YES;
      }
      v.frame = kind == 1 || kind == 3 ? NSMakeRect(20, y, 412, 30) : NSMakeRect(212, y, 220, 26);
      v.toolTip = title;
      [ui.views addObject:v];
      [body addSubview:v];
    }
    [ui change:nil];
    if (test) {
      for (U32 i = 0; i < count; i++) {
        U32 row = ROW(i), kind = word(row);
        if (kind <= 4) {
          NSControl *v = (NSControl *)ui.views[i];
          if (kind == 3)
            [(NSButton *)v setState:NSControlStateValueOn];
          else if (kind != 1)
            v.integerValue = word(row + 16);
          [v sendAction:v.action to:v.target];
        }
      }
      return print_result(ui.result);
    }
    [body scrollPoint:NSMakePoint(0, height)];
    [window center];
    [window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [NSApp run];
    (void)ui.window;
    return 0;
  }
}
