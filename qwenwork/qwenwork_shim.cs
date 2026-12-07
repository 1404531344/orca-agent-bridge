using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

class QwShim
{
    const int STARTF_USESTDHANDLES = 0x00000100;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO
    {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute;
        public int dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION
    {
        public IntPtr hProcess, hThread;
        public int dwProcessId, dwThreadId;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcess(string appName, string cmdLine, IntPtr procAttr, IntPtr threadAttr,
        bool inheritHandles, uint creationFlags, IntPtr environment, string currentDirectory,
        ref STARTUPINFO si, out PROCESS_INFORMATION pi);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForSingleObject(IntPtr handle, uint ms);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetExitCodeProcess(IntPtr handle, out uint code);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr h);

[DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr GetStdHandle(int which);

        [DllImport("kernel32.dll")]
        static extern IntPtr GetConsoleWindow();

        [DllImport("user32.dll")]
        static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        // Orca 用 cmd /d /v:off /s /c 拉起垫片，控制台窗口会闪一下（每次探活都闪）。
        // 立刻把共享控制台藏掉：stdio 是管道，隐藏窗口不影响 ACP 通信。
        // 需要看控制台调试时设 ACP_SHOW_CONSOLE=1。
        static void HideConsole()
        {
            try
            {
                if (Environment.GetEnvironmentVariable("ACP_SHOW_CONSOLE") == "1") return;
                IntPtr h = GetConsoleWindow();
                if (h != IntPtr.Zero) ShowWindow(h, 0);
            }
            catch { }
        }

    static string Quote(string s)
    {
        if (s.Length > 0 && s.IndexOf(' ') < 0 && s.IndexOf('"') < 0) return s;
        return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    static void Log(string line)
    {
        try
        {
            string path = Environment.GetEnvironmentVariable("QW_SHIM_LOG");
            if (string.IsNullOrEmpty(path)) path = @"D:\Tools\qw-office\exe-invocations.log";
            File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + line + Environment.NewLine);
        }
        catch { }
    }

    static int Main(string[] args)
    {
        HideConsole();
        string python = Environment.GetEnvironmentVariable("QW_PY");
        if (string.IsNullOrEmpty(python)) python = System.IO.Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"Programs\Python\Python312\python.exe");
        string script = Environment.GetEnvironmentVariable("QW_ACP");
        if (string.IsNullOrEmpty(script)) script = @"D:\Tools\qw-office\qw_acp.py";

        var sb = new StringBuilder();
        sb.Append(Quote(python));
        sb.Append(' ').Append(Quote(script));
        foreach (var a in args) { sb.Append(' '); sb.Append(Quote(a)); }
        string cmdLine = sb.ToString();

        Log("start pid=" + Process.GetCurrentProcess().Id + " cmd=" + cmdLine);

        var si = new STARTUPINFO();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = GetStdHandle(-10);
        si.hStdOutput = GetStdHandle(-11);
        si.hStdError = GetStdHandle(-12);

        PROCESS_INFORMATION pi;
        bool ok = CreateProcess(null, cmdLine, IntPtr.Zero, IntPtr.Zero, true, 0,
            IntPtr.Zero, null, ref si, out pi);
        if (!ok)
        {
            int err = Marshal.GetLastWin32Error();
            Log("CreateProcess failed err=" + err);
            Console.Error.WriteLine("qwenwork shim: CreateProcess failed " + err);
            return 127;
        }

        Log("child pid=" + pi.dwProcessId);
        WaitForSingleObject(pi.hProcess, 0xFFFFFFFF);
        uint code;
        GetExitCodeProcess(pi.hProcess, out code);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        Log("child exit=" + code);
        return (int)code;
    }
}
