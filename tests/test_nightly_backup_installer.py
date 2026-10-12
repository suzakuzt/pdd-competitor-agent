"""Exercise the installer with every scheduling/process mutation mocked out."""
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / 'scripts/install_nightly_backup_task.ps1'
POWERSHELL = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'


def _quoted(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(os.name == 'nt' and POWERSHELL.is_file(), 'Windows PowerShell required')
class NightlyBackupInstallerTests(unittest.TestCase):
    def invoke(self, *, pythonw=True, existing='none', execution_policy='RemoteSigned', launch=False):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "fixture project 'quoted'"
            for relative in ('runtime/python/python.exe', 'scripts/nightly_backup.py'):
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'not executable; all launch operations are mocked')
            if pythonw:
                (project / 'runtime/python/pythonw.exe').write_bytes(b'fixture')
            (project / 'scripts/install_nightly_backup_task.ps1').write_bytes(INSTALLER.read_bytes())
            script = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$script:registration = $null
$script:triggers = @()
function Get-TimeZone { [pscustomobject]@{Id='China Standard Time'} }
function Get-ExecutionPolicy { param($Scope); if ($Scope -eq 'Process') { throw 'A process policy override must not be inherited' }; '__POLICY__' }
function Get-ScheduledTask {
    param($TaskName, $ErrorAction)
    if ('__EXISTING__' -eq 'legacy') {
        [pscustomobject]@{Actions=@([pscustomobject]@{Execute=(Join-Path $fixture 'runtime\python\python.exe'); Arguments=('-I "{0}" run-due --project "{1}"' -f (Join-Path $fixture 'scripts\nightly_backup.py'), $fixture)})}
    } elseif ('__EXISTING__' -eq 'foreign') {
        [pscustomobject]@{Actions=@([pscustomobject]@{Execute='C:\Other\unrelated.exe'; Arguments='unrelated task'})}
    }
}
function New-ScheduledTaskAction {
    param($Execute,$Argument,$WorkingDirectory)
    [pscustomobject]@{Execute=$Execute; Arguments=$Argument; WorkingDirectory=$WorkingDirectory}
}
function New-ScheduledTaskTrigger {
    param([switch]$Daily,[switch]$Once,[switch]$AtLogOn,$At,$User,$RepetitionInterval,$RepetitionDuration)
    if ($Once -or $AtLogOn -or $RepetitionInterval -or $RepetitionDuration) { throw 'Only one daily trigger is allowed; no repeat or logon trigger' }
    $value=[pscustomobject]@{Daily=[bool]$Daily; Logon=[bool]$AtLogOn; At=$At; UserBound=[bool]$User; Repetition=$null}
    if ($Once) { $value.Repetition=[pscustomobject]@{Minutes=$RepetitionInterval.TotalMinutes; Hours=$RepetitionDuration.TotalHours} }
    return $value
}
function New-ScheduledTaskSettingsSet {
    param([switch]$StartWhenAvailable,$MultipleInstances,$ExecutionTimeLimit,[switch]$AllowStartIfOnBatteries,[switch]$DontStopIfGoingOnBatteries)
    [pscustomobject]@{StartWhenAvailable=[bool]$StartWhenAvailable; MultipleInstances=$MultipleInstances}
}
function New-ScheduledTaskPrincipal { param($UserId,$LogonType,$RunLevel); [pscustomobject]@{LogonType=$LogonType; RunLevel=$RunLevel} }
function Register-ScheduledTask {
    param($TaskName,$Action,$Trigger,$Settings,$Principal,$Description,[switch]$Force)
    # This function never delegates to the Windows scheduling API.
    $script:registration=[pscustomobject]@{Action=$Action; Triggers=@($Trigger); Settings=$Settings; Principal=$Principal}
}
function Start-Process {
    param($FilePath,[string[]]$ArgumentList,$WorkingDirectory,$WindowStyle,[switch]$Wait,[switch]$PassThru)
    [Console]::WriteLine('__LAUNCH__'+([pscustomobject]@{FilePath=$FilePath; Arguments=$ArgumentList; WorkingDirectory=$WorkingDirectory; WindowStyle=$WindowStyle; Wait=[bool]$Wait; PassThru=[bool]$PassThru}|ConvertTo-Json -Compress))
    # Never launch a subprocess. Verify the wrapper forwards its exit status.
    [pscustomobject]@{ExitCode=37}
}
$fixture=__FIXTURE__
$source=Get-Content -LiteralPath __INSTALLER__ -Raw
$errorText=$null
try {
    if (__LAUNCH_MODE__) { & ([scriptblock]::Create($source)) -Project $fixture -RunBackup }
    else { & ([scriptblock]::Create($source)) -Project $fixture -Confirm:$false }
} catch { $errorText=$_.Exception.Message }
[Console]::WriteLine('__RESULT__'+([pscustomobject]@{MockRegistration=$script:registration; Error=$errorText}|ConvertTo-Json -Depth 10 -Compress))
'''
            script = (script.replace('__POLICY__', execution_policy).replace('__EXISTING__', existing)
                      .replace('__FIXTURE__', _quoted(project)).replace('__INSTALLER__', _quoted(INSTALLER))
                      .replace('__LAUNCH_MODE__', '$true' if launch else '$false'))
            encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
            result = subprocess.run([str(POWERSHELL), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            prefix = '__LAUNCH__' if launch else '__RESULT__'
            values = [line[len(prefix):] for line in result.stdout.splitlines() if line.startswith(prefix)]
            self.assertEqual(len(values), 1, result.stderr)
            value = json.loads(values[0])
            value['_exit_code'] = result.returncode
            value['_fixture'] = str(project)
            return value

    def test_pythonw_hidden_action_uses_one_daily_23_trigger_without_repetition_or_logon(self):
        result = self.invoke()
        self.assertIsNone(result['Error'])
        task = result['MockRegistration']
        self.assertTrue(task['Action']['Execute'].endswith('pythonw.exe'))
        self.assertIn('run-due --project', task['Action']['Arguments'])
        self.assertEqual(len(task['Triggers']), 1)
        daily = task['Triggers'][0]
        self.assertTrue(daily['Daily'])
        self.assertEqual(daily['At'], '23:00')
        self.assertIsNone(daily['Repetition'])
        self.assertFalse(daily['Logon'])
        self.assertEqual(task['Settings'], {'StartWhenAvailable': True, 'MultipleInstances': 'IgnoreNew'})
        self.assertEqual(task['Principal'], {'LogonType': 'Interactive', 'RunLevel': 'Limited'})

    def test_missing_pythonw_uses_fixed_hidden_wrapper_without_policy_override(self):
        result = self.invoke(pythonw=False)
        self.assertIsNone(result['Error'])
        action = result['MockRegistration']['Action']
        self.assertTrue(action['Execute'].endswith('powershell.exe'))
        self.assertIn('-WindowStyle Hidden', action['Arguments'])
        self.assertIn('-RunBackup', action['Arguments'])
        self.assertIn('scripts\\install_nightly_backup_task.ps1', action['Arguments'])
        self.assertNotIn('-ExecutionPolicy', action['Arguments'])
        self.assertNotIn('EncodedCommand', action['Arguments'])

    def test_restricted_fallback_does_not_install_or_change_policy(self):
        result = self.invoke(pythonw=False, execution_policy='Restricted')
        self.assertIsNone(result['MockRegistration'])
        self.assertIn('execution policy blocks', result['Error'])

    def test_known_legacy_action_can_upgrade_and_foreign_task_is_preserved(self):
        result = self.invoke(existing='legacy')
        self.assertIsNone(result['Error'])
        self.assertTrue(result['MockRegistration']['Action']['Execute'].endswith('pythonw.exe'))
        self.assertEqual(len(result['MockRegistration']['Triggers']), 1)
        self.assertTrue(result['MockRegistration']['Triggers'][0]['Daily'])
        self.assertIsNone(result['MockRegistration']['Triggers'][0]['Repetition'])
        foreign = self.invoke(existing='foreign')
        self.assertIsNone(foreign['MockRegistration'])
        self.assertIn('different existing task', foreign['Error'])

    def test_fallback_waits_hidden_and_propagates_child_exit_without_installing(self):
        result = self.invoke(pythonw=False, launch=True)
        self.assertEqual(result['_exit_code'], 37)
        self.assertTrue(result['FilePath'].endswith('python.exe'))
        self.assertEqual(result['WindowStyle'], 'Hidden')
        self.assertTrue(result['Wait'])
        self.assertTrue(result['PassThru'])
        self.assertEqual(len(result['Arguments']), 1)
        self.assertIn('run-due --project', result['Arguments'][0])

    def test_real_unregistered_daily_trigger_has_no_repetition(self):
        # Only temporary CIM objects are constructed; no task is registered.
        script = "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); $OutputEncoding=[Console]::OutputEncoding; $daily=New-ScheduledTaskTrigger -Daily -At '23:00'; [pscustomobject]@{Class=$daily.CimClass.CimClassName;Days=$daily.DaysInterval;Interval=$daily.Repetition.Interval;Duration=$daily.Repetition.Duration}|ConvertTo-Json -Compress"
        encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
        result = subprocess.run([str(POWERSHELL), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'Class': 'MSFT_TaskDailyTrigger', 'Days': 1, 'Interval': None, 'Duration': None})
