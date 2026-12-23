# Rebuild the discord.py ABI alias from the pinned official Opus source.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$source = Join-Path $root '.release-tools/audio-minimal/opus-1.5.2'
$archive = "$source.tar.gz"
if ((Get-FileHash $archive -Algorithm SHA256).Hash -ne '65C1D2F78B9F2FB20082C38CBE47C951AD5839345876E46941612EE87F9A7CE1') { throw 'Opus source hash mismatch' }
$vswhere = "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe"
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$build = Join-Path $root '.release-build/discord-opus'
$prefix = Join-Path $root '.release-tools/audio-production/discord-opus'
$cmake = "$vs/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe"
$ninja = "$vs/Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe"
$batch = @"
@echo off
call "$vs/VC/Auxiliary/Build/vcvars64.bat"
if errorlevel 1 exit /b 1
"$cmake" -S "$source" -B "$build" -G Ninja -DCMAKE_MAKE_PROGRAM="$ninja" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" -DOPUS_BUILD_SHARED_LIBRARY=ON -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF -DOPUS_DNN=OFF
if errorlevel 1 exit /b 1
"$cmake" --build "$build" --parallel 2
if errorlevel 1 exit /b 1
"$cmake" --install "$build"
"@
$batchPath = Join-Path $root '.release-build/rebuild-discord-opus.cmd'
[IO.File]::WriteAllText($batchPath, $batch)
& cmd.exe /c $batchPath
if ($LASTEXITCODE) { throw 'Opus build failed' }
New-Item -ItemType Directory -Force "$prefix/discord-bin" | Out-Null
Copy-Item -LiteralPath "$prefix/bin/opus.dll" -Destination "$prefix/discord-bin/libopus-0.x64.dll"
# Review a changed compiler output hash before updating packaging/audio-runtime.json.
Get-FileHash "$prefix/discord-bin/libopus-0.x64.dll" -Algorithm SHA256
