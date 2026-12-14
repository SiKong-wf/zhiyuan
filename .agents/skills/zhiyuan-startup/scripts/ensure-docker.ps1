param(
  [int]$TimeoutSeconds = 90
)

$ErrorActionPreference = 'Continue'

function Test-DockerReady {
  cmd /c "docker info >nul 2>&1"
  return ($LASTEXITCODE -eq 0)
}

if (-not (Test-DockerReady)) {
  $candidates = @(
    'D:\DevTools\Docker\Desktop\Docker Desktop.exe',
    'C:\Program Files\Docker\Docker\Docker Desktop.exe'
  )

  $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
  if ($dockerCmd -and $dockerCmd.Source) {
    $desktopDir = Split-Path (Split-Path (Split-Path $dockerCmd.Source -Parent) -Parent) -Parent
    $derivedExe = Join-Path $desktopDir 'Docker Desktop.exe'
    if ($derivedExe -and ($candidates -notcontains $derivedExe)) {
      $candidates = @($derivedExe) + $candidates
    }
  }

  $desktopExe = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $desktopExe) {
    Write-Error "Docker engine is not running and Docker Desktop.exe was not found."
    exit 1
  }

  Write-Host "Docker engine not running. Launching Docker Desktop (detached): $desktopExe"
  # Launch via WMI Win32_Process so Docker Desktop lives outside the caller's Windows Job Object
  $launched = $false
  try {
    $res = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = "`"$desktopExe`"" } -ErrorAction Stop
    if ($res.ReturnValue -eq 0) { $launched = $true }
  } catch {
    $launched = $false
  }
  if (-not $launched) {
    Start-Process -FilePath 'explorer.exe' -ArgumentList "`"$desktopExe`""
  }

  $maxTries = [Math]::Ceiling($TimeoutSeconds / 2)
  $ready = $false
  for ($i = 0; $i -lt $maxTries; $i++) {
    if (Test-DockerReady) {
      $ready = $true
      break
    }
    Start-Sleep -Seconds 2
  }

  if (-not $ready) {
    Write-Error "Timed out after ${TimeoutSeconds}s waiting for Docker engine."
    exit 1
  }
}

# --wait blocks until postgres / redis / rabbitmq healthchecks all report healthy inside WSL2
docker compose up -d --wait
if ($LASTEXITCODE -ne 0) {
  exit $LASTEXITCODE
}

# On Windows Docker Desktop, host-side TCP port forwarding (5433/6380/5673) can lag a few seconds behind container healthchecks
$requiredPorts = @(5433, 6380, 5673)
foreach ($port in $requiredPorts) {
  $bound = $false
  for ($i = 0; $i -lt 30; $i++) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
      $iar = $client.BeginConnect('127.0.0.1', $port, $null, $null)
      if ($iar.AsyncWaitHandle.WaitOne(500, $false) -and $client.Connected) {
        $client.EndConnect($iar)
        $bound = $true
        break
      }
    } catch {
      # retry until port forwarding is active
    } finally {
      $client.Close()
    }
    Start-Sleep -Seconds 1
  }
  if (-not $bound) {
    Write-Warning "Host port 127.0.0.1:$port did not accept TCP connections within 30s."
  }
}

