# Runs in the in-box Windows PowerShell, so a contributor needs no extra Python
# package. The source and the executable come through the environment: the source is
# far past the command-line length limit. Get-Process -Name matches the image name
# exactly, so "Photoshop Elements" or a crash handler does not pass for Photoshop.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$source = [IO.File]::ReadAllText($env:PSD_TOOLS_JSX, [Text.Encoding]::UTF8)
if (-not (Get-Process -Name Photoshop -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $env:PSD_TOOLS_PHOTOSHOP
}
$app = $null
for ($i = 0; $i -lt 90 -and -not $app; $i++) {
    try { $app = New-Object -ComObject Photoshop.Application }
    catch { Start-Sleep -Seconds 2 }
}
if (-not $app) { throw 'Photoshop did not register its COM server in 180s' }
[Console]::Out.Write($app.DoJavaScript($source))
