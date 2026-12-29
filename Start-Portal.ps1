param([switch]$SkipBuild, [switch]$Restart)
$ErrorActionPreference = 'Stop'
$workspace = $PSScriptRoot
$portal = Join-Path $workspace 'barkr-qa-portal'
$frontend = Join-Path $portal 'frontend'
$backend = Join-Path $portal 'backend'
$jar = Join-Path $backend 'target\qa-portal-1.0.0.jar'
$launchRoot = Join-Path $workspace '.cache\portal-launch'
$portalPort = if ($env:PORT) { [int]$env:PORT } elseif ($env:PORTAL_PORT) { [int]$env:PORTAL_PORT } else { 8080 }
$portalUrl = 'http://127.0.0.1:' + $portalPort

function Assert-PortalRestart {
    param($ProcessInfo, $Health, [string]$ExpectedJar, [string]$LaunchRoot)
    if ($ProcessInfo.Name -ne 'java.exe') { throw 'This port belongs to another application; it was not stopped.' }
    $match = [regex]::Match($ProcessInfo.CommandLine, '(?i)-jar\s+(?:"([^"]+)"|(\S+))')
    if (-not $match.Success) { throw 'This Java process is not the portal launcher; it was not stopped.' }
    $actualJar = [IO.Path]::GetFullPath($match.Groups[1].Value + $match.Groups[2].Value)
    $copyRoot = [IO.Path]::GetFullPath($LaunchRoot).TrimEnd('\') + '\'
    if (-not $actualJar.Equals([IO.Path]::GetFullPath($ExpectedJar), [StringComparison]::OrdinalIgnoreCase) -and
        -not $actualJar.StartsWith($copyRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'This port belongs to another workspace; it was not stopped.'
    }
    if ($null -eq $Health -or $null -eq $Health.runActive) { throw 'Cannot confirm the portal is idle; it was not stopped.' }
    if ($Health.runActive) { throw 'A pipeline is active. Let it finish before using -Restart.' }
}

function New-PortalRuntimeJar {
    param([string]$SourceJar, [string]$LaunchRoot)
    $directory = Join-Path $LaunchRoot ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    $copy = Join-Path $directory 'qa-portal.jar'
    Copy-Item -LiteralPath $SourceJar -Destination $copy
    return $copy
}

# Detect a second launch before npm/Maven can try to replace a running JAR.
# The ordinary "already running" path needs no process-inspection privileges.
$portOpen = $false
$portProbe = New-Object Net.Sockets.TcpClient
try { $portProbe.Connect('127.0.0.1', $portalPort); $portOpen = $true }
catch [Net.Sockets.SocketException] { }
finally { $portProbe.Dispose() }
if ($portOpen) {
    if (-not $Restart) {
        Write-Host ('The portal is already running at ' + $portalUrl) -ForegroundColor Yellow
        Write-Host 'Use .\Start-Portal.ps1 -Restart to rebuild and restart it after the active pipeline finishes.'
        return
    }
    $listeners = @(Get-NetTCPConnection -LocalPort $portalPort -State Listen -ErrorAction Stop |
        Select-Object -ExpandProperty OwningProcess -Unique)
    if ($listeners.Count -ne 1) { throw 'The port has multiple owners; no process was stopped.' }
    $runningPortal = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $listeners[0])
    try { $health = Invoke-RestMethod -Uri ($portalUrl + '/api/health') -TimeoutSec 5 }
    catch { throw 'Cannot confirm the running portal is idle. Stop it in its terminal before restarting.' }
    Assert-PortalRestart -ProcessInfo $runningPortal -Health $health -ExpectedJar $jar -LaunchRoot $launchRoot
    Stop-Process -Id $runningPortal.ProcessId -ErrorAction Stop
    Wait-Process -Id $runningPortal.ProcessId -ErrorAction SilentlyContinue
}

# Java and all Python stages share the workspace-root .env. Never print its values.
$sharedEnvironment = Join-Path $workspace '.env'
if (-not $env:JAVA_HOME -and (Test-Path -LiteralPath $sharedEnvironment)) {
    foreach ($environmentLine in [IO.File]::ReadAllLines($sharedEnvironment)) {
        if ($environmentLine -match '^\s*JAVA_HOME\s*=\s*(.*?)\s*$') {
            $env:JAVA_HOME = $matches[1].Trim().Trim('"').Trim("'")
        }
    }
}

if (-not $env:JAVA_HOME) {
    $javaCommand = Get-Command java -ErrorAction SilentlyContinue
    if ($javaCommand) { $env:JAVA_HOME = Split-Path (Split-Path $javaCommand.Source) }
    elseif (Test-Path 'C:\Program Files\Android\Android Studio\jbr\bin\javac.exe') { $env:JAVA_HOME = 'C:\Program Files\Android\Android Studio\jbr' }
    else { throw 'Install JDK 17 or later, then set JAVA_HOME to the JDK folder.' }
}
$java = Join-Path $env:JAVA_HOME 'bin\java.exe'
if (-not (Test-Path -LiteralPath $java)) { throw 'JAVA_HOME does not contain bin\java.exe.' }
$env:BARKR_PROJECT_DIR = Join-Path $workspace 'barkr-database-qa'
$env:PORTAL_RUNTIME_DIR = Join-Path $portal 'runtime'
$env:PORTAL_BRIDGE = Join-Path $portal 'bridge\qa_bridge.py'
if (-not $env:PORTAL_PYTHON) {
    $virtualPython = Join-Path $portal '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $virtualPython) { $env:PORTAL_PYTHON = $virtualPython }
    else { $env:PORTAL_PYTHON = 'python' }
}
& $env:PORTAL_PYTHON -c 'import psycopg2, dotenv, docx'
if ($LASTEXITCODE -ne 0) {
    $virtualDir = Join-Path $portal '.venv'
    & python -m venv $virtualDir
    if ($LASTEXITCODE -ne 0) { throw 'Unable to create the QA Python environment.' }
    $env:PORTAL_PYTHON = Join-Path $virtualDir 'Scripts\python.exe'
    & $env:PORTAL_PYTHON -m pip install -r (Join-Path $workspace 'barkr-database-qa\requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'QA dependency installation failed.' }
}

if (-not $SkipBuild) {
    if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) { throw 'Install Node.js 22.12+ or 24+ to build the Angular frontend.' }
    Push-Location $frontend
    try {
        if (-not (Test-Path -LiteralPath 'node_modules\@angular\cli')) {
            & npm.cmd ci --no-fund --no-audit
            if ($LASTEXITCODE -ne 0) { throw 'Angular dependency installation failed.' }
        }
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Angular build failed.' }
    } finally { Pop-Location }

    $mavenCommand = Get-Command mvn.cmd -ErrorAction SilentlyContinue
    if ($mavenCommand) { $maven = $mavenCommand.Source }
    else {
        $toolsDir = Join-Path $workspace '.tools'
        $maven = Join-Path $toolsDir 'apache-maven-3.9.11\bin\mvn.cmd'
        if (-not (Test-Path -LiteralPath $maven)) {
            New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $mavenArchive = Join-Path $toolsDir 'maven.zip'
            Invoke-WebRequest -UseBasicParsing 'https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.9.11/apache-maven-3.9.11-bin.zip' -OutFile $mavenArchive
            Expand-Archive -LiteralPath $mavenArchive -DestinationPath $toolsDir -Force
        }
    }
    Push-Location $backend
    try {
        $repositoryOption = '-Dmaven.repo.local=' + (Join-Path $workspace '.cache\maven')
        & $maven $repositoryOption package -q
        if ($LASTEXITCODE -ne 0) { throw 'Spring Boot build or tests failed.' }
    } finally { Pop-Location }
}
if (-not (Test-Path -LiteralPath $jar)) { throw 'The application has not been built. Run .\Start-Portal.ps1 without -SkipBuild.' }
$runtimeJar = New-PortalRuntimeJar -SourceJar $jar -LaunchRoot $launchRoot
Write-Host ('Barkr QA Portal: ' + $portalUrl) -ForegroundColor Yellow
Write-Host 'Keep this terminal open. Press Ctrl+C to stop the portal.'
# Run a private copy so Maven can rebuild target/ while this portal is running.
& $java -jar $runtimeJar --debug=false
