<#
install.ps1 — put the fanout-build skill into a host's skills folder (Windows PowerShell 5.1+
and PowerShell 7+).

    powershell -NoProfile -File tools\install.ps1                    # auto: hosts found here
    powershell -NoProfile -File tools\install.ps1 -Target claude     # one host
    powershell -NoProfile -File tools\install.ps1 -Target all -Dry   # print the plan, write nothing

Same contract as tools/install.sh: copies only SKILL.md, references/ and scripts/; never
plugin/, tools/, a manifest or the repo root (a .claude-plugin inside ~/.qoder/skills/ makes
Qoder register that folder twice under two ids). No admin rights, no network, no package
installs. Host config files are never edited - the scoped permission snippet is printed with
the path it would go at. Idempotent: a re-copy replaces the two directories it owns.
#>
[CmdletBinding()]
param(
    [string] $Target = 'auto',
    [string] $From = '',
    [switch] $Dry
)

$ErrorActionPreference = 'Stop'
$Name = 'fanout-build'
$Sep = [IO.Path]::DirectorySeparatorChar
$Pieces = @('SKILL.md', 'references', 'scripts')
# names that must never end up inside a skills folder
$Junk = @('plugin', 'tools', '.claude-plugin', '.codex-plugin', 'README.md', 'AGENTS.md',
          'LICENSE', '.gitignore', '.github')
$Copied = 0

function Write-Fail([string] $Reason, [string] $Value, [int] $Code) {
    Write-Output ("FAIL reason={0} value={1}" -f $Reason, $Value)
    exit $Code
}

# --- home, resolved per shell -------------------------------------------------------------
$HomeDir = ''
if ($env:USERPROFILE) { $HomeDir = $env:USERPROFILE }
if (-not $HomeDir -and $env:HOME) { $HomeDir = $env:HOME }
if (-not $HomeDir) { $HomeDir = [Environment]::GetFolderPath('UserProfile') }
if (-not $HomeDir) { Write-Fail 'no-home-directory' 'set USERPROFILE or HOME' 2 }

# --- repo root, from the script's own location, so any cwd works --------------------------
$Here = $PSScriptRoot
if (-not $Here) { $Here = Split-Path -Parent $MyInvocation.MyCommand.Path }
if ($From) {
    if (-not (Test-Path -LiteralPath $From)) { Write-Fail 'no-such-dir' "From=$From" 2 }
    $From = (Resolve-Path -LiteralPath $From).Path
} else {
    $From = Split-Path -Parent $Here
}

function Test-HostFolder([string] $Host_) {
    switch ($Host_) {
        'qoder'  { return (Test-Path -LiteralPath (Join-Path $HomeDir '.qoder')) }
        'claude' { return (Test-Path -LiteralPath (Join-Path $HomeDir '.claude')) }
        'cursor' {
            if (Test-Path -LiteralPath (Join-Path $HomeDir '.cursor')) { return $true }
            if (Test-Path -LiteralPath (Join-Path $HomeDir '.agents')) { return $true }
            if (Test-Path -LiteralPath (Join-Path $HomeDir '.grok')) { return $true }
            return $false
        }
    }
    return $false
}

function Get-TargetDir([string] $Host_) {
    # the folders cited in references/host-facts.md
    switch ($Host_) {
        'qoder'  { return (Join-Path (Join-Path (Join-Path $HomeDir '.qoder') 'skills') $Name) }
        'claude' { return (Join-Path (Join-Path (Join-Path $HomeDir '.claude') 'skills') $Name) }
        'cursor' {
            foreach ($root in @('.cursor', '.agents', '.grok')) {
                if (Test-Path -LiteralPath (Join-Path $HomeDir $root)) {
                    return (Join-Path (Join-Path (Join-Path $HomeDir $root) 'skills') $Name)
                }
            }
            return (Join-Path (Join-Path (Join-Path $HomeDir '.cursor') 'skills') $Name)
        }
    }
    return ''
}

function Count-Files([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return 0 }
    if ((Get-Item -LiteralPath $Path).PSIsContainer) {
        return @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force).Count
    }
    return 1
}

