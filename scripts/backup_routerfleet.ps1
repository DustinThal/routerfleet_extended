param(
    [string]$ComposeFile = "docker-compose-dev.yml",
    [string]$BackupDir = "",
    [int]$KeepDays = 30
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $BackupDir) {
    $BackupDir = Join-Path $repoRoot "backups"
}
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$envMap = @{}
Get-Content (Join-Path $repoRoot ".env") | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') {
        $envMap[$matches[1].Trim()] = $matches[2].Trim()
    }
}
$dbUser = $envMap["POSTGRES_USER"]
$dbName = $envMap["POSTGRES_DB"]
if (-not $dbUser -or -not $dbName) {
    throw "POSTGRES_USER/POSTGRES_DB not found in .env"
}

$composePath = if ([System.IO.Path]::IsPathRooted($ComposeFile)) { $ComposeFile } else { Join-Path $repoRoot $ComposeFile }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$dbFile = Join-Path $BackupDir "routerfleet-db-$stamp.sql"
$secretsFile = Join-Path $BackupDir "routerfleet-secrets-$stamp.tar.gz"

Write-Host "Dumping PostgreSQL to $dbFile"
$dbDump = docker compose -f $composePath exec -T routerfleet-postgres pg_dump -U $dbUser -d $dbName
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
[System.IO.File]::WriteAllText(
    $dbFile,
    (($dbDump -join "`n") + "`n"),
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "Archiving /app_secrets to $secretsFile"
# cmd.exe redirection keeps the tar.gz bytes intact; a PowerShell text pipeline
# would decode and corrupt the archive.
cmd /c "docker compose -f `"$composePath`" exec -T routerfleet tar czf - -C /app_secrets . > `"$secretsFile`""
if ($LASTEXITCODE -ne 0) { throw "secret archive failed" }

# The secrets archive contains ENCRYPTION_KEY, the cron secret and the setup
# token. It is as sensitive as the database itself - keep it with the same care.
Get-ChildItem -Path $BackupDir -File |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Force

Write-Host "Backup complete. Keep the .sql and the secrets archive together."
