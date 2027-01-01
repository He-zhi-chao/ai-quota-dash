param(
    [ValidateSet('antigravity', 'skills', 'codex', 'dsh', 'all')]
    [string]$Target = 'antigravity',
    [switch]$Uninstall,
    [string]$PythonExe = '',
    [string]$DataFile = ''
)

$ErrorActionPreference = 'Stop'
$RepoRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path))
$PluginName = 'ai-quota-dashboard'
$UserHome = $env:USERPROFILE
$AgyPluginDir = Join-Path $UserHome ".gemini\config\plugins\$PluginName"
$GlobalSkillDir = Join-Path $UserHome ".agents\skills\$PluginName"
$CodexDir = Join-Path $UserHome '.codex'
$CodexConfigPath = Join-Path $CodexDir 'config.toml'
$DshDir = Join-Path $UserHome '.dsh'
$DshConfigPath = Join-Path $DshDir 'cordis.patch.yml'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$StartMarker = '# >>> ai-quota-dashboard MCP start'
$EndMarker = '# <<< ai-quota-dashboard MCP end'
$Summary = @()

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

function ConvertTo-TomlString {
    param([string]$Value)
    $escaped = $Value.Replace('\', '\\').Replace('"', '\"')
    return '"' + $escaped + '"'
}

function ConvertTo-YamlSingleQuoted {
    param([string]$Value)
    return "'" + $Value.Replace("'", "''") + "'"
}

function Get-MarkerState {
    param([string]$Text)
    $start = $Text.IndexOf($StartMarker)
    if ($start -ge 0) {
        $end = $Text.IndexOf($EndMarker, $start)
    } else {
        $end = $Text.IndexOf($EndMarker)
    }
    if ($start -ge 0 -and $end -ge 0) {
        return @{ State = 'block'; Start = $start; End = ($end + $EndMarker.Length) }
    }
    if ($start -ge 0 -or $end -ge 0) {
        return @{ State = 'malformed'; Start = $start; End = $end }
    }
    return @{ State = 'none'; Start = -1; End = -1 }
}

function Merge-MarkedBlock {
    param([string]$Text, [string]$Block)
    $state = Get-MarkerState -Text $Text
    if ($state.State -eq 'malformed') {
        return @{ State = 'malformed'; Content = $Text }
    }
    if ($state.State -eq 'block') {
        $content = $Text.Substring(0, $state.Start) + $Block + $Text.Substring($state.End)
        return @{ State = 'block'; Content = $content }
    }
    if ([string]::IsNullOrWhiteSpace($Text)) {
        return @{ State = 'added'; Content = $Block }
    }
    $prefix = $Text
    if (-not $prefix.EndsWith("`n")) {
        $prefix += "`r`n"
    }
    $prefix += "`r`n"
    return @{ State = 'added'; Content = ($prefix + $Block) }
}

function Remove-MarkedBlock {
    param([string]$Text)
    $state = Get-MarkerState -Text $Text
    if ($state.State -ne 'block') {
        return @{ State = $state.State; Content = $Text }
    }
    $content = $Text.Substring(0, $state.Start) + $Text.Substring($state.End)
    return @{ State = 'removed'; Content = $content }
}

function New-CodexMcpBlock {
    param(
        [string]$PythonPath,
        [string]$McpServerPath,
        [string]$DataPath,
        [string]$AppRoot
    )
    $qPy = ConvertTo-TomlString $PythonPath
    $qMcp = ConvertTo-TomlString $McpServerPath
    $qData = ConvertTo-TomlString $DataPath
    $qRoot = ConvertTo-TomlString $AppRoot
    $lines = @(
        '# >>> ai-quota-dashboard MCP start',
        '[mcp_servers.ai-quota-dashboard]',
        "command = $qPy",
        "args = [$qMcp]",
        '',
        '[mcp_servers.ai-quota-dashboard.env]',
        "AI_QUOTA_DATA_FILE = $qData",
        "AI_QUOTA_APP_ROOT = $qRoot",
        '# <<< ai-quota-dashboard MCP end'
    )
    return ($lines -join "`r`n")
}

function New-DshMcpBlock {
    param(
        [string]$PythonPath,
        [string]$McpServerPath,
        [string]$DataPath,
        [string]$AppRoot
    )
    $qPy = ConvertTo-YamlSingleQuoted $PythonPath
    $qMcp = ConvertTo-YamlSingleQuoted $McpServerPath
    $qRoot = ConvertTo-YamlSingleQuoted $AppRoot
    $qData = ConvertTo-YamlSingleQuoted $DataPath
    $lines = @(
        '# >>> ai-quota-dashboard MCP start',
        '- insert:',
        '    - id: mcp-ai-quota-dashboard',
        "      name: '@deepseek-ai/dsh-mcp-client'",
        '      config:',
        '        serverName: ai-quota-dashboard',
        '        transport: stdio',
        "        command: $qPy",
        '        args:',
        "          - $qMcp",
        "        cwd: $qRoot",
        '        env:',
        "          AI_QUOTA_DATA_FILE: $qData",
        "          AI_QUOTA_APP_ROOT: $qRoot",
        '        startupTimeoutMs: 30000',
        '        failOnStartupError: false',
        '# <<< ai-quota-dashboard MCP end'
    )
    return ($lines -join "`r`n")
}

function Install-CodexMcp {
    param(
        [string]$PythonPath,
        [string]$McpServerPath,
        [string]$DataPath,
        [string]$AppRoot,
        [bool]$ExplicitTarget
    )
    if (-not (Test-Path $CodexDir)) {
        if (-not $ExplicitTarget) {
            return "[skipped] Codex MCP: $CodexDir not detected"
        }
        New-Item -ItemType Directory -Force -Path $CodexDir | Out-Null
    }
    $exists = Test-Path $CodexConfigPath
    $text = ''
    if ($exists) {
        $text = [System.IO.File]::ReadAllText($CodexConfigPath, [System.Text.Encoding]::UTF8)
    }
    $state = Get-MarkerState -Text $text
    if ($state.State -eq 'malformed') {
        return "[skipped] Codex MCP: incomplete marker block in $CodexConfigPath"
    }
    if ($state.State -eq 'none' -and [regex]::IsMatch($text, '(?m)^\s*\[\s*mcp_servers\.(?:"ai-quota-dashboard"|ai-quota-dashboard)\s*\]\s*(?:#.*)?$')) {
        return "[skipped] Codex MCP: existing manual [mcp_servers.ai-quota-dashboard] in $CodexConfigPath"
    }
    $block = New-CodexMcpBlock -PythonPath $PythonPath -McpServerPath $McpServerPath -DataPath $DataPath -AppRoot $AppRoot
    $merged = Merge-MarkedBlock -Text $text -Block $block
    if ($merged.State -eq 'malformed') {
        return "[skipped] Codex MCP: incomplete marker block in $CodexConfigPath"
    }
    $changed = (-not $exists) -or ($merged.Content -ne $text)
    if ($changed) {
        [System.IO.File]::WriteAllText($CodexConfigPath, $merged.Content, $Utf8NoBom)
    }
    if ($state.State -eq 'block') {
        if ($changed) {
            return "[updated] Codex MCP: $CodexConfigPath"
        }
        return "[unchanged] Codex MCP: $CodexConfigPath"
    }
    return "[configured] Codex MCP: $CodexConfigPath"
}

function Uninstall-CodexMcp {
    if (-not (Test-Path $CodexConfigPath)) {
        return "[skipped] Codex MCP: $CodexConfigPath not found"
    }
    $text = [System.IO.File]::ReadAllText($CodexConfigPath, [System.Text.Encoding]::UTF8)
    $removed = Remove-MarkedBlock -Text $text
    if ($removed.State -eq 'none') {
        return "[skipped] Codex MCP: no managed marker block in $CodexConfigPath"
    }
    if ($removed.State -eq 'malformed') {
        return "[skipped] Codex MCP: incomplete marker block in $CodexConfigPath"
    }
    $newText = $removed.Content
    if ([string]::IsNullOrWhiteSpace($newText)) {
        $newText = ''
    }
    [System.IO.File]::WriteAllText($CodexConfigPath, $newText, $Utf8NoBom)
    return "[removed] Codex MCP block: $CodexConfigPath"
}

function Install-DshMcp {
    param(
        [string]$PythonPath,
        [string]$McpServerPath,
        [string]$DataPath,
        [string]$AppRoot,
        [bool]$ExplicitTarget
    )
    if (-not (Test-Path $DshDir)) {
        if (-not $ExplicitTarget) {
            return "[skipped] DSH MCP: $DshDir not detected"
        }
        New-Item -ItemType Directory -Force -Path $DshDir | Out-Null
    }
    $exists = Test-Path $DshConfigPath
    $text = ''
    if ($exists) {
        $text = [System.IO.File]::ReadAllText($DshConfigPath, [System.Text.Encoding]::UTF8)
    }
    $state = Get-MarkerState -Text $text
    if ($state.State -eq 'malformed') {
        return "[skipped] DSH MCP: incomplete marker block in $DshConfigPath"
    }
    if ($state.State -eq 'none' -and [regex]::IsMatch($text, '(?m)^\s*(?:-\s+)?id:\s*[''"]?mcp-ai-quota-dashboard[''"]?\s*(?:#.*)?$')) {
        return "[skipped] DSH MCP: existing manual id mcp-ai-quota-dashboard in $DshConfigPath"
    }
    if ($state.State -eq 'none' -and $text.Trim() -eq '[]') {
        $text = ''
    }
    $block = New-DshMcpBlock -PythonPath $PythonPath -McpServerPath $McpServerPath -DataPath $DataPath -AppRoot $AppRoot
    $merged = Merge-MarkedBlock -Text $text -Block $block
    if ($merged.State -eq 'malformed') {
        return "[skipped] DSH MCP: incomplete marker block in $DshConfigPath"
    }
    $changed = (-not $exists) -or ($merged.Content -ne $text)
    if ($changed) {
        [System.IO.File]::WriteAllText($DshConfigPath, $merged.Content, $Utf8NoBom)
    }
    if ($state.State -eq 'block') {
        if ($changed) {
            return "[updated] DSH MCP: $DshConfigPath"
        }
        return "[unchanged] DSH MCP: $DshConfigPath"
    }
    return "[configured] DSH MCP: $DshConfigPath"
}

function Uninstall-DshMcp {
    if (-not (Test-Path $DshConfigPath)) {
        return "[skipped] DSH MCP: $DshConfigPath not found"
    }
    $text = [System.IO.File]::ReadAllText($DshConfigPath, [System.Text.Encoding]::UTF8)
    $removed = Remove-MarkedBlock -Text $text
    if ($removed.State -eq 'none') {
        return "[skipped] DSH MCP: no managed marker block in $DshConfigPath"
    }
    if ($removed.State -eq 'malformed') {
        return "[skipped] DSH MCP: incomplete marker block in $DshConfigPath"
    }
    $newText = $removed.Content
    if ([string]::IsNullOrWhiteSpace($newText)) {
        $newText = '[]'
    }
    [System.IO.File]::WriteAllText($DshConfigPath, $newText, $Utf8NoBom)
    return "[removed] DSH MCP block: $DshConfigPath"
}

if ($Uninstall) {
    if ($Target -eq 'antigravity' -or $Target -eq 'all') {
        if (Test-Path $AgyPluginDir) {
            Remove-Item -Path $AgyPluginDir -Recurse -Force
            $Summary += "[removed] Antigravity plugin: $AgyPluginDir"
        } else {
            $Summary += "[skipped] Antigravity plugin not installed: $AgyPluginDir"
        }
    }
    if ($Target -eq 'skills' -or $Target -eq 'all') {
        if (Test-Path $GlobalSkillDir) {
            Remove-Item -Path $GlobalSkillDir -Recurse -Force
            $Summary += "[removed] Global skill: $GlobalSkillDir"
        } else {
            $Summary += "[skipped] Global skill not installed: $GlobalSkillDir"
        }
    }
    if ($Target -eq 'codex' -or $Target -eq 'all') {
        $Summary += Uninstall-CodexMcp
    }
    if ($Target -eq 'dsh' -or $Target -eq 'all') {
        $Summary += Uninstall-DshMcp
    }
    Write-Output ""
    Write-Output "Summary:"
    foreach ($line in $Summary) {
        Write-Output "  $line"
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
$McpServerPath = Join-Path $RepoRoot 'mcp_server.py'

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

    $AgyMcpServerPath = Join-Path $AgyPluginDir 'mcp_server.py'
    $mcpConfig = [ordered]@{
        mcpServers = [ordered]@{
            'ai-quota-dashboard' = [ordered]@{
                command = $PyPath
                args    = @($AgyMcpServerPath)
                env     = [ordered]@{
                    AI_QUOTA_DATA_FILE = $DataPath
                    AI_QUOTA_APP_ROOT  = $RepoRoot
                }
            }
        }
    }
    [System.IO.File]::WriteAllText(
        (Join-Path $AgyPluginDir 'mcp_config.json'),
        ($mcpConfig | ConvertTo-Json -Depth 5),
        $Utf8NoBom
    )
    $Summary += "[installed] Antigravity plugin: $AgyPluginDir"
}

if ($Target -eq 'skills' -or $Target -eq 'all') {
    New-Item -ItemType Directory -Force -Path $GlobalSkillDir | Out-Null
    Copy-Item -Path (Join-Path $RepoRoot 'skills\ai-quota-dashboard\SKILL.md') -Destination (Join-Path $GlobalSkillDir 'SKILL.md') -Force
    $meta = @(
        "CLI path: $PyPath `"$(Join-Path $RepoRoot 'cli.py')`"",
        "Data file: $DataPath",
        "App root: $RepoRoot"
    ) -join "`r`n"
    [System.IO.File]::WriteAllText((Join-Path $GlobalSkillDir 'LOCAL_PATH.txt'), $meta, $Utf8NoBom)
    $Summary += "[installed] Global skill: $GlobalSkillDir"
}

$ExplicitCodex = ($Target -eq 'codex')
if ($ExplicitCodex -or ($Target -eq 'all' -and (Test-Path $CodexDir))) {
    $Summary += Install-CodexMcp -PythonPath $PyPath -McpServerPath $McpServerPath -DataPath $DataPath -AppRoot $RepoRoot -ExplicitTarget $ExplicitCodex
} elseif ($Target -eq 'all') {
    $Summary += "[skipped] Codex MCP: $CodexDir not detected"
}

$ExplicitDsh = ($Target -eq 'dsh')
if ($ExplicitDsh -or ($Target -eq 'all' -and (Test-Path $DshDir))) {
    $Summary += Install-DshMcp -PythonPath $PyPath -McpServerPath $McpServerPath -DataPath $DataPath -AppRoot $RepoRoot -ExplicitTarget $ExplicitDsh
} elseif ($Target -eq 'all') {
    $Summary += "[skipped] DSH MCP: $DshDir not detected"
}

Write-Output ""
Write-Output "Python: $PyPath"
Write-Output "Data:   $DataPath"
Write-Output "Summary:"
foreach ($line in $Summary) {
    Write-Output "  $line"
}
