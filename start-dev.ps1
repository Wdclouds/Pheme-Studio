<#
.SYNOPSIS
  Pheme-Studio 本地一键启动。

.DESCRIPTION
  同时启动后端（uvicorn，127.0.0.1:8000）与前端（Vite，localhost:5173），
  第一次跑时会提示安装缺失的依赖。

  前置：Python 3.12 与 Node.js 18+。脚本不替你装 Python / Node 本身，
  只装项目级的 .venv 和 node_modules。

.PARAMETER SkipInstall
  跳过依赖检测与安装，直接启动（依赖已经装好时用这个最快）。

.PARAMETER BackendOnly
  只启动后端。

.PARAMETER FrontendOnly
  只启动前端。

.EXAMPLE
  .\start-dev.ps1
  .\start-dev.ps1 -SkipInstall
  .\start-dev.ps1 -BackendOnly
#>

[CmdletBinding()]
param(
  [switch]$SkipInstall,
  [switch]$BackendOnly,
  [switch]$FrontendOnly
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$BackendDir = Join-Path $Root 'backend'
$FrontendDir = Join-Path $Root 'frontend'
$VenvPython = Join-Path $BackendDir '.venv\Scripts\python.exe'
$BackendUrl = 'http://127.0.0.1:8000'
$FrontendUrl = 'http://localhost:5173'

# ---------- 输出小工具 ----------
function Write-Step  { param($m) Write-Host "`n==> $m" -ForegroundColor Cyan }
function Write-Ok    { param($m) Write-Host "    [OK] $m" -ForegroundColor Green }
function Write-Warn2 { param($m) Write-Host "    [!]  $m" -ForegroundColor Yellow }
function Write-Err   { param($m) Write-Host "    [X]  $m" -ForegroundColor Red }

function Get-PortOwner {
  param([int]$Port)
  # 用 netstat 而不是 Get-NetTCPConnection：后者在部分精简版 Windows 上不可用
  $line = netstat -ano | Select-String -Pattern ":$Port\s+.*LISTENING" | Select-Object -First 1
  if ($line) {
    $parts = ($line.ToString().Trim() -split '\s+')
    return [int]$parts[-1]
  }
  return 0
}

function Test-UrlUp {
  param([string]$Url, [int]$TimeoutSec = 2)
  try {
    $null = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
    return $true
  } catch {
    return $false
  }
}

Write-Host ''
Write-Host '  Pheme-Studio · 菲墨工坊' -ForegroundColor White
Write-Host '  One-Person Newsroom — 本地开发启动器' -ForegroundColor DarkGray
Write-Host ('  ' + ('─' * 52)) -ForegroundColor DarkGray

# ---------- 1. 环境检测 ----------
Write-Step '检查运行环境'

$pythonOk = $false
if (Test-Path $VenvPython) {
  $pyVer = & $VenvPython --version 2>&1
  Write-Ok "后端虚拟环境已就绪（$pyVer）"
  $pythonOk = $true
} else {
  Write-Warn2 '未找到 backend\.venv'
}

$nodeOk = $false
try {
  $nodeVer = & node --version 2>&1
  Write-Ok "Node.js $nodeVer"
  $nodeOk = $true
} catch {
  Write-Err '未找到 Node.js，请先安装 Node.js 18 或更高版本：https://nodejs.org/'
}

if (-not $nodeOk) {
  Write-Host ''
  Write-Host '  没有 Node.js 无法启动前端。' -ForegroundColor Red
  exit 1
}

# ---------- 2. 依赖安装 ----------
if (-not $SkipInstall) {
  if (-not $pythonOk -and -not $FrontendOnly) {
    Write-Step '创建后端虚拟环境并安装依赖'
    Write-Host '    这一步第一次会比较慢（要下载 fastapi / openai / edge-tts 等）。' -ForegroundColor DarkGray

    # ---- 选一个可用的 Python ----
    # 优先级：py -3.12（Windows 官方启动器，能精确挑版本）
    #      → py -3.11 → py -3
    #      → python / python3（PATH 上的，接受 3.11+）
    # 每一级都用该解释器自己报的版本号校验，而不是看命令存不存在 ——
    # Windows 上 `python` 常年指向 Microsoft Store 的占位存根，`Get-Command`
    # 找得到它，但执行会弹商店页面。
    $minMajor = 3
    $minMinor = 11
    $chosen = $null          # @{ Exe=...; Args=@(...); Version="3.12.13" }
    $tried = @()

    function Test-PythonCandidate {
      param([string]$Exe, [string[]]$PreArgs)
      try {
        $out = & $Exe @PreArgs -c "import sys;print('%d.%d.%d'%sys.version_info[:3]);print(sys.executable)" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $verLine = ($out | Select-Object -First 1).ToString().Trim()
        if ($verLine -notmatch '^(\d+)\.(\d+)\.(\d+)$') { return $null }
        $major = [int]$Matches[1]; $minor = [int]$Matches[2]
        if ($major -ne $minMajor -or $minor -lt $minMinor) {
          return @{ Version = $verLine; TooOld = $true }
        }
        $exePath = ($out | Select-Object -Last 1).ToString().Trim()
        return @{ Version = $verLine; TooOld = $false; RealPath = $exePath }
      } catch {
        return $null
      }
    }

    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
      $candidates += , @{ Exe = 'py'; PreArgs = @('-3.12') }
      $candidates += , @{ Exe = 'py'; PreArgs = @('-3.11') }
      $candidates += , @{ Exe = 'py'; PreArgs = @('-3') }
    }
    foreach ($p in @('python', 'python3')) {
      if (Get-Command $p -ErrorAction SilentlyContinue) {
        $candidates += , @{ Exe = $p; PreArgs = @() }
      }
    }

    foreach ($cand in $candidates) {
      $label = if ($cand.PreArgs.Count -gt 0) { "$($cand.Exe) $($cand.PreArgs -join ' ')" } else { $cand.Exe }
      $res = Test-PythonCandidate -Exe $cand.Exe -PreArgs $cand.PreArgs
      if ($null -eq $res) {
        $tried += "$label（不可用）"
        continue
      }
      if ($res.TooOld) {
        $tried += "$label（Python $($res.Version)，版本过低）"
        continue
      }
      $chosen = @{ Exe = $cand.Exe; PreArgs = $cand.PreArgs; Version = $res.Version; RealPath = $res.RealPath }
      break
    }

    if (-not $chosen) {
      Write-Err '未找到可用的 Python（需要 3.11 或更高版本）。'
      Write-Host ''
      Write-Host '  已尝试：' -ForegroundColor DarkGray
      if ($tried.Count -gt 0) {
        foreach ($t in $tried) { Write-Host "    - $t" -ForegroundColor DarkGray }
      } else {
        Write-Host '    - PATH 上没有找到 py / python / python3' -ForegroundColor DarkGray
      }
      Write-Host ''
      Write-Host '  请安装 Python 3.11 或 3.12，安装时勾选「Add python.exe to PATH」：' -ForegroundColor Yellow
      Write-Host '    https://www.python.org/downloads/' -ForegroundColor Yellow
      Write-Host '  装好后重开一个终端再运行本脚本。' -ForegroundColor DarkGray
      exit 1
    }

    Write-Ok "使用 Python $($chosen.Version)（$($chosen.RealPath)）"

    & $chosen.Exe @($chosen.PreArgs + @('-m', 'venv', (Join-Path $BackendDir '.venv')))
    if (-not (Test-Path $VenvPython)) {
      Write-Err "用 Python $($chosen.Version) 创建虚拟环境失败。"
      Write-Host '  常见原因：' -ForegroundColor DarkGray
      Write-Host '    - Python 安装时缺少 venv 模块（Linux 上常见，Windows 官方安装包自带）' -ForegroundColor DarkGray
      Write-Host "    - backend\.venv 目录被占用或没有写权限" -ForegroundColor DarkGray
      Write-Host '  可手动执行下面这行看完整报错：' -ForegroundColor DarkGray
      Write-Host "    $($chosen.Exe) $($chosen.PreArgs -join ' ') -m venv `"$(Join-Path $BackendDir '.venv')`"" -ForegroundColor DarkGray
      exit 1
    }

    & $VenvPython -m pip install --upgrade pip --quiet
    & $VenvPython -m pip install -r (Join-Path $BackendDir 'requirements.txt')
    if ($LASTEXITCODE -ne 0) {
      Write-Err 'Python 依赖安装失败，请查看上面的 pip 输出。'
      exit 1
    }
    Write-Ok '后端依赖安装完成'
  }

  $nm = Join-Path $FrontendDir 'node_modules'
  if (-not (Test-Path $nm) -and -not $BackendOnly) {
    Write-Step '安装前端依赖'
    Write-Host '    使用 npm ci（有 lockfile 时更可复现）。' -ForegroundColor DarkGray
    Push-Location $FrontendDir
    try {
      if (Test-Path (Join-Path $FrontendDir 'package-lock.json')) {
        & npm ci
      } else {
        & npm install
      }
      if ($LASTEXITCODE -ne 0) {
        Write-Err '前端依赖安装失败，请查看上面的 npm 输出。'
        exit 1
      }
      Write-Ok '前端依赖安装完成'
    } finally {
      Pop-Location
    }
  } elseif (Test-Path $nm) {
    Write-Ok '前端依赖已就绪（node_modules 存在）'
  }
}

# ---------- 3. 端口占用 ----------
# 已经有一个健康的后端在跑就复用它，不重复启动 —— 团队里常见的情况是
# 有人先手动起过服务，脚本不该因为抢端口而失败。
Write-Step '检查端口'

$SkipBackendStart = $false
$SkipFrontendStart = $false

if (-not $FrontendOnly) {
  $owner = Get-PortOwner 8000
  if ($owner -ne 0) {
    if (Test-UrlUp "$BackendUrl/api/health") {
      Write-Warn2 "8000 端口已有后端在跑且健康检查通过（PID $owner）——复用它，不重复启动。"
      $SkipBackendStart = $true
    } else {
      Write-Err "8000 端口被 PID $owner 占用，但 /api/health 不通。请先结束该进程，或改后端端口。"
      exit 1
    }
  }
}

if (-not $BackendOnly) {
  $owner = Get-PortOwner 5173
  if ($owner -ne 0) {
    if (Test-UrlUp $FrontendUrl) {
      Write-Warn2 "5173 端口已有前端在跑（PID $owner）——复用它，不重复启动。"
      $SkipFrontendStart = $true
    } else {
      # 端口被占但页面打不开：Vite 会因 strictPort 直接退出，先把原因说清楚
      Write-Err "5173 端口被 PID $owner 占用，但页面打不开。请先结束该进程再运行本脚本。"
      exit 1
    }
  }
}

# ---------- 3.5 后端网络：国内模型端点直连 ----------
# 背景：Windows 上 Python 的 urllib 会读注册表里的系统代理
#（HKCU\...\Internet Settings 的 ProxyEnable / ProxyServer）。
# 而一旦环境里出现 NO_PROXY，urllib 就**只认环境变量、不再读注册表** ——
# 也就是说只设 NO_PROXY 会把系统代理整个丢掉，海外 OpenAI 端点也会变直连。
# 所以这里两件事一起做：
#   1) 环境里没有 HTTP(S)_PROXY 时，把注册表里的系统代理补进来（海外端点继续走它）；
#   2) 设 NO_PROXY，让国内模型端点绕过代理直连。
# 只改本脚本进程的环境变量，Start-Process 起的后端窗口会继承它。
$NoProxyHosts = '127.0.0.1,localhost,api.deepseek.com,ark.cn-beijing.volces.com,api.siliconflow.cn,dashscope.aliyuncs.com,open.bigmodel.cn'

Write-Step '配置后端网络（国内模型端点直连）'

$systemProxy = ''
try {
  $inetKey = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction Stop
  if ($inetKey.ProxyEnable -eq 1 -and $inetKey.ProxyServer) {
    $systemProxy = [string]$inetKey.ProxyServer
  }
} catch {
  # 读不到注册表就当作没有系统代理，不阻断启动
}

# ProxyServer 也可能是 "http=127.0.0.1:7897;https=..." 这种按协议分开写的形式
if ($systemProxy -match '=') {
  foreach ($part in ($systemProxy -split ';')) {
    if ($part -match '^\s*https?\s*=\s*(.+)$') { $systemProxy = $Matches[1].Trim(); break }
  }
}
if ($systemProxy -and $systemProxy -notmatch '^[a-zA-Z][a-zA-Z0-9+.-]*://') {
  $systemProxy = "http://$systemProxy"
}

if ($env:HTTPS_PROXY -or $env:HTTP_PROXY) {
  $shownProxy = if ($env:HTTPS_PROXY) { $env:HTTPS_PROXY } else { $env:HTTP_PROXY }
  Write-Ok "沿用环境里已有的代理：$shownProxy"
} elseif ($systemProxy) {
  $env:HTTPS_PROXY = $systemProxy
  $env:HTTP_PROXY = $systemProxy
  $env:https_proxy = $systemProxy
  $env:http_proxy = $systemProxy
  Write-Ok "已接管系统代理：$systemProxy（海外端点继续走它）"
} else {
  Write-Warn2 '未检测到系统代理，后端将全部直连'
}

$env:NO_PROXY = $NoProxyHosts
$env:no_proxy = $NoProxyHosts
Write-Ok '国内模型端点已设为直连（NO_PROXY）：DeepSeek / 火山方舟 / 硅基流动 / 通义 / 智谱'

# ---------- 4. 启动 ----------
$started = @()

if (-not $FrontendOnly -and -not $SkipBackendStart) {
  Write-Step '启动后端（uvicorn, 127.0.0.1:8000）'
  # 独立窗口：日志和前端分开看，关掉窗口就停服务
  $backendCmd = "`$host.UI.RawUI.WindowTitle = 'Pheme-Studio · backend'; " +
                "Set-Location '$BackendDir'; " +
                "& '$VenvPython' -m uvicorn main:app --host 127.0.0.1 --port 8000"
  Start-Process -FilePath 'powershell' -ArgumentList @('-NoExit', '-NoProfile', '-Command', $backendCmd) | Out-Null
  $started += 'backend'
}

if (-not $BackendOnly -and -not $SkipFrontendStart) {
  Write-Step '启动前端（Vite, localhost:5173）'
  $frontendCmd = "`$host.UI.RawUI.WindowTitle = 'Pheme-Studio · frontend'; " +
                 "Set-Location '$FrontendDir'; " +
                 "npm run dev"
  Start-Process -FilePath 'powershell' -ArgumentList @('-NoExit', '-NoProfile', '-Command', $frontendCmd) | Out-Null
  $started += 'frontend'
}

# ---------- 5. 等待并打印地址 ----------
if ($started.Count -gt 0) {
  Write-Step '等待服务就绪'
  if ($started -contains 'backend') {
    $deadline = (Get-Date).AddSeconds(40)
    while ((Get-Date) -lt $deadline) {
      if (Test-UrlUp "$BackendUrl/api/health") { break }
      Start-Sleep -Milliseconds 500
    }
  }
  if ($started -contains 'frontend') {
    $deadline = (Get-Date).AddSeconds(40)
    while ((Get-Date) -lt $deadline) {
      if (Test-UrlUp $FrontendUrl) { break }
      Start-Sleep -Milliseconds 500
    }
  }
}

$backendUp = Test-UrlUp "$BackendUrl/api/health"
$frontendUp = Test-UrlUp $FrontendUrl

Write-Host ''
Write-Host ('  ' + ('─' * 52)) -ForegroundColor DarkGray
if ($backendUp) {
  Write-Host "  后端健康检查  $BackendUrl/api/health" -ForegroundColor Green
} else {
  Write-Host "  后端未就绪    $BackendUrl/api/health" -ForegroundColor Yellow
  Write-Host '                看那个标题为 "Pheme-Studio · backend" 的窗口里的报错' -ForegroundColor DarkGray
}
if ($frontendUp) {
  Write-Host "  前端界面      $FrontendUrl" -ForegroundColor Green
} else {
  Write-Host "  前端未就绪    $FrontendUrl" -ForegroundColor Yellow
  Write-Host '                看那个标题为 "Pheme-Studio · frontend" 的窗口里的报错' -ForegroundColor DarkGray
}
Write-Host ('  ' + ('─' * 52)) -ForegroundColor DarkGray
Write-Host '  关闭对应窗口即可停止服务。' -ForegroundColor DarkGray
Write-Host '  没有 API Key 也能用：顶部 Demo 模式默认开启。' -ForegroundColor DarkGray
Write-Host ''

if ($frontendUp) {
  try { Start-Process $FrontendUrl } catch { Write-Warn2 '没能自动打开浏览器，请手动访问上面的地址。' }
}
