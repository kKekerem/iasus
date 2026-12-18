[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$taskName = 'ASUS Tahoe Boot Log Archive'
$windows = Get-Partition -DriveLetter ($env:SystemDrive.TrimEnd(':'))
$recovery = Get-Partition -DriveLetter R
$volume = Get-Volume -DriveLetter R
if ((Get-CimInstance Win32_BaseBoard).Product -ne 'X1502ZA' -or
    $volume.FileSystemLabel -ne 'TAHOE-REC' -or $volume.FileSystem -ne 'FAT32' -or
    $recovery.DiskNumber -ne $windows.DiskNumber -or $recovery.Size -ne 20GB) {
    throw 'The expected ASUS Tahoe recovery partition is unavailable.'
}

$archiveCommand = @'
$ErrorActionPreference = 'Stop'
$windowsPartition = Get-Partition -DriveLetter ($env:SystemDrive.TrimEnd(':'))
$recoveryPath = $null
for ($attempt = 0; $attempt -lt 15; $attempt++) {
    $volumes = Get-Volume | Where-Object { $_.FileSystemLabel -eq 'TAHOE-REC' -and $_.FileSystem -eq 'FAT32' -and $_.DriveLetter }
    foreach ($volume in $volumes) {
        $partition = Get-Partition -DriveLetter $volume.DriveLetter
        if ($partition.DiskNumber -eq $windowsPartition.DiskNumber -and $partition.Size -eq 20GB) {
            $recoveryPath = '{0}:\' -f $volume.DriveLetter
        }
    }
    if ($recoveryPath) { break }
    Start-Sleep -Seconds 5
}
if (!$recoveryPath) { throw 'The Tahoe recovery partition did not mount.' }

$destination = Join-Path $env:windir 'Logs\AsusTahoeBoot'
if (!(Test-Path -LiteralPath $destination -PathType Container)) {
    New-Item -Path $destination -ItemType Directory | Out-Null
}
if ((Get-Item -LiteralPath $destination -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The log destination is a reparse point.'
}

Get-ChildItem -LiteralPath $recoveryPath -File | Where-Object {
    $_.Name -match '^(?:opencore|panic)-[0-9][0-9-]{7,24}\.txt$' -and
    !($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
} | ForEach-Object {
    $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $name = '{0}-{1}.txt' -f $_.BaseName, $hash.Substring(0, 12)
    $target = Join-Path $destination $name
    if (!(Test-Path -LiteralPath $target)) {
        Copy-Item -LiteralPath $_.FullName -Destination $target -ErrorAction Stop
    }
}
'@

$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($archiveCommand))
$shell = Join-Path $env:windir 'System32\WindowsPowerShell\v1.0\powershell.exe'
$action = New-ScheduledTaskAction -Execute $shell -Argument "-NoLogo -NoProfile -NonInteractive -EncodedCommand $encoded"
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions.Execute -ne $action.Execute -or $existing.Actions.Arguments -ne $action.Arguments)) {
    throw 'A different task already uses the ASUS boot log archive name.'
}
if (!$existing) {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Archives OpenCore and panic logs from the ASUS Tahoe Recovery volume at Windows startup.' | Out-Null
}
Start-ScheduledTask -TaskName $taskName
