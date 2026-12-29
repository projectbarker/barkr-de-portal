"""Windows launcher must protect active/unrelated processes and release build files."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[3]
POWERSHELL = shutil.which('powershell.exe')
pytestmark = pytest.mark.skipif(os.name != 'nt' or not POWERSHELL, reason='Windows-only launcher requires Windows PowerShell')


def run_launcher_functions(tmp_path, body):
    environment = os.environ.copy()
    environment['TEST_LAUNCHER'] = str(ROOT / 'Start-Portal.ps1')
    environment['TEST_LAUNCH_ROOT'] = str(tmp_path / 'workspace with spaces')
    script = r'''
$ErrorActionPreference = 'Stop'
$parseErrors = $null; $tokens = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($env:TEST_LAUNCHER, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw 'Launcher has PowerShell syntax errors.' }
foreach ($name in @('Assert-PortalRestart', 'New-PortalRuntimeJar')) {
    $function = $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name }, $true) | Select-Object -First 1
    if (-not $function) { throw ('Missing function ' + $name) }
    . ([scriptblock]::Create($function.Extent.Text))
}
$root = $env:TEST_LAUNCH_ROOT
$expected = Join-Path $root 'backend\target\qa-portal.jar'
$copies = Join-Path $root '.cache\portal-launch'
''' + body
    result = subprocess.run([POWERSHELL, '-NoProfile', '-NonInteractive', '-Command', script],
                            env=environment, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('kind', ['active', 'unrelated', 'not_java', 'no_health'])
def test_restart_refuses_active_or_unverified_processes(tmp_path, kind):
    bodies = {
        'active': "$health = [pscustomobject]@{runActive=$true}",
        'unrelated': "$candidate.CommandLine = 'java -jar C:\\another-workspace\\portal.jar'",
        'not_java': "$candidate.Name = 'other.exe'",
        'no_health': "$health = $null",
    }
    run_launcher_functions(tmp_path, r'''
$candidate = [pscustomobject]@{Name='java.exe'; CommandLine=('java -jar "' + $expected + '"')}
$health = [pscustomobject]@{runActive=$false}
''' + bodies[kind] + r'''
$refused = $false
try { Assert-PortalRestart $candidate $health $expected $copies }
catch { $refused = $true }
if (-not $refused) { throw 'Unsafe restart was accepted.' }
''')


def test_runtime_copy_can_stay_locked_while_maven_output_is_rebuilt(tmp_path):
    run_launcher_functions(tmp_path, r'''
New-Item -ItemType Directory -Path (Split-Path $expected) -Force | Out-Null
[IO.File]::WriteAllText($expected, 'first build')
$copy = New-PortalRuntimeJar $expected $copies
$locked = [IO.File]::Open($copy, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
try { [IO.File]::WriteAllText($expected, 'second build') }
finally { $locked.Dispose() }
if ([IO.File]::ReadAllText($copy) -ne 'first build') { throw 'Runtime copy changed during rebuild.' }
if ([IO.File]::ReadAllText($expected) -ne 'second build') { throw 'Build output could not be replaced.' }
$candidate = [pscustomobject]@{Name='java.exe'; CommandLine=('java -jar "' + $copy + '"')}
Assert-PortalRestart $candidate ([pscustomobject]@{runActive=$false}) $expected $copies
''')
