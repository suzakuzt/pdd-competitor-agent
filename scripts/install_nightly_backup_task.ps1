<#
Install the current user's ordinary hidden backup task once daily at 23:00.
StartWhenAvailable covers a missed scheduled run; there is no repetition or
logon trigger. The fixed program enforces verified business-date dedup.
RunBackup is the fixed hidden-launch fallback when pythonw.exe is unavailable.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param([string]$Project = 'F:\LinXiaoRun\PDDCompetitorAgent', [switch]$RunBackup)

$ErrorActionPreference = 'Stop'
$projectPath = [System.IO.Path]::GetFullPath($Project)
if ($projectPath.Contains('"') -or $projectPath.Contains("`r") -or $projectPath.Contains("`n")) {
    throw 'Invalid project path.'
}
$projectItem = Get-Item -LiteralPath $projectPath
if (-not $projectItem.PSIsContainer -or ($projectItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw 'Project must be an ordinary local directory.'
}
$pythonPath = Join-Path $projectPath 'runtime\python\python.exe'
$scriptPath = Join-Path $projectPath 'scripts\nightly_backup.py'
foreach ($fixedPath in @($pythonPath, $scriptPath)) {
    $fixedItem = Get-Item -LiteralPath $fixedPath
    if ($fixedItem.PSIsContainer -or ($fixedItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw 'Backup runtime and script must be ordinary files.'
    }
}
$pythonArguments = '-I "{0}" run-due --project "{1}"' -f $scriptPath, $projectPath
if ($RunBackup) {
    # Keep the scheduled action alive until its fixed child exits. No shell text,
    # elevated token, execution-policy override, or browser is passed to Python.
    $process = Start-Process -FilePath $pythonPath -ArgumentList $pythonArguments -WorkingDirectory $projectPath -WindowStyle Hidden -Wait -PassThru
    exit $process.ExitCode
}
if ((Get-TimeZone).Id -ne 'China Standard Time') {
    throw 'This 23:00 Asia/Shanghai task requires the Windows China Standard Time setting; no task was installed.'
}
$pythonwPath = Join-Path $projectPath 'runtime\python\pythonw.exe'
$wrapperPath = Join-Path $projectPath 'scripts\install_nightly_backup_task.ps1'
$powershellPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$wrapperArguments = '-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}" -Project "{1}" -RunBackup' -f $wrapperPath, $projectPath
$executePath = $pythonwPath
$arguments = $pythonArguments
$launcher = 'pythonw'
if (Test-Path -LiteralPath $pythonwPath) {
    $pythonwItem = Get-Item -LiteralPath $pythonwPath
    if ($pythonwItem.PSIsContainer -or ($pythonwItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        throw 'pythonw.exe must be an ordinary file.'
    }
} else {
    foreach ($fixedPath in @($wrapperPath, $powershellPath)) {
        $fixedItem = Get-Item -LiteralPath $fixedPath
        if ($fixedItem.PSIsContainer -or ($fixedItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw 'Hidden launcher paths must be ordinary files.'
        }
    }
    # A new task does not inherit an installer's process-only policy override.
    # Reject a blocked unsigned fallback instead of bypassing machine/user policy.
    $taskExecutionPolicy = 'Restricted'
    foreach ($scope in @('MachinePolicy', 'UserPolicy', 'CurrentUser', 'LocalMachine')) {
        $scopePolicy = Get-ExecutionPolicy -Scope $scope
        if ($scopePolicy -ne 'Undefined') {
            $taskExecutionPolicy = [string]$scopePolicy
            break
        }
    }
    if ($taskExecutionPolicy -eq 'Restricted' -or ($taskExecutionPolicy -eq 'AllSigned' -and (Get-AuthenticodeSignature -LiteralPath $wrapperPath).Status -ne 'Valid')) {
        throw 'Effective task execution policy blocks the fallback launcher; no task was installed. Use pythonw.exe or an approved signed wrapper.'
    }
    $executePath = $powershellPath
    $arguments = $wrapperArguments
    $launcher = 'powershell-hidden'
}
$hashAlgorithm = [System.Security.Cryptography.SHA256]::Create()
try {
    $projectHash = [BitConverter]::ToString($hashAlgorithm.ComputeHash([Text.Encoding]::UTF8.GetBytes($projectPath.ToLowerInvariant()))).Replace('-', '').Substring(0, 12)
} finally {
    $hashAlgorithm.Dispose()
}
$taskName = "PDDCompetitorAgent-NightlyBackup-$projectHash"
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    $knownAction = $existing.Actions.Count -eq 1 -and (
        (($existing.Actions[0].Execute -eq $pythonPath -or $existing.Actions[0].Execute -eq $pythonwPath) -and $existing.Actions[0].Arguments -eq $pythonArguments) -or
        ($existing.Actions[0].Execute -eq $powershellPath -and $existing.Actions[0].Arguments -eq $wrapperArguments))
    if (-not $knownAction) {
        throw 'A different existing task owns this name; it has not been replaced.'
    }
}
$action = New-ScheduledTaskAction -Execute $executePath -Argument $arguments -WorkingDirectory $projectPath
$trigger = New-ScheduledTaskTrigger -Daily -At '23:00'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
if ($PSCmdlet.ShouldProcess($taskName, 'Install ordinary current-user 23:00 backup task')) {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Verified PDD project backup once daily at 23:00; missed scheduled runs use StartWhenAvailable and verified business-date dedup.' -Force | Out-Null
    [pscustomobject]@{ status = 'installed'; task_name = $taskName; time = '23:00'; run_level = 'Limited'; start_when_available = $true; logon_catch_up = $false; retry_interval_minutes = $null; retry_duration_hours = $null; hidden_launcher = $launcher } | ConvertTo-Json -Compress
}