# --- what to paste for unattended children, printed and never written ---------------------
function Write-PermissionsNote([string] $Host_) {
    switch ($Host_) {
        'qoder' {
            Write-Output ("PERM host=qoder file={0}" -f (Join-Path (Join-Path $HomeDir '.qoder') 'settings.local.json'))
            Write-Output 'PERM   this installer never writes that file'
            Write-Output 'PERM   Qoder Desktop starts children through the built-in chat tools, which run'
            Write-Output 'PERM   under the session permission mode, so there is nothing to paste. The CLI'
            Write-Output 'PERM   form hosts.py uses is:'
            Write-Output 'PERM   qoder -p --permission-mode accept_edits --allowed-tools Read,Edit,Write,Glob,Grep,Bash'
        }
        'claude' {
            Write-Output ("PERM host=claude file={0}" -f (Join-Path (Join-Path $HomeDir '.claude') 'settings.json'))
            Write-Output 'PERM   this installer never writes that file'
            Write-Output 'PERM   hosts.py passes the scoped form on the child command line:'
            Write-Output 'PERM   claude -p --permission-mode acceptEdits --permission-prompts none \'
            Write-Output 'PERM     --allowedTools Read,Edit,Write,MultiEdit,Glob,Grep,Bash'
            Write-Output 'PERM   Paste into the file only if you launch children by hand; the settings.json'
            Write-Output 'PERM   permissions grammar is not cited in references/host-facts.md - unverified.'
        }
        'cursor' {
            Write-Output ("PERM host=cursor file={0}" -f (Join-Path (Join-Path $HomeDir '.grok') 'config.toml'))
            Write-Output 'PERM   this installer never writes that file'
            Write-Output 'PERM   hosts.py passes the scoped form on the child command line:'
            Write-Output 'PERM   grok -p --always-approve --allow Edit --allow Bash --output-format json'
            Write-Output 'PERM   The vendor-cited config dialect is TOML rules, deny beats allow:'
            Write-Output 'PERM     [ui]'
            Write-Output 'PERM     permission_mode = "approve"'
            Write-Output 'PERM     [permission]'
            Write-Output 'PERM     rules = [{ action = "allow", tool = "edit", pattern = "**" }]'
            Write-Output 'PERM   ~/.cursor/cli-config.json and the Shell(git)/Read(src/**) grammar are third-'
            Write-Output 'PERM   party only in references/host-facts.md - unverified, hosts.py never emits them.'
        }
    }
}

function Install-Host([string] $Host_) {
    $Dest = Get-TargetDir $Host_
    if (-not $Dest) { Write-Fail 'unknown-host' $Host_ 1 }
    if ((Split-Path -Leaf $Dest) -ne $Name) { Write-Fail 'target-not-a-skill-folder' $Dest 1 }
    if ($Dest.StartsWith($From + $Sep, [StringComparison]::OrdinalIgnoreCase) -or $Dest -eq $From) {
        Write-Fail 'target-inside-source-tree' $Dest 1
    }
    foreach ($p in $Pieces) {
        foreach ($j in $Junk) {
            if (Test-Path -LiteralPath (Join-Path (Join-Path $From $p) $j)) {
                Write-Fail "$j-inside-a-copied-piece" (Join-Path (Join-Path $From $p) $j) 1
            }
        }
    }
    # never overwrite a folder we did not install
    if ((Test-Path -LiteralPath $Dest) -and (-not (Test-Path -LiteralPath (Join-Path $Dest 'SKILL.md')))) {
        if (@(Get-ChildItem -LiteralPath $Dest -Force).Count -gt 0) {
            Write-Fail 'target-not-owned' "$Dest holds no SKILL.md but is not empty" 1
        }
    }
    if ($Dry) {
        Write-Output ("PLAN host={0} dir={1}" -f $Host_, $Dest)
        foreach ($p in $Pieces) {
            Write-Output ("  DRY {0} files={1}" -f $p, (Count-Files (Join-Path $From $p)))
        }
    } else {
        if (Test-Path -LiteralPath $Dest) {
            Write-Output ("OVERWRITE host={0} dir={1}" -f $Host_, $Dest)
        } else {
            New-Item -ItemType Directory -Path $Dest -Force | Out-Null
        }
        foreach ($p in $Pieces) {
            $Src = Join-Path $From $p
            $Dst = Join-Path $Dest $p
            if ((Get-Item -LiteralPath $Src).PSIsContainer) {
                if (Test-Path -LiteralPath $Dst) { Remove-Item -LiteralPath $Dst -Recurse -Force }
                New-Item -ItemType Directory -Path $Dst -Force | Out-Null
                Copy-Item -Path (Join-Path $Src '*') -Destination $Dst -Recurse -Force
            } else {
                Copy-Item -LiteralPath $Src -Destination $Dst -Force
            }
            $n = Count-Files $Dst
            $script:Copied = $script:Copied + $n
            Write-Output ("COPY {0} -> {1} files={2}" -f $p, $Dst, $n)
        }
        foreach ($d in @(Get-ChildItem -LiteralPath $Dest -Recurse -Directory -Force -Filter '__pycache__')) {
            Remove-Item -LiteralPath $d.FullName -Recurse -Force
        }
        foreach ($j in $Junk) {
            if (Test-Path -LiteralPath (Join-Path $Dest $j)) {
                Write-Fail "$j-reached-the-skills-folder" $Dest 1
            }
        }
    }
    Write-PermissionsNote $Host_
    $Flag = 0
    if ($Dry) { $Flag = 1 }
    Write-Output ("INSTALL host={0} dir={1} dry={2}" -f $Host_, $Dest, $Flag)
}

