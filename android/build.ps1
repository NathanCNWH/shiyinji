#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$SdkRoot = $env:ANDROID_HOME,
    [string]$JdkHome = '',
    [string]$BuildToolsVersion = '35.0.1'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-BuildTool {
    param([string]$Tool, [string[]]$Options)
    & $Tool @Options
    if ($LASTEXITCODE -ne 0) { throw "$Tool exited with code $LASTEXITCODE." }
}
function Find-JavaToolchain {
    $candidates = @($env:JAVA_HOME)
    $userJdks = Join-Path $env:USERPROFILE '.jdks'
    if (Test-Path -LiteralPath $userJdks) {
        $candidates += @(Get-ChildItem -LiteralPath $userJdks -Directory | Sort-Object Name -Descending | ForEach-Object FullName)
    }
    foreach ($candidate in $candidates) {
        if (!$candidate) { continue }
        $release = Join-Path $candidate 'release'
        if ((Test-Path -LiteralPath $release) -and (Test-Path -LiteralPath (Join-Path $candidate 'bin\javac.exe')) -and
            (Select-String -LiteralPath $release -Pattern '^JAVA_VERSION="(17|21)[."]' -Quiet)) {
            return $candidate
        }
    }
    throw 'Set -JdkHome to a JDK 17 or 21 installation.'
}
function Open-SigningDirectory {
    param([string]$Repo)
    $private = Join-Path $Repo 'private'
    $keys = Join-Path $private 'android-signing'
    foreach ($path in @($private, $keys)) {
        if (!(Test-Path -LiteralPath $path)) { New-Item -Path $path -ItemType Directory | Out-Null }
        $item = Get-Item -LiteralPath $path -Force
        if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Signing directory must be a local directory: $path."
        }
    }
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().User
    Invoke-BuildTool 'icacls.exe' @($keys,'/inheritance:r','/grant:r',("*" + $owner.Value + ":(OI)(CI)F"),'/q') | Out-Null
    return $keys
}

if (!$SdkRoot) { $SdkRoot = $env:ANDROID_SDK_ROOT }
if (!$SdkRoot) { throw 'Specify -SdkRoot or set ANDROID_HOME for this shell.' }
if (!$JdkHome) { $JdkHome = Find-JavaToolchain }
$tools = Join-Path $SdkRoot "build-tools\$BuildToolsVersion"
$android = Join-Path $SdkRoot 'platforms\android-35\android.jar'
$aapt = Join-Path $tools 'aapt2.exe'
$d8 = Join-Path $tools 'lib\d8.jar'
$zipalign = Join-Path $tools 'zipalign.exe'
$signer = Join-Path $tools 'lib\apksigner.jar'
$lambda = Join-Path $tools 'core-lambda-stubs.jar'
$java = Join-Path $JdkHome 'bin\java.exe'
$javac = Join-Path $JdkHome 'bin\javac.exe'
$jar = Join-Path $JdkHome 'bin\jar.exe'
$keytool = Join-Path $JdkHome 'bin\keytool.exe'
$manifest = Join-Path $PSScriptRoot 'AndroidManifest.xml'
foreach ($file in @($android,$aapt,$d8,$zipalign,$signer,$lambda,$java,$javac,$jar,$keytool,$manifest)) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing build input: $file" }
}
$project = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot 'build'
$stage = Join-Path $out ('stage-' + [Guid]::NewGuid().ToString('N'))
$classes = Join-Path $stage 'classes'
$generated = Join-Path $stage 'generated'
$dex = Join-Path $stage 'dex'
foreach ($path in @($classes,$generated,$dex)) {
    New-Item -ItemType Directory -Force -Path $path | Out-Null
}
$resources = Join-Path $stage 'resources.zip'
$raw = Join-Path $stage 'unsigned.apk'
$jars = Join-Path $stage 'classes.jar'
$aligned = Join-Path $stage 'aligned.apk'
$signed = Join-Path $stage 'signed.apk'
$version = ([xml](Get-Content -LiteralPath $manifest -Raw -Encoding UTF8)).DocumentElement.GetAttribute('versionName','http://schemas.android.com/apk/res/android')
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Unexpected APK version name' }
$apk = Join-Path $out "VoiceDiary-$version.apk"
$manifestXml = ([xml](Get-Content -LiteralPath $manifest -Raw -Encoding UTF8)).DocumentElement
$assets = New-Item -ItemType Directory -Path (Join-Path $stage 'assets')
foreach ($notice in @('LICENSE.md','LICENSE.upstream','README.md')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "vendor\webrtc-vad\$notice") -Destination (Join-Path $assets.FullName "webrtc-vad-$notice")
}
$update = [ordered]@{
    package = $manifestXml.GetAttribute('package')
    version_name = $version
    version_code = [int]$manifestXml.GetAttribute('versionCode','http://schemas.android.com/apk/res/android')
} | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText((Join-Path $assets.FullName 'diary-update.json'),$update,[System.Text.UTF8Encoding]::new($false))

