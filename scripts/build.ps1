# Build Verba into a standalone exe (to distribute and carry around).
#  1. Create the build venv outside OneDrive (%LOCALAPPDATA%\Verba\build-venv).
#  2. Install the dependencies and PyInstaller, and make the icons (ui\icon.ico and ui\icons\) from ui\icon.svg.
#  3. Make the splash screens, which the exe shows while it starts (one for each display scale).
#  4. Make dist\Verba.exe as verba.spec says (this one file runs on a PC without Python).
$ErrorActionPreference = "Stop"
$env:PYTHONDONTWRITEBYTECODE = "1"  # The build must not leave __pycache__ in the repository either.
$root = Split-Path $PSScriptRoot -Parent
$base = Join-Path $env:LOCALAPPDATA "Verba"
$venv = Join-Path $base "build-venv"
$work = Join-Path $base "build"
$name = "Verba"

if (-not (Test-Path "$venv\Scripts\python.exe")) {
    Write-Host "ビルド用の仮想環境を作成しています: $venv"
    py -3.12 -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Python 3.12 が見つかりません．https://www.python.org/ から入れてください．" }
}
Write-Host "パッケージを入れています..."
& "$venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
& "$venv\Scripts\python.exe" -m pip install --quiet -r "$root\requirements.txt" pyinstaller resvg-py pillow
if ($LASTEXITCODE -ne 0) { throw "パッケージのインストールに失敗しました．" }

Write-Host "アイコンを作成しています..."
& "$venv\Scripts\python.exe" "$PSScriptRoot\make_icon.py"
if ($LASTEXITCODE -ne 0) { throw "アイコンの作成に失敗しました．" }

# The version shown in the exe's properties, from its one place (VERSION in verba\config.py).
$found = Select-String -Path "$root\verba\config.py" -Pattern '^VERSION = "(\d+)\.(\d+)\.(\d+)"'
if (-not $found) { throw "verba\config.py に VERSION が見つかりません．" }
$parts = $found.Matches[0].Groups[1..3] | ForEach-Object { $_.Value }
$numbers = $parts -join ", "
$text = $parts -join "."
New-Item -ItemType Directory -Force $work | Out-Null
$versionFile = Join-Path $work "version.txt"
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($numbers, 0), prodvers=($numbers, 0)),
  kids=[
    StringFileInfo([StringTable('041104B0', [
      StringStruct('FileDescription', '$name'),
      StringStruct('ProductName', '$name'),
      StringStruct('FileVersion', '$text'),
      StringStruct('ProductVersion', '$text'),
      StringStruct('OriginalFilename', '$name.exe')])]),
    VarFileInfo([VarStruct('Translation', [0x0411, 1200])])
  ]
)
"@ | Set-Content -Encoding utf8 $versionFile

Write-Host "起動画面を作成しています..."
& "$venv\Scripts\python.exe" "$PSScriptRoot\make_splash.py" (Join-Path $work "splash")
if ($LASTEXITCODE -ne 0) { throw "起動画面の作成に失敗しました．" }

Write-Host "exe を作成しています（数分かかります）..."
# verba.spec reads version.txt and the splash screens from the work folder.
& "$venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --log-level WARN `
    --distpath "$root\dist" --workpath $work "$PSScriptRoot\verba.spec"
if ($LASTEXITCODE -ne 0) { throw "exe の作成に失敗しました．" }

Write-Host ""
Write-Host "完了しました: $root\dist\$name.exe" -ForegroundColor Green
Write-Host "この exe を USB などに入れて配布できます．記録は exe の隣の「$name Data」フォルダに保存されます．"
