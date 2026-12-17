// Finder entry point. Embed the bundled CPython on the AppKit main thread.
#import <Cocoa/Cocoa.h>
#include <Python.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *root = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"FrameTrace"];
        NSString *home = [root stringByAppendingPathComponent:@"runtime/python"];
        NSString *python = [home stringByAppendingPathComponent:@"bin/python3.12"];
        BOOL smoke = argc == 2 && strcmp(argv[1], "--self-test") == 0;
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
        if (!PyStatus_Exception(status))
            status = PyConfig_SetString(&cfg, &cfg.run_command,
                L"import sys; sys.path.insert(0, sys.argv[1]); from frametrace.mac_app import main; "
                 "raise SystemExit(main(sys.argv[2] == 'check'))");
        if (!PyStatus_Exception(status))
            status = Py_InitializeFromConfig(&cfg);
        PyConfig_Clear(&cfg);
        int result = PyStatus_Exception(status) ? 1 : Py_RunMain();
        if (result && !smoke) {
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = @"帧迹未能启动";
            alert.informativeText = @"请将完整的 FrameTrace.app 拖入「应用程序」，确认用户资料目录可写后重试。";
            [alert runModal];
        }
        return result;
    }
}
