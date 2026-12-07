param([Parameter(Mandatory=$true)][int]$TargetProcessId, [Parameter(Mandatory=$true)][long]$OwnerHandle)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class OfflineModelDialogTest {
  public delegate bool EnumProc(IntPtr handle, IntPtr state);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc callback, IntPtr state);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr handle, out uint process);
  [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr handle, uint command);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr handle, StringBuilder value, int size);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr handle, uint message, IntPtr wparam, IntPtr lparam);
}
'@
$script:dialogHandle = [IntPtr]::Zero
$callback = [OfflineModelDialogTest+EnumProc]{ param($handle, $state)
  $windowProcess = [uint32]0
  [void][OfflineModelDialogTest]::GetWindowThreadProcessId($handle, [ref]$windowProcess)
  $className = New-Object Text.StringBuilder 128
  [void][OfflineModelDialogTest]::GetClassName($handle, $className, 128)
  if ($windowProcess -eq $TargetProcessId -and $className.ToString() -eq '#32770' -and
      [OfflineModelDialogTest]::GetWindow($handle, 4).ToInt64() -eq $OwnerHandle) {
    $script:dialogHandle = $handle
    return $false
  }
  return $true
}
[void][OfflineModelDialogTest]::EnumWindows($callback, [IntPtr]::Zero)
if ($script:dialogHandle -eq [IntPtr]::Zero) { throw 'Original test-owned native dialog not found' }
if (-not [OfflineModelDialogTest]::PostMessage($script:dialogHandle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)) { throw 'Original native dialog could not be cancelled' }
