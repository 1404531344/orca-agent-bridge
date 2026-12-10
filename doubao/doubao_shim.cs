using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

class DoubaoShim
{
    const int STARTF_USESTDHANDLES = 0x00000100;
    const uint CREATE_NO_WINDOW = 0x08000000;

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

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint GetFileType(IntPtr h);

    static string Quote(string s)
    {
        if (s.Length > 0 && s.IndexOf(' ') < 0 && s.IndexOf('"') < 0) return s;
        return "\"" + s.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    }

    static void Log(string line)
    {
        try
        {
            string path = Environment.GetEnvironmentVariable("DOUBAO_SHIM_LOG");
            if (string.IsNullOrEmpty(path)) path = @"D:\Tools\doubao-agent\exe-invocations.log";
            File.AppendAllText(path, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + line + Environment.NewLine);
        }
        catch { }
    }

    static int Main(string[] args)
    {
        HideConsole();
        string python = Environment.GetEnvironmentVariable("DOUBAO_PY");
        if (string.IsNullOrEmpty(python)) python = System.IO.Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"Programs\Python\Python312\python.exe");
        string script = Environment.GetEnvironmentVariable("DOUBAO_ACP");
        if (string.IsNullOrEmpty(script)) script = @"D:\Tools\doubao-agent\doubao_acp.py";
        // 豆包分身：每个分身一个垫片（doubao2.exe、doubao3.exe …），和这个垫片放在一起的
        // <名字>.exe.txt 写着这个分身自己的桥在哪。没设 DOUBAO_ACP 时才读它。
        try
        {
            string hint = System.Reflection.Assembly.GetExecutingAssembly().Location + ".txt";
            if (Environment.GetEnvironmentVariable("DOUBAO_ACP") == null && File.Exists(hint))
            {
                string s = File.ReadAllText(hint).Trim();
                if (s.Length > 0) script = s;
            }
        }
        catch { }

        var sb = new StringBuilder();
        sb.Append(Quote(python));
        sb.Append(' ').Append(Quote(script));
        foreach (var a in args) { sb.Append(' '); sb.Append(Quote(a)); }
        string cmdLine = sb.ToString();

        Log("start pid=" + Process.GetCurrentProcess().Id + " cwd=" + Environment.CurrentDirectory + " cmd=" + cmdLine);

        var sbEnv = new StringBuilder();
        foreach (System.Collections.DictionaryEntry kv in Environment.GetEnvironmentVariables())
        {
            string k = Convert.ToString(kv.Key);
            if (k.IndexOf("ORCA", StringComparison.OrdinalIgnoreCase) >= 0 ||
                k.IndexOf("ACP", StringComparison.OrdinalIgnoreCase) >= 0 ||
                k.IndexOf("SOCK", StringComparison.OrdinalIgnoreCase) >= 0 ||
                k.IndexOf("PIPE", StringComparison.OrdinalIgnoreCase) >= 0 ||
                k.IndexOf("CHANNEL", StringComparison.OrdinalIgnoreCase) >= 0 ||
                k.IndexOf("PORT", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                sbEnv.Append(k).Append('=').Append(Convert.ToString(kv.Value)).Append("; ");
            }
        }
        Log("env: " + sbEnv);

        var si = new STARTUPINFO();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdInput = GetStdHandle(-10);
        si.hStdOutput = GetStdHandle(-11);
        si.hStdError = GetStdHandle(-12);
        Log("stdin=" + si.hStdInput + " type=" + GetFileType(si.hStdInput)
            + " stdout=" + si.hStdOutput + " type=" + GetFileType(si.hStdOutput)
            + " stderr=" + si.hStdError + " type=" + GetFileType(si.hStdError));

        PROCESS_INFORMATION pi;
        bool ok = CreateProcess(null, cmdLine, IntPtr.Zero, IntPtr.Zero, true, 0,
            IntPtr.Zero, null, ref si, out pi);
        if (!ok)
        {
            int err = Marshal.GetLastWin32Error();
            Log("CreateProcess failed err=" + err);
            Console.Error.WriteLine("doubao shim: CreateProcess failed " + err);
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
