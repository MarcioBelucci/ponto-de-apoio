$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $output = Join-Path $PSScriptRoot 'dist'
    $package = Join-Path $output 'Ponto de Apoio'

    & $python -m PyInstaller --noconfirm --onedir --name 'Ponto de Apoio' `
        --add-data "$PSScriptRoot\templates:templates" --add-data "$PSScriptRoot\static:static" `
        --distpath $output --workpath "$output\build" --specpath $output iniciar.py
    if ($LASTEXITCODE -ne 0) {
        throw 'Falha ao gerar o executavel com o PyInstaller.'
    }

    Copy-Item -Path 'distribuicao\*' -Destination $package
    Copy-Item -LiteralPath 'extensao-whatsapp' -Destination $package -Recurse -Force
    $archive = Join-Path $output 'Ponto-de-Apoio-MLP-Windows.zip'
    & $python -m zipfile -c $archive $package
    if ($LASTEXITCODE -ne 0) {
        throw 'Falha ao compactar a pasta do aplicativo.'
    }
    Write-Output $archive
}
finally {
    Pop-Location
}
