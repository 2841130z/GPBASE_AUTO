using System;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;

class Launcher
{
    const int PORT = 8777;
    static string Root;

    static int Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; } catch { }
        Console.Title = "GP Base 生成器";
        Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');

        Console.WriteLine("============================================================");
        Console.WriteLine(" GP Base 生成器");
        Console.WriteLine(" 目录: " + Root);
        Console.WriteLine("============================================================");

        if (PortOpen())
        {
            Console.WriteLine("端口 " + PORT + " 已经在运行，直接打开浏览器。");
            OpenBrowser();
            Thread.Sleep(2000);
            return 0;
        }

        string why;
        string py = FindPython(out why);
        if (py == null)
        {
            Console.WriteLine();
            Console.WriteLine("[错误] 找不到可用的 Python 运行环境。");
            Console.WriteLine(why);
            Console.WriteLine("  请安装 Python 3.10+ (勾选 Add to PATH)，然后双击 安装环境.bat");
            Pause();
            return 1;
        }
        Console.WriteLine("Python: " + py);
        Console.WriteLine();

        var psi = new ProcessStartInfo();
        psi.FileName = py;
        psi.Arguments = "app.py";
        psi.WorkingDirectory = Root;
        psi.UseShellExecute = false;

        Process proc;
        try
        {
            proc = Process.Start(psi);
        }
        catch (Exception e)
        {
            Console.WriteLine("[错误] 启动失败: " + e.Message);
            Pause();
            return 1;
        }

        bool up = false;
        for (int i = 0; i < 160; i++)
        {
            if (PortOpen()) { up = true; break; }
            if (proc != null && proc.HasExited) break;
            Thread.Sleep(250);
        }

        if (up)
        {
            Console.WriteLine();
            Console.WriteLine(">>> 已就绪: http://127.0.0.1:" + PORT);
            Console.WriteLine(">>> 关闭这个窗口即可停止服务");
            Console.WriteLine(">>> 日志: " + Path.Combine(Root, @"logs\app.log"));
            Console.WriteLine();
            OpenBrowser();
        }
        else
        {
            Console.WriteLine();
            Console.WriteLine("[错误] 服务没能启动，请看上面的报错。");
            Console.WriteLine("      日志文件: " + Path.Combine(Root, @"logs\app.log"));
            Pause();
            return 1;
        }

        if (proc != null)
        {
            proc.WaitForExit();
            int code = proc.ExitCode;
            Console.WriteLine();
            Console.WriteLine("服务已退出 (code " + code + ")");
            if (code != 0)
            {
                Console.WriteLine("日志文件: " + Path.Combine(Root, @"logs\app.log"));
                Pause();
            }
            return code;
        }
        return 0;
    }

    static string FindPython(out string why)
    {
        var cands = new System.Collections.Generic.List<string>();
        cands.Add(Path.Combine(Root, @".venv\Scripts\python.exe"));
        cands.Add(Path.Combine(Root, @"venv\Scripts\python.exe"));

        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in pathEnv.Split(';'))
        {
            if (dir.Trim().Length == 0) continue;
            try
            {
                string p = Path.Combine(dir.Trim(), "python.exe");
                if (File.Exists(p)) cands.Add(p);
            }
            catch { }
        }
        string la = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        cands.Add(Path.Combine(la, @"Programs\Python\Python312\python.exe"));
        cands.Add(Path.Combine(la, @"Programs\Python\Python311\python.exe"));
        cands.Add(Path.Combine(la, @"Programs\Python\Python310\python.exe"));
        cands.Add(@"C:\Python312\python.exe");
        cands.Add(@"C:\Python310\python.exe");

        var tried = new StringBuilder();
        foreach (string c in cands)
        {
            if (!File.Exists(c)) continue;
            if (HasDeps(c)) { why = ""; return c; }
            tried.AppendLine("  " + c + "  (缺少 numpy/pillow/imageio-ffmpeg)");
        }
        why = tried.Length > 0 ? (" 已找到但缺依赖:\n" + tried.ToString())
                               : "  没有找到任何 python.exe";
        return null;
    }

    static bool HasDeps(string python)
    {
        try
        {
            var psi = new ProcessStartInfo();
            psi.FileName = python;
            psi.Arguments = "-c \"import numpy,PIL,imageio_ffmpeg\"";
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            using (var p = Process.Start(psi))
            {
                p.StandardOutput.ReadToEnd();
                p.StandardError.ReadToEnd();
                if (!p.WaitForExit(15000)) { try { p.Kill(); } catch { } return false; }
                return p.ExitCode == 0;
            }
        }
        catch { return false; }
    }

    static bool PortOpen()
    {
        try
        {
            using (var c = new TcpClient())
            {
                var t = c.ConnectAsync("127.0.0.1", PORT);
                if (!t.Wait(400)) return false;
                return c.Connected;
            }
        }
        catch { return false; }
    }

    static void OpenBrowser()
    {
        try { Process.Start(new ProcessStartInfo("http://127.0.0.1:" + PORT) { UseShellExecute = true }); }
        catch { }
    }

    static void Pause()
    {
        Console.WriteLine();
        Console.WriteLine("按任意键退出...");
        try { Console.ReadKey(true); } catch { }
    }
}
