param(
    [Parameter(Mandatory)] [string] $RepoRoot,
    [Parameter(Mandatory)] [string] $JdkHome,
    [Parameter(Mandatory)] [string] $JsonJar,
    [string] $ScratchRoot = $PSScriptRoot
)
$ErrorActionPreference='Stop'
$source=Join-Path $RepoRoot 'android/src/cn/family/voicediary'
$stage=Join-Path $ScratchRoot ('classes-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage|Out-Null
$scripts=Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.java' | ForEach-Object FullName
& "$JdkHome\bin\javac.exe" '-J-Duser.language=en' -encoding UTF-8 -d $stage -cp $JsonJar $scripts "$source\DiaryUpdater.java" "$source\UpdateProvider.java"
if($LASTEXITCODE){throw 'compile failed'}
Push-Location -LiteralPath $stage
try{
    & "$JdkHome\bin\java.exe" '-Dstdout.encoding=UTF-8' '-Dstderr.encoding=UTF-8' -cp ".;$JsonJar" cn.family.voicediary.TestUpdates
    if($LASTEXITCODE){throw 'offline updater verification failed'}
} finally {Pop-Location}
