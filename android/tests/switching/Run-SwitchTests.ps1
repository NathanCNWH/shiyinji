#requires -Version 5.1
<#
.SYNOPSIS
Build and run two isolated offline JVM passes, first preparing queues, then testing a fresh process.
.PARAMETER JsonJar
Local path to com.vaadin.external.google:android-json:0.0.20131108.vaadin1 (test only).
.PARAMETER ScratchRoot
A directory outside the source tree. Each run writes to its own switch-tests-* subdirectory.
.EXAMPLE
.\Run-SwitchTests.ps1 -JsonJar $jsonJar -ScratchRoot $testScratch
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$JsonJar,
    [Parameter(Mandatory=$true)][string]$ScratchRoot,
    [string]$JdkHome = $env:JAVA_HOME
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$java = Join-Path $JdkHome 'bin\java.exe'
$javac = Join-Path $JdkHome 'bin\javac.exe'
$lib = (Get-Item -LiteralPath $JsonJar).FullName
$android = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$pkg = Join-Path $android 'src\cn\family\voicediary'
$src = @('Transport.java','ServerBook.java','DiaryHttp.java','PcmRecorder.java') |
    ForEach-Object { (Get-Item -LiteralPath (Join-Path $pkg $_)).FullName }
$src += @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.java' -File -Recurse |
    Sort-Object FullName | ForEach-Object FullName)
$dir = Join-Path $ScratchRoot ('switch-tests-' + [Guid]::NewGuid().ToString('N'))
$classes = Join-Path $dir 'classes'
New-Item -ItemType Directory -Path $classes -Force | Out-Null
Write-Output "Scratch: $dir"
& $javac "-J-Duser.language=en" -encoding UTF-8 -source 8 -target 8 -Xlint:-options -proc:none -classpath $lib -d $classes $src
if ($LASTEXITCODE -ne 0) { throw 'JVM test compilation failed' }
foreach ($phase in @('seed','resume')) {
    & $java "-Djava.io.tmpdir=$dir" -classpath "$classes;$lib" cn.family.voicediary.SwitchingTest $phase $dir
    if ($LASTEXITCODE -ne 0) { throw "JVM test failed in $phase" }
}
