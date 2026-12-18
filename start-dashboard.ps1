param([switch]$Advanced)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    throw "Project virtual environment not found."
}

if (-not (Test-Path ".env.smtp") -or -not (Test-Path "secrets/email/smtp-password")) {
    throw "SMTP configuration is missing."
}

if (-not (Select-String -Quiet -Path "monitor/alert_delivery.py" -Pattern "from delivery_control import ChannelControl")) {
    throw "Run python dashboard/install_dashboard.py first."
}

$compose = @(
    "compose", "--env-file", ".env.smtp",
    "-f", "docker-compose.yml",
    "-f", "docker-compose.email.yml",
    "-f", "docker-compose.dashboard.yml"
)

$env:DASHBOARD_ADVANCED_TESTS = "false"

if ($Advanced) {
    foreach ($file in @(
        "docker-compose.crash-test.yml",
        "docker-compose.container-oom-test.yml",
        "docker-compose.host-oom-test.yml"
    )) {
        if (-not (Test-Path $file)) {
            throw "Required advanced test file missing: $file"
        }
    }

    $compose += @(
        "-f", "docker-compose.crash-test.yml",
        "-f", "docker-compose.host-oom-test.yml"
    )

    $env:DASHBOARD_ADVANCED_TESTS = "true"
}

docker @compose config --quiet
if ($LASTEXITCODE -ne 0) { throw "Invalid Compose configuration." }

docker @compose up --build -d --no-deps mock-vllm docker-api-proxy
if ($LASTEXITCODE -ne 0) { throw "Container startup failed." }

# Create a fresh monitor: the container-local switch is absent and email starts OFF.
docker @compose up --build -d --no-deps --force-recreate monitor
if ($LASTEXITCODE -ne 0) { throw "Monitor startup failed." }

& $python -m dashboard.control
if ($LASTEXITCODE -ne 0) { throw "Could not initialize the notification switch." }

Write-Output "Open http://127.0.0.1:8500 in your browser."
Write-Output "Press Ctrl+C here to stop the dashboard and request email switch off."

try {
    & $python -m uvicorn dashboard.app:app --host 127.0.0.1 --port 8500 --no-access-log
}
finally {
    & $python -m dashboard.control
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Email switch could not be disabled. Stop the monitor if necessary."
    }
    Remove-Item Env:DASHBOARD_ADVANCED_TESTS -ErrorAction SilentlyContinue
}
