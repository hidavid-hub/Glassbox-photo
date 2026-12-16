<#
.SYNOPSIS
    One-command verification suite for DupFinder Pro (pytest, bandit, pip-audit, audit_contracts).
    Pass -Fast to run the fast test tier (-m "not slow") and skip pip-audit.
#>
param(
    [switch]$Fast
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
$VenvPython = Join-Path $AppDir ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$FailedSteps = @()

function Invoke-VerifyStep {
    param(
        [string]$Label,
        [scriptblock]$Command
    )
    Write-Host "`n=== $Label ===" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $Label (exit code $LASTEXITCODE)" -ForegroundColor Red
        $script:FailedSteps += $Label
    } else {
        Write-Host "[PASS] $Label" -ForegroundColor Green
    }
}

Push-Location $AppDir
try {
    if ($Fast) {
        Invoke-VerifyStep "1/3 Pytest Suite (Fast)" {
            & $PythonExe -m pytest -m "not slow" -q
        }

        Invoke-VerifyStep "2/3 Bandit Security Scan (Medium/High)" {
            & $PythonExe -m bandit -r config.py main.py main_v7.py build_exe.py backend utils web_api tools -ll -q
        }

        Invoke-VerifyStep "3/3 Frontend/Backend Contract Audit" {
            & $PythonExe (Join-Path $ScriptDir "audit_contracts.py")
        }
    } else {
        Invoke-VerifyStep "1/4 Pytest Suite" {
            & $PythonExe -m pytest tests
        }

        Invoke-VerifyStep "2/4 Bandit Security Scan (Medium/High)" {
            & $PythonExe -m bandit -r config.py main.py main_v7.py build_exe.py backend utils web_api tools -ll -q
        }

        Invoke-VerifyStep "3/4 pip-audit Dependency Check" {
            & $PythonExe -m pip_audit
        }

        Invoke-VerifyStep "4/4 Frontend/Backend Contract Audit" {
            & $PythonExe (Join-Path $ScriptDir "audit_contracts.py")
        }
    }
}
finally {
    Pop-Location
}

Write-Host ""
if ($FailedSteps.Count -gt 0) {
    Write-Host "VERIFY FAILED: $($FailedSteps -join ', ')" -ForegroundColor Red
    exit 1
}

Write-Host "ALL VERIFICATION CHECKS PASSED." -ForegroundColor Green
exit 0