Invoke-BuildTool $aapt @('compile','--dir',(Join-Path $PSScriptRoot 'res'),'-o',$resources)
Invoke-BuildTool $aapt @('link','-o',$raw,'-I',$android,'--manifest',$manifest,'--java',$generated,
    '--min-sdk-version','26','--target-sdk-version','35','-A',$assets.FullName,$resources)
$sources = @(Get-ChildItem -LiteralPath @((Join-Path $PSScriptRoot 'src'),$generated) -Filter '*.java' -File -Recurse |
    Sort-Object FullName | ForEach-Object FullName)
Invoke-BuildTool $javac (@('-encoding','UTF-8','-source','8','-target','8','-Xlint:-options','-proc:none',
    '-bootclasspath',"$android;$lambda",'-d',$classes) + $sources)
Invoke-BuildTool $jar @('cfM',$jars,'-C',$classes,'.')
Invoke-BuildTool $java @('-cp',$d8,'com.android.tools.r8.D8','--release','--min-api','26','--lib',$android,'--output',$dex,$jars)
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::Open($raw, [IO.Compression.ZipArchiveMode]::Update)
try {
    $dexFiles = @(Get-ChildItem -LiteralPath $dex -Filter 'classes*.dex' -File)
    if (!$dexFiles.Count) { throw 'D8 generated no dex files.' }
    foreach ($item in $dexFiles) {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,$item.FullName,$item.Name,[IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
    foreach ($abi in @('arm64-v8a','armeabi-v7a','x86','x86_64')) {
        $library = Join-Path $PSScriptRoot "vendor\webrtc-vad\$abi\libvad_jni.so"
        if (!(Test-Path -LiteralPath $library -PathType Leaf)) { throw "Missing VAD library for $abi" }
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,$library,"lib/$abi/libvad_jni.so",[IO.Compression.CompressionLevel]::Optimal) | Out-Null
    }
} finally { $archive.Dispose() }
Invoke-BuildTool $zipalign @('-f','4',$raw,$aligned)
$keyDir = Open-SigningDirectory $project
$store = Join-Path $keyDir 'family-test.p12'
$passfile = Join-Path $keyDir 'local.pass'
foreach ($path in @($passfile,$store)) {
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Signing files must not be links.'
    }
}
if ((Test-Path -LiteralPath $store) -xor (Test-Path -LiteralPath $passfile)) {
    throw 'Incomplete signing pair. Restore both signing files from backup before rebuilding.'
}
if (!(Test-Path -LiteralPath $store)) {
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 32
    try {
        $random.GetBytes($bytes)
        $stream = [IO.File]::Open($passfile,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try {
            $encoded = [Text.Encoding]::ASCII.GetBytes([Convert]::ToBase64String($bytes))
            $stream.Write($encoded,0,$encoded.Length)
        } finally {
            $stream.Dispose()
            if ($encoded) { [Array]::Clear($encoded,0,$encoded.Length) }
        }
    } finally { $random.Dispose(); [Array]::Clear($bytes,0,$bytes.Length) }
    Invoke-BuildTool $keytool @('-genkeypair','-keystore',$store,'-storetype','PKCS12','-alias','family-test',
        '-storepass:file',$passfile,'-keypass:file',$passfile,'-keyalg','RSA','-keysize','3072','-sigalg','SHA256withRSA',
        '-validity','10000','-dname','CN=Family Voice Diary Test','-noprompt')
}
Invoke-BuildTool $java @('-jar',$signer,'sign','--ks',$store,'--ks-key-alias','family-test',
    '--ks-pass',"file:$passfile",'--v4-signing-enabled','false','--out',$signed,$aligned)
Invoke-BuildTool $zipalign @('-c','4',$signed)
Invoke-BuildTool $java @('-jar',$signer,'verify','--verbose','--print-certs',$signed)
Copy-Item -LiteralPath $signed -Destination $apk -Force
Write-Output "APK: $apk"
Write-Output ("SHA-256: " + (Get-FileHash -Algorithm SHA256 -LiteralPath $apk).Hash)
