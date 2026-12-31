// Finder entry point. Embed the bundled CPython on the AppKit main thread.
#import <Cocoa/Cocoa.h>
#include <Python.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

// These alerts must also work before the bundled interpreter can start. Read only
// the existing preference with the file type and size limits used by SettingsStore.
static BOOL useChinese(void) {
    NSString *home = NSProcessInfo.processInfo.environment[@"HOME"] ?: NSHomeDirectory();
    NSString *path = [home stringByAppendingPathComponent:@"Library/Application Support/FrameTrace/data/settings.json"];
    int fd = open(path.fileSystemRepresentation, O_RDONLY | O_NOFOLLOW_ANY | O_NONBLOCK | O_CLOEXEC);
    if (fd >= 0) {
        struct stat info;
        char bytes[16385];
        ssize_t count = -1;
        if (fstat(fd, &info) == 0 && S_ISREG(info.st_mode) && info.st_nlink == 1)
            count = read(fd, bytes, sizeof(bytes));
        close(fd);
        if (count > 0 && (size_t)count < sizeof(bytes)) {
            NSData *data = [NSData dataWithBytes:bytes length:count];
            id settings = [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
            if ([settings isKindOfClass:NSDictionary.class]) {
                if ([settings[@"language"] isEqual:@"zh"]) return YES;
                if ([settings[@"language"] isEqual:@"en"]) return NO;
            }
        }
    }
    NSString *first = NSLocale.preferredLanguages.firstObject.lowercaseString;
    return [first isEqualToString:@"zh"] || [first hasPrefix:@"zh-"] || [first hasPrefix:@"zh_"];
}

static BOOL shouldOpen(void) {
    NSNumber *readOnly = nil;
    [NSBundle.mainBundle.bundleURL getResourceValue:&readOnly forKey:NSURLVolumeIsReadOnlyKey error:NULL];
    if (!readOnly.boolValue) return YES;

    BOOL zh = useChinese();
    [NSApplication sharedApplication];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = zh ? @"安装帧迹" : @"Install FrameTrace";
    alert.informativeText = zh
        ? @"请将 FrameTrace.app 拖入「应用程序」，推出磁盘映像后从「应用程序」打开。"
        : @"Drag FrameTrace.app to Applications. Eject the disk image, then open FrameTrace from Applications.";
    [alert addButtonWithTitle:zh ? @"退出" : @"Quit"];
    [alert addButtonWithTitle:zh ? @"继续打开" : @"Open Anyway"];
    [NSApp activate];
    return [alert runModal] == NSAlertSecondButtonReturn;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *root = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"FrameTrace"];
        NSString *home = [root stringByAppendingPathComponent:@"runtime/python"];
        NSString *python = [home stringByAppendingPathComponent:@"bin/python3.12"];
        BOOL smoke = argc == 2 && strcmp(argv[1], "--self-test") == 0;
        if (!smoke && !shouldOpen()) return 0;
        // Finder and isolated runners can start without a UTF-8 locale.
        // Set it before CPython decodes paths, argv or the Chinese desktop log.
        PyPreConfig pre;
        PyPreConfig_InitIsolatedConfig(&pre);
        pre.utf8_mode = 1;
        PyStatus status = Py_PreInitialize(&pre);
        PyConfig cfg;
        PyConfig_InitIsolatedConfig(&cfg);
        cfg.write_bytecode = 0;
        cfg.parse_argv = 0;
        if (!PyStatus_Exception(status))
            status = PyConfig_SetString(&cfg, &cfg.stdio_encoding, L"utf-8");
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&cfg, &cfg.home, home.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&cfg, &cfg.executable, python.fileSystemRepresentation);
        char *args[] = {"FrameTrace", (char *)root.fileSystemRepresentation, smoke ? "check" : "start"};
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesArgv(&cfg, 3, args);
        // Exit 2 means launcher.main already showed a localized error. Uncaught
        // bootstrap errors exit with 1 and still need the native fallback below.
        if (!PyStatus_Exception(status))
            status = PyConfig_SetString(&cfg, &cfg.run_command,
                L"import sys; sys.path.insert(0, sys.argv[1]); from frametrace.mac_app import main; "
                 "raise SystemExit(2 if main(sys.argv[2] == 'check') else 0)");
        if (!PyStatus_Exception(status))
            status = Py_InitializeFromConfig(&cfg);
        PyConfig_Clear(&cfg);
        int result = PyStatus_Exception(status) ? 1 : Py_RunMain();
        if (result && result != 2 && !smoke) {
            BOOL zh = useChinese();
            [NSApplication sharedApplication];
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = zh ? @"帧迹未能启动" : @"FrameTrace could not start";
            alert.informativeText = zh
                ? @"请将完整的 FrameTrace.app 拖入「应用程序」，确认用户资料目录可写后重试。"
                : @"Drag the complete FrameTrace.app to Applications. Check that you can write to the user data folder and try again.";
            [alert addButtonWithTitle:zh ? @"好" : @"OK"];
            [NSApp activate];
            [alert runModal];
        }
        return result;
    }
}
