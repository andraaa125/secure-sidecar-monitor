param([switch]$Setup)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$image = "ghcr.io/ggml-org/llama.cpp:server-b13642@sha256:718b36c05850675e9c7a19e7f57ee21497556e83fbb58a2b81f2ac3119eee4ee"
$volume = "secure-sidecar-monitor-gguf-model"
$runtimeName = "sidecar-local-model"
$downloadName = "secure-sidecar-gguf-download"
$compose = @("compose", "-f", "docker-compose.yml", "-f", "docker-compose.local-ai.yml")
$helperImage = "mock-vllm:1.2.0"

$available = docker info --format '{{.MemTotal}}'
if ($LASTEXITCODE -ne 0 -or $available -notmatch '^\d+$') {
    throw "Start Docker Desktop before running this script."
}
if ([int64]$available -lt 1792MB) {
    throw "Docker must have at least 1792 MiB available for the bounded CPU demo. No model container was started."
}

$oldIgnore = $env:COMPOSE_IGNORE_ORPHANS
$oldRemove = $env:COMPOSE_REMOVE_ORPHANS
$oldAI = $env:DASHBOARD_LOCAL_AI
$env:COMPOSE_IGNORE_ORPHANS = "true"
$env:COMPOSE_REMOVE_ORPHANS = "false"
$env:DASHBOARD_LOCAL_AI = "true"
$runtimeStarted = $false
try {
    if ($Setup) {
        $busy = docker ps --format '{{.Names}}'
        if ($LASTEXITCODE -ne 0) { throw "Cannot inspect containers." }
        if ($busy -contains $runtimeName) { throw "Stop the existing local dashboard before running setup." }
        $old = docker ps -a --format '{{.Names}}'
        if ($LASTEXITCODE -ne 0) { throw "Cannot inspect containers." }
        if ($old -contains $downloadName) { throw "A previous download container exists. Stop that specific container before retrying." }

        $digests = docker image ls --digests --format '{{.Digest}}'
        if ($LASTEXITCODE -ne 0) { throw "Cannot inspect local images." }
        $wantedDigest = ($image -split "@", 2)[1]
        if (-not ($digests -contains $wantedDigest)) {
            # Inspect the exact, pinned amd64 manifest before downloading any layers.
            Write-Output "Checking CPU inference image compressed size..."
            $manifestText = docker buildx imagetools inspect --raw $image
            if ($LASTEXITCODE -ne 0) { throw "Cannot verify image download size. No layers downloaded." }
            $manifest = ($manifestText -join "`n") | ConvertFrom-Json
            if (-not $manifest.layers) { throw "Cannot verify exact platform image size." }
            $bytes = 0L
            foreach ($layer in $manifest.layers) {
                if (-not $layer.size -or [long]$layer.size -le 0) { throw "Invalid layer size." }
                $bytes += [long]$layer.size
            }
            Write-Output ("CPU image compressed layers: {0:N1} MB" -f ($bytes / 1000000))
            if ($bytes -gt 600000000) { throw "Image exceeds 600 MB download budget; no pull attempted." }
            docker pull --platform linux/amd64 $image
            if ($LASTEXITCODE -ne 0) { throw "CPU image download failed." }
        }

        $helper = docker image ls --quiet --filter "reference=$helperImage"
        if ($LASTEXITCODE -ne 0) { throw "Cannot check helper image." }
        if (-not $helper) {
            docker compose -f docker-compose.yml build mock-vllm
            if ($LASTEXITCODE -ne 0) { throw "Mock service image build failed." }
        }
        docker volume create $volume | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Model storage creation failed." }
        Write-Output "Preparing Qwen GGUF model (429 MB). Existing verified model is reused."
        # Only the public model is downloaded in this temporary container. No host files,
        # SMTP secrets, user prompts or runtime logs are mounted. Verify SHA-256.
        $downloadCode = @'
import hashlib, os, pathlib, urllib.request
path = pathlib.Path("/models/qwen.gguf")
part = path.with_suffix(".partial")
expected = "7671c0c304e6ce5a7fc577bcb12aba01e2c155cc2efd29b2213c95b18edaf6ed"
url = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_0.gguf"
def digest(file):
    h = hashlib.sha256()
    with file.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
if path.is_file() and digest(path) == expected:
    print("Verified existing model.", flush=True)
else:
    try:
        h = hashlib.sha256()
        total = 0
        with urllib.request.urlopen(url, timeout=30) as response, part.open("wb") as target:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                total += len(chunk)
                if total > 450_000_000:
                    raise RuntimeError("Model exceeds download budget")
                h.update(chunk)
                target.write(chunk)
                if total // (32 * 1024 * 1024) != (total - len(chunk)) // (32 * 1024 * 1024):
                    print(f"Downloaded {total / 1e6:.0f} MB", flush=True)
        if h.hexdigest() != expected:
            raise RuntimeError("Model checksum mismatch")
        os.chmod(part, 0o644)
        os.replace(part, path)
        print("Model downloaded and checksum verified.", flush=True)
    finally:
        if part.exists():
            part.unlink()
'@
        $downloadCode | docker run --rm -i --name $downloadName --network bridge --memory 128m --memory-swap 128m --cpus 0.5 --cap-drop ALL --security-opt no-new-privileges:true --user 0:0 -v "${volume}:/models" --entrypoint python $helperImage -
        if ($LASTEXITCODE -ne 0) { throw "Model download or verification failed." }
    }

    $existingVolume = docker volume ls --format '{{.Name}}'
    if ($LASTEXITCODE -ne 0 -or -not ($existingVolume -contains $volume)) {
        throw "Run .\start-local-dashboard.ps1 -Setup first."
    }

    docker @compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw "Invalid local model Compose configuration." }
    docker @compose up -d --no-deps local-model
    if ($LASTEXITCODE -ne 0) { throw "Local model startup failed." }
    $runtimeStarted = $true

    $limits = docker inspect $runtimeName --format '{{.HostConfig.Privileged}}|{{.HostConfig.Memory}}|{{.HostConfig.MemorySwap}}|{{len .HostConfig.PortBindings}}'
    if ($LASTEXITCODE -ne 0 -or $limits -ne "false|1258291200|1258291200|0") {
        throw "Local model isolation or limits could not be verified."
    }
    $network = docker inspect $runtimeName --format '{{range $name, $value := .NetworkSettings.Networks}}{{$name}}{{end}}'
    if ($LASTEXITCODE -ne 0 -or $network -notmatch '^[a-zA-Z0-9_-]+_inference-network$') {
        throw "Unexpected model network."
    }
    $internal = docker network inspect $network --format '{{.Internal}}'
    if ($LASTEXITCODE -ne 0 -or $internal -ne "true") { throw "Model network is not internal." }

    # Use the existing Python image as a small isolated readiness client.
    $probeCode = @'
