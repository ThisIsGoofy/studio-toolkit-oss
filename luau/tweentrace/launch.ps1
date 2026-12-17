<#
.SYNOPSIS
TweenTrace one-command launcher (Windows).

.DESCRIPTION
1. Builds a fresh test place under out\ with Lune (kit/build_place.luau).
2. Prints the place's full path.
3. Opens it in Roblox Studio: RobloxStudioBeta.exe from TIG_STUDIO, else the
   newest %LOCALAPPDATA%\Roblox\Versions\*\RobloxStudioBeta.exe, started as
   RobloxStudioBeta.exe -task EditFile -localPlaceFile "<place>". (A PC
   without a .rbxl file association cannot open the file by itself.) If Studio
   is not found, it prints the place path, asks you to open it in Studio with
   File > Open, and still goes on to the collector. Nothing else in Studio is
   automated.
4. Waits for the runner to finish (TTRACE-DONE in the Studio log), then
   writes the report, a short summary and an evidence-record draft under
   out\results\.

The one manual step on desktop: press Play (F5) in Studio once it has opened
the place, and Stop (Shift+F5) when the Output says the session finished.

.PARAMETER Pass
desktop (default: all scenario groups), emulator or physical (the
representative subset). physical builds the place only: a phone run needs the
place published, which only the owner may decide.

.PARAMETER DryRun
Build and print everything, but do not open Studio. With -Log the collector
then reads that file instead of waiting for Studio.

