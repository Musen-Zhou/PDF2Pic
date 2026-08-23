$ErrorActionPreference = "Stop"

$python = Get-Command py -ErrorAction SilentlyContinue
if (-not $python) {
    throw "需要安装 64 位 Python 3.12 和 Python Launcher。"
}

& py -3.12 -c "import struct, sys; assert struct.calcsize('P') == 8; print(sys.version)"
& py -3.12 -m pip install -r requirements-build.txt
& py -3.12 -m unittest discover -v
& py -3.12 scripts\check_forbidden_dependencies.py --source
& py -3.12 -m PyInstaller --noconfirm --clean PDF2Pic.spec
Copy-Item LICENSE, THIRD_PARTY_NOTICES.md, README.md, docs\简明使用说明.md `
    -Destination dist\PDF2Pic
& py -3.12 scripts\write_dependency_manifest.py dist\PDF2Pic\DEPENDENCIES.txt
& py -3.12 scripts\check_forbidden_dependencies.py --dist dist\PDF2Pic
& py -3.12 scripts\check_release.py dist\PDF2Pic
$selfTest = Start-Process `
    -FilePath .\dist\PDF2Pic\PDF2Pic.exe `
    -ArgumentList "--self-test" `
    -Wait `
    -PassThru `
    -NoNewWindow
if ($selfTest.ExitCode -ne 0) {
    throw "打包程序自检失败。"
}

Write-Host "构建完成：$PSScriptRoot\dist\PDF2Pic\PDF2Pic.exe"
