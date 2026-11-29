// ตัวห่อ .exe ไฟล์เดียว: แตกตัวติดตั้ง .cmd ที่ฝังไว้ลง TEMP แล้วรัน (ไม่ต้องใช้สิทธิ์ผู้ดูแล)
// build: csc /target:exe /win32icon:static\aetium.ico /resource:<setup.cmd>,payload.cmd /out:Aetium-Setup-x.y.z.exe Launcher.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("Aetium Setup")]
[assembly: AssemblyProduct("Aetium")]
[assembly: AssemblyDescription("Aetium personal AI installer")]

class Launcher
{
    static int Main()
    {
        string exe = Process.GetCurrentProcess().MainModule.FileName;
        string name = Path.GetFileNameWithoutExtension(exe);
        string dir = Path.Combine(Path.GetTempPath(), "aetium-exe-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        string cmd = Path.Combine(dir, name + ".cmd");
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.cmd"))
        using (FileStream f = File.Create(cmd)) { s.CopyTo(f); }
        var psi = new ProcessStartInfo("cmd.exe", "/c \"\"" + cmd + "\"\"") { UseShellExecute = false };
        psi.WorkingDirectory = dir;
        psi.EnvironmentVariables["AETIUM_LAUNCHER_DIR"] = Path.GetDirectoryName(exe);   // ตัวติดตั้งออฟไลน์หาไฟล์ .partNN ข้างๆ exe
        int code;
        using (Process p = Process.Start(psi)) { p.WaitForExit(); code = p.ExitCode; }
        try { Directory.Delete(dir, true); } catch { }
        return code;
    }
}
