# PlumbCode installer for Windows (PowerShell 5.1+ / 7+).
#   irm https://raw.githubusercontent.com/plumbnote/plumbcode/main/install.ps1 | iex
#
# Env overrides:
#   PLUMBCODE_REF     git ref to install (default: the v1.2.0 release tag; "main" for unreleased code)
#   PLUMBCODE_SOURCE  pip-installable source (default: the GitHub repo at PLUMBCODE_REF)
#   PLUMBCODE_HOME    venv location when neither pipx nor uv is available (default: %LOCALAPPDATA%\plumbcode)

# Script block so `irm | iex` never leaks variables or calls `exit` in the user's shell.
& {
    $ErrorActionPreference = 'Stop'

    $ref = if ($env:PLUMBCODE_REF) { $env:PLUMBCODE_REF } else { 'v1.2.0' }
    if ($ref -eq 'main') { Write-Host 'plumbcode-install: note: installing the unreleased main branch (beta); unset PLUMBCODE_REF to install the latest release' }
    $src = if ($env:PLUMBCODE_SOURCE) { $env:PLUMBCODE_SOURCE } else { "git+https://github.com/plumbnote/plumbcode.git@$ref" }

    function Write-Step($msg) { Write-Host "plumbcode-install: $msg" }

    function Test-Cmd($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }

    # Native-command failures don't throw in Windows PowerShell 5.1, so check exit codes explicitly.
    function Invoke-Checked {
        & $args[0] @($args | Select-Object -Skip 1)
        if ($LASTEXITCODE -ne 0) { throw "command failed ($LASTEXITCODE): $($args -join ' ')" }
    }

    # Find Python 3.11+; skip the Microsoft Store "python" stub, which fails the version check.
    $py = $null
    foreach ($cand in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Test-Cmd $cand[0])) { continue }
        $extra = @($cand | Select-Object -Skip 1)
        try {
            & $cand[0] @extra -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { $py = $cand; break }
        } catch { }
    }
    if (-not $py) { throw 'Python 3.11+ is required: https://www.python.org/downloads/ (or: winget install Python.Python.3.12)' }
    $pyExe = (& $py[0] @(@($py | Select-Object -Skip 1)) -c 'import sys; print(sys.executable)').Trim()

    if ($src -like 'git+*' -and -not (Test-Cmd 'git')) {
        throw 'git is required: https://git-scm.com/downloads (or: winget install Git.Git)'
    }

    if (Test-Cmd 'pipx') {
        Write-Step "installing with pipx from $src"
        Invoke-Checked pipx install --force --python $pyExe $src
    } elseif (Test-Cmd 'uv') {
        Write-Step "installing with uv from $src"
        Invoke-Checked uv tool install --force --python $pyExe $src
    } else {
        $root = if ($env:PLUMBCODE_HOME) { $env:PLUMBCODE_HOME } else { Join-Path $env:LOCALAPPDATA 'plumbcode' }
        $venv = Join-Path $root 'venv'
        Write-Step "installing into $venv from $src"
        Invoke-Checked $pyExe -m venv $venv
        $vpy = Join-Path $venv 'Scripts\python.exe'
        Invoke-Checked $vpy -m pip install --quiet --upgrade pip
        Invoke-Checked $vpy -m pip install --quiet --upgrade $src

        $scripts = Join-Path $venv 'Scripts'
        $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (-not (($userPath -split ';') -contains $scripts)) {
            [Environment]::SetEnvironmentVariable('Path', (@($userPath, $scripts) | Where-Object { $_ }) -join ';', 'User')
            Write-Step "added $scripts to your user PATH"
        }
        if (-not (($env:Path -split ';') -contains $scripts)) { $env:Path = "$env:Path;$scripts" }
    }

    if (Test-Cmd 'plumbcode') {
        Write-Step "installed: $(plumbcode --version)"
    } else {
        Write-Step "installed, but 'plumbcode' is not on PATH yet. Run 'pipx ensurepath' or 'uv tool update-shell', then open a new terminal."
    }
    Write-Step "next: run 'plumbcode demo' to see a handover (no setup needed), then 'plumbcode doctor' inside your git repo."
}
