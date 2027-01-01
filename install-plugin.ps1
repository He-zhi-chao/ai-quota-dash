param(
    [ValidateSet('antigravity', 'skills', 'all')]
    [string]$Target = 'antigravity',
    [switch]$Uninstall,
    [string]$PythonExe = '',
    [string]$DataFile = ''
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PluginName = 'ai-quota-dashboard'
$AgyPluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\$PluginName"
$GlobalSkillDir = Join-Path $env:USERPROFILE ".agents\skills\$PluginName"

function Resolve-PythonExe {
    param([string]$Hint)
    if ($Hint -and (Test-Path $Hint)) {
        return (Resolve-Path $Hint).Path
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) {
        return $cmd.Source
    }
    throw 'Python not found. Please install Python 3.10+ or pass -PythonExe <path>.'
}

function Copy-CleanTree {
    param([string]$Src, [string]$Dst)
    if (-not (Test-Path $Src)) {
        return
    }
    New-Item -ItemType Directory -Force -Path $Dst | Out-Null
    Get-ChildItem -Path $Src -Recurse -Force | ForEach-Object {
        if ($_.FullName -match '\\__pycache__(\\|$)' -or $_.Extension -eq '.pyc') {
            return
        }
        $rel = $_.FullName.Substring($Src.Length).TrimStart('\', '/')
        $targetPath = Join-Path $Dst $rel
        if ($_.PSIsContainer) {
            New-Item -ItemType Directory -Force -Path $targetPath | Out-Null
        } else {
            $parent = Split-Path -Parent $targetPath
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
            Copy-Item -Path $_.FullName -Destination $targetPath -Force
        }
    }
}

if ($Uninstall) {
    if ($Target -eq 'antigravity' -or $Target -eq 'all') {
        if (Test-Path $AgyPluginDir) {
            Remove-Item -Path $AgyPluginDir -Recurse -Force
            Write-Output "Removed Antigravity plugin: $AgyPluginDir"
        } else {
            Write-Output "Antigravity plugin not installed: $AgyPluginDir"
        }
    }
    if ($Target -eq 'skills' -or $Target -eq 'all') {
        if (Test-Path $GlobalSkillDir) {
            Remove-Item -Path $GlobalSkillDir -Recurse -Force
            Write-Output "Removed global skill: $GlobalSkillDir"
        } else {
            Write-Output "Global skill not installed: $GlobalSkillDir"
        }
    }
    exit 0
}

$PyPath = Resolve-PythonExe -Hint $PythonExe
if ($DataFile) {
    $DataPath = [System.IO.Path]::GetFullPath($DataFile)
} elseif (Test-Path (Join-Path $RepoRoot 'data.json')) {
    $DataPath = Join-Path $RepoRoot 'data.json'
} elseif (Test-Path (Join-Path $RepoRoot 'dist\data.json')) {
    $DataPath = Join-Path $RepoRoot 'dist\data.json'
} else {
    $DataPath = Join-Path $RepoRoot 'data.json'
}

if ($Target -eq 'antigravity' -or $Target -eq 'all') {
    New-Item -ItemType Directory -Force -Path $AgyPluginDir | Out-Null

    foreach ($file in @('plugin.json', 'README.md', 'cli.py', 'mcp_server.py', 'backend.py')) {
        $src = Join-Path $RepoRoot $file
        if (Test-Path $src) {
            Copy-Item -Path $src -Destination (Join-Path $AgyPluginDir $file) -Force
        }
    }
    Copy-CleanTree -Src (Join-Path $RepoRoot 'core') -Dst (Join-Path $AgyPluginDir 'core')
    Copy-CleanTree -Src (Join-Path $RepoRoot 'assets') -Dst (Join-Path $AgyPluginDir 'assets')
    Copy-CleanTree -Src (Join-Path $RepoRoot 'rules') -Dst (Join-Path $AgyPluginDir 'rules')
    Copy-CleanTree -Src (Join-Path $RepoRoot 'skills') -Dst (Join-Path $AgyPluginDir 'skills')

    $McpServerPath = Join-Path $AgyPluginDir 'mcp_server.py'
    $mcpConfig = [ordered]@{
        mcpServers = [ordered]@{
            'ai-quota-dashboard' = [ordered]@{
                command = $PyPath
                args    = @($McpServerPath)
                env     = [ordered]@{
                    AI_QUOTA_DATA_FILE = $DataPath
                    AI_QUOTA_APP_ROOT  = $RepoRoot
                }
            }
        }
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText(
        (Join-Path $AgyPluginDir 'mcp_config.json'),
        ($mcpConfig | ConvertTo-Json -Depth 5),
        $utf8NoBom
    )
    Write-Output "Installed Antigravity plugin: $AgyPluginDir"
    Write-Output "  python: $PyPath"
    Write-Output "  data:   $DataPath"
    Write-Output "  next:   Restart/refresh Antigravity and confirm 'AI 额度与智能体看板' is enabled in Plugins/Customizations."
}

if ($Target -eq 'skills' -or $Target -eq 'all') {
    New-Item -ItemType Directory -Force -Path $GlobalSkillDir | Out-Null
    Copy-Item -Path (Join-Path $RepoRoot 'skills\ai-quota-dashboard\SKILL.md') -Destination (Join-Path $GlobalSkillDir 'SKILL.md') -Force
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $meta = @(
        "CLI path: $PyPath `"$(Join-Path $RepoRoot 'cli.py')`"",
        "Data file: $DataPath",
        "App root: $RepoRoot"
    ) -join "`r`n"
    [System.IO.File]::WriteAllText((Join-Path $GlobalSkillDir 'LOCAL_PATH.txt'), $meta, $utf8NoBom)
    Write-Output "Installed global skill: $GlobalSkillDir"
}
