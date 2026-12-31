# Optional private relay. No credentials are passed on the command line.
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$dir=Join-Path $root 'private\qwen-relay'
function Get-DiaryProtectedValue([string]$Name) {
    $item=Get-Content -Raw -LiteralPath (Join-Path $dir "$Name.dpapi") | ConvertTo-SecureString
    return [System.Net.NetworkCredential]::new('', $item).Password
}
try {
    $env:DIARY_RELAY_CONFIG=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $dir 'settings.json')
    $env:DIARY_UPSTREAM=Get-DiaryProtectedValue 'upstream'
    $env:DIARY_RELAY_TOKEN=Get-DiaryProtectedValue 'relay'
    if (($env:DIARY_RELAY_CONFIG | ConvertFrom-Json).asr_origin) {
        $env:DIARY_ASR_UPSTREAM=Get-DiaryProtectedValue 'asr-upstream'
        $env:DIARY_ASR_ACCESS=Get-DiaryProtectedValue 'asr-access'
        $env:DIARY_ASR_CA_FILE=Join-Path $dir 'asr-ca.pem'
    }
    & (Join-Path $root '.venv\Scripts\python.exe') -X utf8 -u (Join-Path $PSScriptRoot 'qwen_relay.py')
    if ($LASTEXITCODE -ne 0) { throw "Relay exited with status $LASTEXITCODE." }
} finally {
    Remove-Item Env:\DIARY_RELAY_CONFIG,Env:\DIARY_UPSTREAM,Env:\DIARY_RELAY_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:\DIARY_ASR_UPSTREAM,Env:\DIARY_ASR_ACCESS,Env:\DIARY_ASR_CA_FILE -ErrorAction SilentlyContinue
}
