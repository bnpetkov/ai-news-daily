<#
.SYNOPSIS
    Syncs finished videos from the Linux server to Windows Downloads via SCP.

.DESCRIPTION
    This script runs as a Windows Scheduled Task to pull new videos from the Linux server.
    It uses SSH key authentication (no password prompt).

.PREREQUISITES
    1. SSH key generated on Windows: ssh-keygen -t ed25519
    2. Public key added to ~/.ssh/authorized_keys on the Linux server
    3. SSH config entry in C:\Users\<user>\.ssh\config for the Linux server

.EXAMPLE
    .\sync_windows_downloads.ps1 -ServerAlias "linux-server" -LocalDir "~\Downloads\chrono-ia"
#>

param(
    [Parameter(Mandatory=$true)]
    [string]$ServerAlias,

    [Parameter(Mandatory=$true)]
    [string]$LocalDir,

    [string]$RemoteTheme = "ia-en-1-minute"
)

# Expand ~ to user profile
$LocalDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($LocalDir)

# Ensure local directory exists
if (-not (Test-Path $LocalDir)) {
    New-Item -ItemType Directory -Path $LocalDir -Force | Out-Null
    Write-Host "Created local directory: $LocalDir"
}

# Get list of remote files
Write-Host "Fetching file list from $ServerAlias..."
$remoteFiles = ssh $ServerAlias "ls -1 /srv/videos/$RemoteTheme/*.mp4 2>/dev/null"

if (-not $remoteFiles) {
    Write-Host "No remote videos found or SSH failed."
    exit 0
}

$remoteFiles = $remoteFiles -split "`n" | Where-Object { $_ -match '\.mp4$' }

foreach ($remoteFile in $remoteFiles) {
    $fileName = Split-Path $remoteFile -Leaf
    $localFile = Join-Path $LocalDir $fileName

    if (Test-Path $localFile) {
        Write-Host "Already exists: $fileName"
        continue
    }

    Write-Host "Downloading: $fileName ..."
    try {
        scp "$ServerAlias:$remoteFile" "$localFile"
        if ($LASTEXITCODE -eq 0) {
            Write-Host "✔ Downloaded: $fileName"

            # Also copy the .json metadata if it exists
            $remoteJson = $remoteFile -replace '\.mp4$', '.json'
            $localJson = $localFile -replace '\.mp4$', '.json'
            if (ssh $ServerAlias "test -f $remoteJson") {
                scp "$ServerAlias:$remoteJson" "$localJson"
                Write-Host "✔ Downloaded metadata: $(Split-Path $remoteJson -Leaf)"
            }
        } else {
            Write-Error "Failed to download: $fileName"
        }
    } catch {
        Write-Error "Exception downloading $fileName: $_"
    }
}

Write-Host "Sync complete."