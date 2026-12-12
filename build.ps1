param(
    [string]$PythonExecutable = "py",
    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$pythonArgs = if ($PythonExecutable -eq "py") { "-3.12" } else { @() }
$dist = if ($Preview) { "dist\preview" } else { "dist" }
$work = if ($Preview) { "build\preview" } else { "build" }
$target = Join-Path $dist "PDF2Pic"
$originalUtf8 = $env:PYTHONUTF8

function Invoke-PdfBuildPython {
    & $PythonExecutable @pythonArgs @args
    if ($LASTEXITCODE -ne 0) {
        throw "构建步骤失败 ($LASTEXITCODE) $args"
    }
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONUTF8 = "1"
    Invoke-PdfBuildPython -c "import struct, sys; assert struct.calcsize('P') == 8 and sys.version_info[:2] == (3,12), 'Python 3.12 x64 required'; print(sys.version)"
    Invoke-PdfBuildPython -m pip install -r requirements-build.txt
    Invoke-PdfBuildPython -m unittest discover -v
    Invoke-PdfBuildPython scripts\check_forbidden_dependencies.py --source
    Invoke-PdfBuildPython -m PyInstaller --noconfirm --clean --distpath $dist --workpath $work PDF2Pic.spec
    Copy-Item LICENSE, THIRD_PARTY_NOTICES.md, README.md, docs\简明使用说明.md -Destination $target
    Copy-Item docs -Destination "$target\docs" -Recurse
    Invoke-PdfBuildPython scripts\write_dependency_manifest.py "$target\DEPENDENCIES.txt"
    Invoke-PdfBuildPython scripts\check_forbidden_dependencies.py --dist $target
    Invoke-PdfBuildPython scripts\check_release.py $target
    $selfTest = Start-Process -FilePath "$target\PDF2Pic.exe" -ArgumentList "--self-test" `
        -Wait -PassThru -WindowStyle Hidden
    if ($selfTest.ExitCode -ne 0) {
        throw "打包程序自检失败。"
    }
    Write-Host "构建完成 $PSScriptRoot\$target\PDF2Pic.exe"
}
finally {
    $env:PYTHONUTF8 = $originalUtf8
    Pop-Location
}
