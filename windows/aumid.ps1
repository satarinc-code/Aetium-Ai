# ใส่ AppUserModelID "Aetium.Desktop" ให้ shortcut (.lnk) เพื่อให้หน้าต่าง Aetium บน taskbar ใช้โลโก้ Aetium
# และปักหมุด (Pin to taskbar) ได้ถูกต้อง ไม่รวมกลุ่มกับ Python  — ล้มเหลวเงียบๆ ไม่กระทบการติดตั้ง
param([Parameter(Mandatory=$true)][string[]]$Path, [string]$AppId = "Aetium.Desktop")
$code = @"
using System; using System.Runtime.InteropServices;
namespace AetiumLnk {
  [StructLayout(LayoutKind.Sequential, Pack=4)] public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit)] public struct PROPVARIANT { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPropertyStore { void GetCount(out uint c); void GetAt(uint i, out PROPERTYKEY k); void GetValue(ref PROPERTYKEY k, out PROPVARIANT v);
    void SetValue(ref PROPERTYKEY k, ref PROPVARIANT v); void Commit(); }
  [ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPersistFile { void GetClassID(out Guid g); [PreserveSig] int IsDirty(); void Load([MarshalAs(UnmanagedType.LPWStr)] string f, uint m);
    void Save([MarshalAs(UnmanagedType.LPWStr)] string f, bool r); void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f); void GetCurFile(out IntPtr f); }
  [ComImport, Guid("00021401-0000-0000-C000-000000000046")] public class ShellLink {}
  public static class Tool {
    public static void Set(string lnk, string id) {
      object o = new ShellLink(); ((IPersistFile)o).Load(lnk, 2);
      var key = new PROPERTYKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
      var v = new PROPVARIANT { vt = 31, p = Marshal.StringToCoTaskMemUni(id) };
      var ps = (IPropertyStore)o; ps.SetValue(ref key, ref v); ps.Commit();
      ((IPersistFile)o).Save(lnk, true); Marshal.FreeCoTaskMem(v.p); Marshal.ReleaseComObject(o);
    }
  }
}
"@
try {
    if (-not ("AetiumLnk.Tool" -as [type])) { Add-Type -TypeDefinition $code -ErrorAction Stop }
    foreach ($p in $Path) { if (Test-Path $p) { [AetiumLnk.Tool]::Set((Resolve-Path $p).Path, $AppId) } }
} catch { Write-Host "  (ตั้งไอคอน taskbar ไม่สำเร็จ: $($_.Exception.Message))" }
