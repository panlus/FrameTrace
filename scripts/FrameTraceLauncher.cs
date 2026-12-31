using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

[assembly: AssemblyTitle("FrameTrace 帧迹")]
[assembly: AssemblyDescription("FrameTrace 帧迹 · 本地视频研究与 AI 深度分析资料库")]
[assembly: AssemblyCompany("Panlus Jing")]
[assembly: AssemblyProduct("FrameTrace")]
[assembly: AssemblyCopyright("Copyright (c) 2026 Panlus Jing")]
[assembly: AssemblyVersion("1.2.1.0")]
[assembly: AssemblyFileVersion("1.2.1.0")]

namespace FrameTraceDesktop
{
    internal static class NativeLauncher
    {
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

        [DllImport("kernel32.dll")]
        private static extern ushort GetUserDefaultUILanguage();

        // The application settings reader is not available until Python starts.
        private static void StartupError(string chinese, string english)
        {
            bool zh = (GetUserDefaultUILanguage() & 0x3ff) == 4;
            MessageBoxW(IntPtr.Zero, zh ? chinese : english, zh ? "FrameTrace 帧迹" : "FrameTrace", MB_OK | MB_ICONERROR);
        }

        private const uint MB_OK = 0x00000000;
        private const uint MB_ICONERROR = 0x00000010;

        private static string QuoteArg(string arg)
        {
            if (string.IsNullOrEmpty(arg))
                return "\"\"";
            bool needsQuotes = false;
            foreach (char c in arg)
            {
                if (char.IsWhiteSpace(c) || c == '"')
                {
                    needsQuotes = true;
                    break;
                }
            }
            if (!needsQuotes)
                return arg;

            var sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            foreach (char c in arg)
            {
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(c);
                }
            }
            if (backslashes > 0)
                sb.Append('\\', backslashes * 2);
            sb.Append('"');
            return sb.ToString();
        }

        private static string SearchPath(string exeName)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            foreach (string rawEntry in pathEnv.Split(Path.PathSeparator))
            {
                string entry = rawEntry.Trim().Trim('"');
                if (string.IsNullOrEmpty(entry))
                    continue;
                try
                {
                    if (entry.IndexOf(@"\Microsoft\WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0)
                        continue;
                    string candidate = Path.Combine(entry, exeName);
                    if (File.Exists(candidate) && new FileInfo(candidate).Length > 0)
                        return candidate;
                }
                catch
                {
                    // Ignore malformed PATH entries
                }
            }
            return null;
        }

        private static string FindPythonExecutable(string appRoot, out bool isBundled)
        {
            isBundled = false;
            string bundledW = Path.Combine(appRoot, "runtime", "python", "pythonw.exe");
            if (File.Exists(bundledW))
            {
                isBundled = true;
                return bundledW;
            }
            string bundledC = Path.Combine(appRoot, "runtime", "python", "python.exe");
            if (File.Exists(bundledC))
            {
                isBundled = true;
                return bundledC;
            }

            string venvW = Path.Combine(appRoot, ".venv", "Scripts", "pythonw.exe");
            if (File.Exists(venvW))
                return venvW;

            string onPathW = SearchPath("pythonw.exe");
            if (!string.IsNullOrEmpty(onPathW))
                return onPathW;

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string[] versions = new[] { "Python314", "Python313", "Python312" };
            foreach (string ver in versions)
            {
                if (!string.IsNullOrEmpty(localAppData))
                {
                    string userInstall = Path.Combine(localAppData, "Programs", "Python", ver, "pythonw.exe");
                    if (File.Exists(userInstall))
                        return userInstall;
                }
                string rootInstall = Path.Combine(@"C:\", ver, "pythonw.exe");
                if (File.Exists(rootInstall))
                    return rootInstall;
            }

            string onPathC = SearchPath("python.exe");
            if (!string.IsNullOrEmpty(onPathC))
                return onPathC;

            return null;
        }

        [STAThread]
        private static int Main(string[] args)
        {
            string appRoot = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string serverPy = Path.Combine(appRoot, "server.py");
            if (!File.Exists(serverPy))
            {
                StartupError(
                    "未找到 FrameTrace 核心程序文件（server.py）。\n请将 FrameTrace.exe 保留在安装根目录中运行，或通过桌面快捷方式启动。",
                    "Cannot find server.py. Keep FrameTrace.exe in the installation folder or use the desktop shortcut."
                );
                return 1;
            }

            bool isBundled;
            string pythonExe = FindPythonExecutable(appRoot, out isBundled);
            if (string.IsNullOrEmpty(pythonExe))
            {
                StartupError(
                    "未检测到可用的 Python 运行时（runtime\\python\\pythonw.exe 或系统 Python 3.12+）。\n如使用安装包，请重新运行 FrameTrace 安装向导修复；如使用源码目录，请先安装 Python 3.12+。",
                    "No Python runtime was found. Run FrameTrace Setup again to repair the installation. For a source checkout, install Python 3.12 or later."
                );
                return 1;
            }

            var cmdArgs = new List<string> { "-B", "-m", "frametrace.launcher" };
            if (args != null)
            {
                foreach (string a in args)
                    cmdArgs.Add(QuoteArg(a));
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = string.Join(" ", cmdArgs.ToArray()),
                WorkingDirectory = appRoot,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            if (isBundled)
            {
                psi.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            }

            string nodeDir = Path.Combine(appRoot, "runtime", "node");
            if (Directory.Exists(nodeDir))
            {
                string existingPath = psi.EnvironmentVariables["PATH"] ?? string.Empty;
                psi.EnvironmentVariables["PATH"] = nodeDir + Path.PathSeparator + existingPath;
            }
            string toolsDir = Path.Combine(appRoot, "tools");
            if (Directory.Exists(toolsDir))
            {
                string existingPath = psi.EnvironmentVariables["PATH"] ?? string.Empty;
                psi.EnvironmentVariables["PATH"] = toolsDir + Path.PathSeparator + existingPath;
            }

            try
            {
                Process proc = Process.Start(psi);
                if (proc == null)
                {
                    StartupError("无法拉起 FrameTrace 后台服务进程。", "Could not start the FrameTrace background service.");
                    return 1;
                }
                if (args != null && Array.IndexOf(args, "--stop") >= 0)
                {
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
                return 0;
            }
            catch (Exception ex)
            {
                StartupError(
                    "启动 FrameTrace 失败：\n" + ex.Message,
                    "Could not start FrameTrace.\n" + ex.Message
                );
                return 1;
            }
        }
    }
}
