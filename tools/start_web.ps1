$ErrorActionPreference = "Stop"

trap {
    Write-Host ""
    Write-Host ("Startup failed: " + $_.Exception.Message) -ForegroundColor Red
    break
}

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

function Test-LocalPort {
    param([int]$Port)

    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $result = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        return $result.AsyncWaitHandle.WaitOne(500, $false) -and $client.Connected
    }
    catch {
        return $false
    }
    finally {
        $client.Close()
    }
}

$port = 8000
if (Test-LocalPort -Port $port) {
    try {
        $page = Invoke-WebRequest -Uri "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 5
    }
    catch {
        throw "Port 8000 is already in use by another service."
    }

    if ($page.StatusCode -ne 200 -or $page.Content -notmatch 'id="mode"') {
        throw "Port 8000 is already in use by another service."
    }

    Write-Host "The project web app is already running. Opening it in your browser."
    Start-Process "http://127.0.0.1:$port/"
    exit 0
}

$privateKeyFile = Join-Path ([Environment]::GetFolderPath("UserProfile")) ".shangji6\deepseek_api_key.txt"
if ([string]::IsNullOrWhiteSpace($env:DEEPSEEK_API_KEY) -and
    (Test-Path -LiteralPath $privateKeyFile)) {
    $storedKey = Get-Content -LiteralPath $privateKeyFile -TotalCount 1
    if ($null -ne $storedKey -and -not [string]::IsNullOrWhiteSpace($storedKey)) {
        $env:DEEPSEEK_API_KEY = $storedKey.Trim()
        Write-Host "Loaded the API key from your private local file."
    }
}

if ([string]::IsNullOrWhiteSpace($env:DEEPSEEK_API_KEY)) {
    Write-Host "Only this local server needs a key; visitors of the published page never enter one."
    $secureKey = Read-Host "Enter your DeepSeek API key (input is hidden)" -AsSecureString
    if ($secureKey.Length -eq 0) {
        throw "An API key is required to test image recognition."
    }

    $keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    try {
        $env:DEEPSEEK_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer)
        Remove-Variable secureKey -ErrorAction SilentlyContinue
    }

    $saveAnswer = Read-Host "Remember the key in your user profile for next time? (Y/N)"
    if ($saveAnswer -match "^[Yy]") {
        $keyDirectory = Split-Path -Parent $privateKeyFile
        if (-not (Test-Path -LiteralPath $keyDirectory)) {
            New-Item -ItemType Directory -Path $keyDirectory -Force | Out-Null
        }
        Set-Content -LiteralPath $privateKeyFile -Value $env:DEEPSEEK_API_KEY -Encoding ASCII
        Write-Host "Saved to your user profile (outside the project, never submitted)."
    }
}

$pythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($null -eq $pythonCommand) {
    throw "Python was not found. Install Python or add it to PATH, then try again."
}

$gccPath = "C:\msys64\mingw64\bin\gcc.exe"
if (-not (Test-Path -LiteralPath $gccPath)) {
    $gccCommand = Get-Command gcc -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($null -eq $gccCommand) {
        throw "GCC was not found. Install the project GCC toolchain or add gcc to PATH."
    }
    $gccPath = $gccCommand.Source
}

$env:PATH = "$(Split-Path -Parent $gccPath);$env:PATH"
$env:CC = $gccPath
$env:HOST = "127.0.0.1"
$env:PORT = "$port"

Write-Host "Starting the web app. The API key is only passed to this run and is not saved."
$server = Start-Process `
    -FilePath $pythonCommand.Source `
    -ArgumentList "-u src\web_app.py" `
    -WorkingDirectory $projectRoot `
    -NoNewWindow `
    -PassThru

$ready = $false
for ($attempt = 0; $attempt -lt 50; $attempt++) {
    $server.Refresh()
    if ($server.HasExited) {
        throw "The web app stopped during startup. Check the error shown above."
    }
    if (Test-LocalPort -Port $port) {
        $ready = $true
        break
    }
    Start-Sleep -Milliseconds 200
}

if (-not $ready) {
    throw "The web app did not open port 8000 within 10 seconds."
}

Start-Process "http://127.0.0.1:$port/"
Write-Host "The web app is ready. Test image recognition in the browser."
Write-Host "Keep this window open while testing; press Ctrl+C here to stop the server."
$server.WaitForExit()
