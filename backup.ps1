# Copy the newest backups, and the keys that open them, off this computer.
# .\backup.ps1 -To E:\nasaq -Keys F:\nasaq-keys
param([string]$To, [string]$Keys)

$ErrorActionPreference = "Stop"
$local = Join-Path $PSScriptRoot ".local"
# The sign-in works only with the auth keys. provider_key opens the saved passwords and API keys.
$names = "provider_key", "auth_secret_key", "auth_salt", "auth_client"

function Copy-Checked($files, $folder) {
    New-Item -ItemType Directory -Force $folder | Out-Null
    foreach ($file in $files) {
        $copy = Join-Path $folder $file.Name
        Copy-Item $file.FullName $copy -Force
        if ((Get-FileHash $copy).Hash -ne (Get-FileHash $file.FullName).Hash) { throw "A bad copy: $copy" }
        Write-Host "Copied $copy"
    }
}

function Find-DiskNumber($path) {
    $letter = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($path)).TrimEnd(":\")
    try { (Get-Partition -DriveLetter $letter -ErrorAction Stop).DiskNumber } catch { "other $letter" }
}

if (-not $To -and -not $Keys) { throw "Give -To for the backups, -Keys for the keys, or both." }
if ($To -and $Keys -and [IO.Path]::GetFullPath($To).TrimEnd("\") -eq [IO.Path]::GetFullPath($Keys).TrimEnd("\")) {
    throw "Keep the keys apart from the backups. Whoever has both can read everything."
}
foreach ($place in @($To, $Keys) | Where-Object { $_ }) {
    if ((Find-DiskNumber $place) -eq (Find-DiskNumber $PSScriptRoot)) { Write-Warning "$place is on the same disk as the project, and would be lost with it." }
}
# The keys of another installation may be the only ones that open its backups.
foreach ($name in $names) {
    $there = if ($Keys) { Join-Path $Keys $name }
    if ($there -and (Test-Path $there) -and (Get-FileHash $there).Hash -ne (Get-FileHash (Join-Path $local $name)).Hash) {
        throw "$there is a different key. Nothing was copied. Choose another folder."
    }
}
if ($To) {
    docker compose --project-directory $PSScriptRoot exec -T backup sh /backup.sh now
    if ($LASTEXITCODE -ne 0) { Write-Warning "No new backup was made. Copying the last one." }
    $days = Get-ChildItem (Join-Path $local "backups") -Filter "auto-nasaq-*.dump" | Sort-Object Name -Descending
    $pair = foreach ($app in $days) {
        $auth = Join-Path $app.DirectoryName ($app.Name -replace "nasaq", "auth")
        if (Test-Path $auth) { $app; Get-Item $auth; break }
    }
    if (-not $pair) { throw "There is no backup yet. See: docker compose logs backup" }
    Copy-Checked $pair $To
}
if ($Keys) { Copy-Checked ($names | ForEach-Object { Get-Item (Join-Path $local $_) }) $Keys }
