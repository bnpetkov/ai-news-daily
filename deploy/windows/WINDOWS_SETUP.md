# Windows Setup for Video Sync

This guide sets up automatic syncing of finished videos from the Linux server to your Windows Downloads folder using SSH key authentication and Windows Task Scheduler.

## Prerequisites

- Windows 10/11 with OpenSSH Client installed (built-in since Windows 1809)
- PowerShell 5.1+ (built-in)
- Access to the Linux server via SSH

---

## Step 1: Generate SSH Key on Windows

Open **PowerShell as Administrator** and run:

```powershell
# Generate Ed25519 key (modern, secure)
ssh-keygen -t ed25519 -C "windows-sync@chrono-ia"

# Press Enter for default location (C:\Users\<your-user>\.ssh\id_ed25519)
# Optional: add a passphrase for extra security
```

This creates:
- `C:\Users\<you>\.ssh\id_ed25519` (private key — **keep secret!**)
- `C:\Users\<you>\.ssh\id_ed25519.pub` (public key — copy to server)

---

## Step 2: Copy Public Key to Linux Server

```powershell
# Display the public key
cat C:\Users\$env:USERNAME\.ssh\id_ed25519.pub
```

Copy the output (starts with `ssh-ed25519 ...`), then on the **Linux server**:

```bash
# On Linux server
mkdir -p ~/.ssh
chmod 700 ~/.ssh
echo "ssh-ed25519 AAAA... windows-sync@chrono-ia" >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

Test the connection:
```powershell
ssh bozhidar@<server-ip> "echo 'SSH works!'"
```
Should connect **without password prompt**.

---

## Step 3: Create SSH Config Alias (Optional but Recommended)

On **Windows**, create/edit `C:\Users\<you>\.ssh\config`:

```powershell
notepad C:\Users\$env:USERNAME\.ssh\config
```

Add:
```ssh
Host linux-server
    HostName <server-ip-or-hostname>
    User bozhidar
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
```

Now you can use `ssh linux-server` instead of `ssh bozhidar@<ip>`.

---

## Step 4: Test the Sync Script

Download the sync script to a permanent location on Windows:

```powershell
# Example: save to Documents\Scripts
mkdir C:\Users\$env:USERNAME\Documents\Scripts -Force
# Copy sync_windows_downloads.ps1 there (from the repo)
```

Test manually:
```powershell
cd C:\Users\$env:USERNAME\Documents\Scripts
.\sync_windows_downloads.ps1 -ServerAlias "linux-server" -LocalDir "~\Downloads\chrono-ia"
```

Should download new `.mp4` and `.json` files from `/srv/videos/ia-en-1-minute/` to `~/Downloads/chrono-ia/`.

---

## Step 5: Create Scheduled Task (Automatic Sync)

### Option A: Via Task Scheduler GUI

1. Open **Task Scheduler** (`taskschd.msc`)
2. **Create Task** (right side)
3. **General** tab:
   - Name: `Chrono-IA Video Sync`
   - Run whether user is logged on or not ✓
   - Run with highest privileges ✓
4. **Triggers** tab → New:
   - Begin the task: On a schedule
   - Daily, every 1 hour (or your preference)
   - Enabled ✓
5. **Actions** tab → New:
   - Action: Start a program
   - Program: `powershell.exe`
   - Arguments: `-ExecutionPolicy Bypass -File "C:\Users\<you>\Documents\Scripts\sync_windows_downloads.ps1" -ServerAlias "linux-server" -LocalDir "~\Downloads\chrono-ia"`
6. **Conditions** tab: Uncheck "Start only if network available" (optional)
7. **Settings** tab: Allow task to be run on demand ✓, Stop if runs longer than 1 hour ✓
8. OK → enter your Windows password when prompted

### Option B: Via PowerShell (Run as Administrator)

```powershell
$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument '-ExecutionPolicy Bypass -File "C:\Users\$env:USERNAME\Documents\Scripts\sync_windows_downloads.ps1" -ServerAlias "linux-server" -LocalDir "~\Downloads\chrono-ia"'

$trigger = New-ScheduledTaskTrigger -Daily -At 07:00 -RandomDelay 00:30:00

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERNAME" -LogonType Password -RunLevel Highest

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask `
    -TaskName "Chrono-IA Video Sync" `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $settings `
    -Description "Syncs Chrono-IA videos from Linux server to Windows Downloads"
```

---

## Step 6: Verify It Works

1. Run the task manually in Task Scheduler → check History tab
2. Check `~/Downloads/chrono-ia/` for new videos
3. Logs: Event Viewer → Applications and Services Logs → Microsoft → Windows → TaskScheduler

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Permission denied (publickey)" | Check `~/.ssh/authorized_keys` on Linux has the exact public key; check `chmod 600` |
| "Host key verification failed" | Run `ssh linux-server` once manually to accept host key |
| Script runs but no files downloaded | Check `/srv/videos/ia-en-1-minute/` has `.mp4` files; check theme name matches |
| "scp not found" | Install OpenSSH Client: Settings → Apps → Optional Features → Add "OpenSSH Client" |

---

## For the Santé Theme

Add a second task (or modify the script) with:
- `-RemoteTheme "sante-en-1-minute"` (after you add this theme to `publier.py` on the server)
- Different local folder: `~/Downloads/chrono-ia/sante`

---

## Security Notes

- The SSH private key (`id_ed25519`) gives access to your Linux server — protect it like a password
- Consider using a passphrase on the key + `ssh-agent` for auto-unlock
- The scheduled task runs with your user credentials — ensure your Windows account is secure