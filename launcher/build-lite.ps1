param([Parameter(Mandatory=$true)][string]$Plugin)
$ErrorActionPreference = 'Stop'
$pluginPath = (Resolve-Path $Plugin).Path
Set-Location "$PSScriptRoot\.."
$out = Join-Path $PWD 'launcher\dist'
New-Item -ItemType Directory -Force $out | Out-Null
git -c core.autocrlf=false archive --format=zip --output="$out\lite.zip" HEAD -- .env.example docker-compose.yml clickhouse grafana portal_api postgres lite
if ($LASTEXITCODE) {throw 'archive failed'}
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /define:LITE /nologo /target:exe /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll "/resource:$out\lite.zip,project.zip" "/resource:$pluginPath,plugin.tgz" "/out:$out\SalesMonitorLite.exe" launcher\Program.cs launcher\Lite.cs
if ($LASTEXITCODE) {throw 'Build failed'}
