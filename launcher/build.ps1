$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot\.."
$out = Join-Path $PWD 'launcher\dist'
New-Item -ItemType Directory -Force $out | Out-Null
git -c core.autocrlf=false archive --format=zip --output="$out\project.zip" HEAD -- .env.example docker-compose.yml airflow clickhouse grafana ingest_api monitoring portal_api postgres shop_emulator streaming_service
if ($LASTEXITCODE) {throw 'git -c core.autocrlf=false archive failed'}
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:exe /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll "/resource:$out\project.zip,project.zip" "/out:$out\SalesMonitor.exe" launcher\Program.cs
if ($LASTEXITCODE) {throw 'Build failed'}
