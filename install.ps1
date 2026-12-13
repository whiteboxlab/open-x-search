#Requires -Version 5.1
$ErrorActionPreference = 'Stop'

$SkillName = 'open-x-search'
$RepoUrl = 'https://github.com/whiteboxlab/open-x-search.git'

function Find-Python310 {
    foreach ($cmd in @('python', 'python3', 'py')) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if (-not $found) { continue }
        $argsList = if ($cmd -eq 'py') { @('-3', '-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)') } else { @('-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)') }
        try {
            & $cmd @argsList 2>$null
            if ($LASTEXITCODE -eq 0) {
                return $cmd
            }
        } catch {}
    }
    return $null
}

$PyCmd = Find-Python310
if (-not $PyCmd) {
    Write-Error 'Python 3.10+ is required. Please install Python 3.10 or newer first.'
    exit 1
}

$ScriptRoot = if ($PSScriptRoot) { $PSScriptRoot } else { '' }
$TmpClone = $null

try {
    if ($ScriptRoot -and (Test-Path (Join-Path $ScriptRoot 'SKILL.md')) -and (Test-Path (Join-Path $ScriptRoot 'scripts\xsearch.py'))) {
        $SrcDir = $ScriptRoot
    } else {
        $TmpClone = Join-Path ([IO.Path]::GetTempPath()) ("open-x-search-install-" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
        Write-Host "Cloning $RepoUrl ..."
        git clone --depth 1 $RepoUrl $TmpClone | Out-Null
        $SrcDir = $TmpClone
    }

    $Targets = @()
    if ($env:OPEN_X_SEARCH_SKILL_DIR) {
        $Targets += $env:OPEN_X_SEARCH_SKILL_DIR
    } else {
        foreach ($root in @(
            (Join-Path $env:USERPROFILE '.agents\skills'),
            (Join-Path $env:USERPROFILE '.claude\skills'),
            (Join-Path $env:USERPROFILE '.cursor\skills')
        )) {
            if (Test-Path $root) {
                $Targets += (Join-Path $root $SkillName)
            }
        }
        if ($Targets.Count -eq 0) {
            $Targets += (Join-Path $env:USERPROFILE ".agents\skills\$SkillName")
        }
    }

    foreach ($dst in $Targets) {
        if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
        New-Item -ItemType Directory -Force -Path (Join-Path $dst 'references'), (Join-Path $dst 'scripts') | Out-Null
        Copy-Item (Join-Path $SrcDir 'SKILL.md') (Join-Path $dst 'SKILL.md') -Force
        Copy-Item (Join-Path $SrcDir 'references\*') (Join-Path $dst 'references') -Recurse -Force
        Copy-Item (Join-Path $SrcDir 'scripts\*') (Join-Path $dst 'scripts') -Recurse -Force
        Get-ChildItem $dst -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
        Write-Host "Installed skill to: $dst"
    }

    $env:PYTHONUTF8 = '1'
    $FirstEntry = Join-Path $Targets[0] 'scripts\xsearch.py'
    Write-Host ''
    Write-Host 'Running doctor check...'
    if ($PyCmd -eq 'py') {
        & py -3 $FirstEntry doctor
    } else {
        & $PyCmd $FirstEntry doctor
    }
} finally {
    if ($TmpClone -and (Test-Path $TmpClone)) {
        Remove-Item $TmpClone -Recurse -Force -ErrorAction SilentlyContinue
    }
}