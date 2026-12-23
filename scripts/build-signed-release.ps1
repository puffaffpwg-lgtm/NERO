# Run manually from a normal interactive PowerShell console. Never transcript this session.
param([string]$KeyPath = (Join-Path $env:USERPROFILE '.tauri/nero.key'))
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path $PSScriptRoot -Parent
# No secret values in command arguments, history, project files or parent environment.
$taskPassword = Read-Host 'Пароль ключа updater' -AsSecureString
$taskPointer = [IntPtr]::Zero
$taskProcess = $null
$taskInfo = [System.Diagnostics.ProcessStartInfo]::new()
try {
    $taskInfo.FileName = $env:ComSpec
    $taskInfo.Arguments = '/d /c npm.cmd run release:windows'
    $taskInfo.WorkingDirectory = $taskRoot
    $taskInfo.UseShellExecute = $false
    # The Tauri CLI reads the key itself. This wrapper never opens the private file.
    $taskInfo.Environment['TAURI_SIGNING_PRIVATE_KEY'] = [IO.Path]::GetFullPath($KeyPath)
    $taskPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($taskPassword)
    $taskInfo.Environment['TAURI_SIGNING_PRIVATE_KEY_PASSWORD'] = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($taskPointer)
    $taskProcess = [System.Diagnostics.Process]::Start($taskInfo)
    $taskInfo.Environment.Remove('TAURI_SIGNING_PRIVATE_KEY') | Out-Null
    $taskInfo.Environment.Remove('TAURI_SIGNING_PRIVATE_KEY_PASSWORD') | Out-Null
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskPointer)
    $taskPointer = [IntPtr]::Zero
    $taskPassword.Dispose()
    $taskProcess.WaitForExit()
    if ($taskProcess.ExitCode -ne 0) { throw 'Release build failed. Do not publish partial artifacts.' }
} finally {
    $taskInfo.Environment.Remove('TAURI_SIGNING_PRIVATE_KEY') | Out-Null
    $taskInfo.Environment.Remove('TAURI_SIGNING_PRIVATE_KEY_PASSWORD') | Out-Null
    if ($taskPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskPointer) }
    if ($taskPassword) { $taskPassword.Dispose() }
    if ($taskProcess) { $taskProcess.Dispose() }
}