# --- argument handling -------------------------------------------------------------------
switch -Regex ($Target) {
    '^(qoder|claude|cursor)$' { $Hosts = @($Target) }
    '^all$'                   { $Hosts = @('qoder', 'claude', 'cursor') }
    '^auto$' {
        $Hosts = @()
        foreach ($h in @('qoder', 'claude', 'cursor')) {
            if (Test-HostFolder $h) { $Hosts = $Hosts + $h }
        }
    }
    default { Write-Fail 'bad-target' "want-qoder-or-claude-or-cursor-or-all-or-auto got=$Target" 2 }
}

if ($Hosts.Count -eq 0) {
    Write-Output 'SKIP reason=no-host-folder-here hint=pass-Target-qoder-or-claude-or-cursor-or-all'
    Write-Output ('SKIP looked-for={0}{1}.qoder {0}{1}.claude {0}{1}.cursor-or-.agents-or-.grok' -f $HomeDir, $Sep)
    exit 0
}

if (-not (Test-Path -LiteralPath (Join-Path $From 'SKILL.md'))) {
    Write-Fail 'not-a-skill-tree' $From 1
}
foreach ($p in $Pieces) {
    if (-not (Test-Path -LiteralPath (Join-Path $From $p))) { Write-Fail 'missing-piece' $p 1 }
}

foreach ($h in $Hosts) { Install-Host $h }

# --- which hosts are actually live, straight from the adapter ----------------------------
if (-not $Dry) {
    $QoderDest = Get-TargetDir 'qoder'
    $Adapter = Join-Path (Join-Path $QoderDest 'scripts') 'hosts.py'
    if (Test-Path -LiteralPath $Adapter) {
        $Py = $null
        foreach ($cand in @('python', 'python3')) {
            $cmd = Get-Command $cand -ErrorAction SilentlyContinue
            if ($cmd) { $Py = $cmd.Source; break }
        }
        if ($Py) {
            Write-Output ("DETECT {0} -I {1}" -f $Py, $Adapter)
            & $Py -I $Adapter detect
            if ($LASTEXITCODE -ne 0) { Write-Output 'NOTE detect-exited-nonzero' }
        } else {
            Write-Output 'NOTE no-python-on-PATH-skip-detect'
        }
    } else {
        Write-Output 'NOTE detect-skipped reason=qoder-target-not-installed'
    }
    if ($Copied -eq 0) { Write-Output 'NOTE no-files-copied' }
    Write-Output ("INSTALL targets={0} files={1} dry=0 from={2}" -f $Hosts.Count, $Copied, $From)
} else {
    foreach ($p in $Pieces) { $Copied = $Copied + (Count-Files (Join-Path $From $p)) }
    Write-Output ("INSTALL targets={0} files={1} dry=1 from={2}" -f $Hosts.Count, $Copied, $From)
    Write-Output 'NOTE dry-run-wrote-nothing'
}
exit 0
