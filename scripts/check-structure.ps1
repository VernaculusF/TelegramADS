$ErrorActionPreference = "Stop"

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$violations = New-Object System.Collections.Generic.List[string]

$allowedRootNames = @(
    ".agents",
    ".codex",
    ".env.example",
    ".git",
    ".gitignore",
    "data",
    "docs",
    "pyproject.toml",
    "README.md",
    "scripts",
    "src",
    "tests"
)

$requiredDirectories = @(
    "data",
    "docs",
    "docs/agent",
    "docs/checklists",
    "docs/todo",
    "scripts",
    "src",
    "tests"
)

$ignoredPaths = @(
    "data",
    "docs/temp",
    "docs/trash"
)

function Add-Violation {
    param([string] $Message)
    $violations.Add($Message) | Out-Null
}

function Test-GitIgnored {
    param([string] $RelativePath)

    git -C $root check-ignore -q -- $RelativePath
    return $LASTEXITCODE -eq 0
}

foreach ($directory in $requiredDirectories) {
    $path = Join-Path $root $directory
    if (-not (Test-Path -LiteralPath $path -PathType Container)) {
        Add-Violation "Missing required directory: $directory"
    }
}

foreach ($entry in Get-ChildItem -LiteralPath $root -Force) {
    if ($allowedRootNames -contains $entry.Name) {
        continue
    }

    if (Test-GitIgnored $entry.Name) {
        continue
    }

    Add-Violation "Unexpected root entry: $($entry.Name)"
}

foreach ($ignoredPath in $ignoredPaths) {
    if (-not (Test-GitIgnored $ignoredPath)) {
        Add-Violation "Path must be ignored by git: $ignoredPath"
    }
}

$forbiddenRootPatterns = @("*.db", "*.sqlite", "*.sqlite3", "*.session")
foreach ($pattern in $forbiddenRootPatterns) {
    $matches = Get-ChildItem -LiteralPath $root -File -Filter $pattern -Force
    foreach ($match in $matches) {
        if (-not (Test-GitIgnored $match.Name)) {
            Add-Violation "Forbidden root data file: $($match.Name)"
        }
    }
}

if (Test-Path -LiteralPath (Join-Path $root ".env") -PathType Leaf) {
    if (-not (Test-GitIgnored ".env")) {
        Add-Violation ".env must be ignored by git"
    }
}

if ($violations.Count -gt 0) {
    Write-Output "Structure check failed:"
    foreach ($violation in $violations) {
        Write-Output "- $violation"
    }
    exit 1
}

Write-Output "Structure check passed."
exit 0