.NOTES
Path parameters (-Log, -Out, -Lune, -Python) may not contain a double quote
and may not end with a backslash: Windows PowerShell 5.1 passes them to
python unescaped, so "C:\out dir\" would swallow the next arguments. Such a
value is refused (exit 2) with a message; write C:\out dir instead.

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1 -Pass emulator
#>
[CmdletBinding()]
param(
    [ValidateSet("desktop", "emulator", "physical")]
    [string]$Pass = "desktop",
    [switch]$DryRun,
    [string]$Log = "",
    [string]$Out = "",
    [int]$Timeout = 1800,
    [string]$Lune = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
# DX fix: relative -Log/-Out/-Lune/-Python values name files from the folder the
# launcher was started in; remember it before moving to the kit folder.
$StartDir = (Get-Location -PSProvider FileSystem).ProviderPath

# Security fix F7: refuse path values PowerShell 5.1 cannot pass to a native
# program intact (a trailing backslash escapes the closing quote and merges the
# following arguments; an embedded double quote is stripped or splits the value).
foreach ($pair in @(@("Log", $Log), @("Out", $Out), @("Lune", $Lune), @("Python", $Python))) {
    $name, $value = $pair
    if ($value -and $value.Contains('"')) {
        [Console]::Error.WriteLine("launch.ps1: -$name must not contain a double quote (`"). Got: $value")
        exit 2
    }
    if ($value -and $value.EndsWith("\")) {
        [Console]::Error.WriteLine("launch.ps1: -$name must not end with a backslash (write C:\out dir, not C:\out dir\). Got: $value")
        exit 2
    }
}

function Resolve-FromStart([string]$Value) {
    # an absolute path stays; a relative one is taken from the start folder
    if (-not $Value) { return $Value }
    return [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($StartDir, $Value))
}
$Log = Resolve-FromStart $Log
$Out = Resolve-FromStart $Out
# a tool given as a path (not a bare name such as "python") is resolved the same way
if ($Lune -and ($Lune.Contains("\") -or $Lune.Contains("/"))) { $Lune = Resolve-FromStart $Lune }
if ($Python -and ($Python.Contains("\") -or $Python.Contains("/"))) { $Python = Resolve-FromStart $Python }
Set-Location -LiteralPath $Kit

function Find-Studio {
    # TIG_STUDIO wins; else the newest RobloxStudioBeta.exe under %LOCALAPPDATA%\Roblox\Versions.
    $fromEnv = [Environment]::GetEnvironmentVariable("TIG_STUDIO")
    if ($fromEnv) {
        if (Test-Path -LiteralPath $fromEnv -PathType Leaf) { return $fromEnv }
        Write-Host "TIG_STUDIO is set but is not a file: $fromEnv"
        return $null
    }
    $base = [Environment]::GetEnvironmentVariable("LOCALAPPDATA")
    if (-not $base) { return $null }
    $versions = Join-Path $base "Roblox\Versions"
    if (-not (Test-Path -LiteralPath $versions -PathType Container)) { return $null }
    $found = Get-ChildItem -LiteralPath $versions -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName "RobloxStudioBeta.exe" } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        ForEach-Object { Get-Item -LiteralPath $_ } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($null -eq $found) { return $null }
    return $found.FullName
}

function Find-Tool([string]$Given, [string]$EnvName, [string[]]$Names) {
    if ($Given) { return $Given }
    $fromEnv = [Environment]::GetEnvironmentVariable($EnvName)
    if ($fromEnv) { return $fromEnv }
    foreach ($n in $Names) {
        $cmd = Get-Command $n -ErrorAction SilentlyContinue
        if ($null -ne $cmd) { return $cmd.Source }
    }
    # DEPENDENCY_MISSING (exit 4), as in docs/contracts/CONTRACTS.md section 3
    [Console]::Error.WriteLine("launch.ps1: cannot find $($Names[0]). Set $EnvName to its full path.")
    exit 4
}

$LuneExe = Find-Tool $Lune "TIG_LUNE" @("lune")
$PythonExe = Find-Tool $Python "TIG_PYTHON" @("python", "python3")
if (-not $Out) { $Out = Join-Path $Kit "out\results" }

# 0. preflight (DX fix): the chosen Python must import numpy and the analyzer
#    BEFORE anything is built or Studio is opened, so a session is never played
#    for nothing. Exit 4 (DEPENDENCY_MISSING) otherwise.
Push-Location -LiteralPath (Join-Path $Kit "analyzer")
$savedPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # a Python traceback on stderr must not abort PowerShell 5.1 here
try {
    $pre = (& $PythonExe -c "import numpy, tweentrace_analyzer.analyze, tweentrace_analyzer.collect" 2>&1 | Out-String).Trim()
    $preCode = $LASTEXITCODE
} catch {
    $pre = $_.Exception.Message
    $preCode = 9009
} finally {
    $ErrorActionPreference = $savedPref
    Pop-Location
}
if ($preCode -ne 0) {
    $why = ($pre -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
    [Console]::Error.WriteLine("launch.ps1: the Python at $PythonExe cannot run the TweenTrace analyzer (it needs numpy): $why")
    [Console]::Error.WriteLine("launch.ps1: install numpy into that Python (`"$PythonExe`" -m pip install numpy), or set TIG_PYTHON (or -Python) to a Python that has it. Nothing was built and Studio was not opened.")
    exit 4
}

# 1. build
$Rel = "out/tweentrace-$Pass.rbxl"
Write-Host "TweenTrace launcher: building the $Pass place ..."
& $LuneExe run kit/build_place.luau $Rel --pass $Pass --overwrite
if ($LASTEXITCODE -ne 0) { throw "build_place failed (exit $LASTEXITCODE)" }

# 2. the exact path
$Place = (Resolve-Path -LiteralPath $Rel).Path
Write-Host "PLACE: $Place"

# Log files changed after this moment belong to this session.
$Since = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 5

# 3. open in Studio: RobloxStudioBeta.exe -task EditFile -localPlaceFile "<place>"
#    (not Start-Process on the .rbxl: that fails "Application not found" on a PC
#    without a .rbxl file association)
$StudioArgs = "-task EditFile -localPlaceFile `"$Place`""
$ManualOpen = "Open it yourself: start Roblox Studio, then File > Open from File... and pick: $Place"
if ($Pass -eq "physical") {
    Write-Host "Physical pass: the place is built but not opened. A phone run needs it published to a private test experience (the owner's decision), then the phone's log saved and collected with -Log. See RUNBOOK.md."
    if (-not $Log) { exit 0 }
} else {
    $Studio = Find-Studio
    if ($DryRun) {
        if ($Studio) {
            Write-Host "DRY RUN: not opening Studio (would run: `"$Studio`" $StudioArgs)."
        } else {
            Write-Host "DRY RUN: not opening Studio (RobloxStudioBeta.exe not found; would ask: $ManualOpen)."
        }
    } else {
        $opened = $false
        if ($Studio) {
            try {
                Start-Process -FilePath $Studio -ArgumentList $StudioArgs
                $opened = $true
                Write-Host "Studio is opening the place. NOW: press Play (F5) in Studio. Nothing else is needed; leave Studio in front until the Output says the session finished."
            } catch {
                Write-Host "Could not start Studio ($Studio): $($_.Exception.Message)"
            }
        } else {
            Write-Host "Roblox Studio (RobloxStudioBeta.exe) was not found. Set TIG_STUDIO to its full path to have it opened for you."
        }
        if (-not $opened) {
            Write-Host "$ManualOpen"
            Write-Host "Then press Play (F5). This launcher keeps waiting for the run's log."
        }
        if ($Pass -eq "emulator") {
            Write-Host "Emulator pass: before Play, switch Studio's device emulator on and pick a phone (see RUNBOOK.md)."
        }
    }
}

# 4. wait for the run and write the reports
$CollectArgs = @("-m", "tweentrace_analyzer", "collect", "--out", $Out, "--timeout", "$Timeout")
if ($Log) {
    $CollectArgs += @("--log", $Log)
} else {
    $CollectArgs += @("--since", "$Since")
}
if ($DryRun -and -not $Log) {
    Write-Host ("DRY RUN: would run: python " + ($CollectArgs -join " "))
    exit 0
}
Push-Location -LiteralPath (Join-Path $Kit "analyzer")
try {
    & $PythonExe @CollectArgs
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
switch ($code) {
    0 { Write-Host "DONE: all scenarios collected. Open the summary file printed above." }
    3 { Write-Host "PARTIAL: some scenarios are missing or damaged; the summary lists them." }
    default { Write-Host "COLLECT FAILED (exit $code): see the message above." }
}
exit $code