import json, time, urllib.request
base = "http://local-model:8080"
for attempt in range(60):
    try:
        with urllib.request.urlopen(base + "/health", timeout=2) as response:
            if response.status == 200:
                break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit("Local model not ready within timeout.")
body = json.dumps({"model":"qwen2.5:0.5b-instruct","messages":[{"role":"user","content":"Reply with only OK."}],"max_tokens":8,"stream":False}).encode()
request = urllib.request.Request(base + "/v1/chat/completions", data=body, headers={"Content-Type":"application/json"})
with urllib.request.urlopen(request, timeout=45) as response:
    data = json.loads(response.read(65536))
if not data["choices"][0]["message"]["content"].strip():
    raise SystemExit("Model returned no output.")
print("Local model readiness and inference verified.", flush=True)
'@
    Write-Output "Checking the isolated model..."
    $probeCode | docker run --rm -i --network $network --memory 64m --memory-swap 64m --cpus 0.25 --cap-drop ALL --security-opt no-new-privileges:true --entrypoint python $helperImage -
    if ($LASTEXITCODE -ne 0) { throw "Local model readiness test failed." }

    & .\start-dashboard.ps1 -Advanced
} finally {
    if ($runtimeStarted) { docker @compose stop local-model | Out-Null }
    $env:COMPOSE_IGNORE_ORPHANS = $oldIgnore
    $env:COMPOSE_REMOVE_ORPHANS = $oldRemove
    $env:DASHBOARD_LOCAL_AI = $oldAI
}

