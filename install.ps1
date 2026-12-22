# Claude Editor installer for Windows. Run in PowerShell:
#   irm https://raw.githubusercontent.com/ProdByRnV/Claude-Editor/main/install.ps1 | iex
# Running it again updates the app and keeps your footage and projects.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'      # the progress bar makes downloads very slow in Windows PowerShell
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $AppZip = 'https://github.com/ProdByRnV/Claude-Editor/archive/refs/heads/main.zip'
    $FfUrl  = 'https://files.pythonhosted.org/packages/d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl'
    $FfZipHash = 'c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7'
    $FfExeHash = '3256173f3f8bffd7df12227c68adf68025edb1832273a9530688a7bb1ed8edec'

    function Find-Python {
        $tries = @()
        if (Get-Command py -ErrorAction SilentlyContinue) { $tries += ,@('py', '-3') }
        if (Get-Command python -ErrorAction SilentlyContinue) { $tries += ,@('python') }
        foreach ($base in "$env:LOCALAPPDATA\Programs\Python", $env:ProgramFiles) {
            if ($base -and (Test-Path $base)) {
                Get-ChildItem $base -Directory -Filter 'Python3*' | Sort-Object Name -Descending | ForEach-Object {
                    $exe = Join-Path $_.FullName 'python.exe'
                    if (Test-Path $exe) { $tries += ,@($exe) }
                }
            }
        }
        foreach ($t in $tries) {
            try {
                $extra = @($t | Select-Object -Skip 1)
                $found = & $t[0] @extra -c 'import sys; print(sys.executable if sys.version_info >= (3, 10) else str())'
                if ($LASTEXITCODE -eq 0 -and $found) { return ([string]@($found)[-1]).Trim() }
            } catch { }      # the Microsoft Store placeholder for python lands here
        }
        return $null
    }

    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('claude-editor-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        $home_ = if ($env:CLAUDE_EDITOR_DIR) { $env:CLAUDE_EDITOR_DIR } else { Join-Path ([Environment]::GetFolderPath('Desktop')) 'Claude Editor' }
        $app = Join-Path $home_ 'App'
        Write-Host "`nInstalling Claude Editor in $home_"

        Write-Host '1 of 4  Python'
        $python = Find-Python
        if (-not $python) {
            if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
                throw 'Python 3.10 or newer is needed. Install it from https://www.python.org/downloads/ and run this command again.'
            }
            Write-Host '        Not found, so installing Python 3.13 for your account'
            winget install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
            $python = Find-Python
            if (-not $python) { throw 'Python could not be installed. Install it from https://www.python.org/downloads/ and run this command again.' }
        }

        Write-Host '2 of 4  The editor'
        if ($env:CLAUDE_EDITOR_FROM) { $src = $env:CLAUDE_EDITOR_FROM } else {
            Invoke-WebRequest $AppZip -OutFile "$tmp\app.zip" -UseBasicParsing
            Expand-Archive "$tmp\app.zip" "$tmp\app"
            $src = (Get-ChildItem "$tmp\app" -Directory | Select-Object -First 1).FullName
        }
        foreach ($d in 'Source', 'References', 'Output', 'App', 'App\bin') { New-Item -ItemType Directory -Force (Join-Path $home_ $d) | Out-Null }
        Copy-Item (Join-Path $src 'App\*') $app -Recurse -Force
        Copy-Item (Join-Path $src 'Start Editor.bat') $home_ -Force

        Write-Host '3 of 4  FFmpeg (39 MB download)'
        $ff = Join-Path $app 'bin\ffmpeg.exe'
        if (-not (Test-Path $ff) -or (Get-FileHash $ff -Algorithm SHA256).Hash -ne $FfExeHash) {
            Invoke-WebRequest $FfUrl -OutFile "$tmp\ffmpeg.zip" -UseBasicParsing
            if ((Get-FileHash "$tmp\ffmpeg.zip" -Algorithm SHA256).Hash -ne $FfZipHash) { throw 'The FFmpeg download was damaged. Please run this command again.' }
            Expand-Archive "$tmp\ffmpeg.zip" "$tmp\ffmpeg"
            Copy-Item (Get-ChildItem "$tmp\ffmpeg\imageio_ffmpeg\binaries" -Filter '*.exe' | Select-Object -First 1).FullName $ff -Force
        }

        Write-Host '4 of 4  Connecting to Claude'
        & $python (Join-Path $app 'connect.py')
        $connected = $LASTEXITCODE -eq 0

        Write-Host "`nDone." -ForegroundColor Green
        if ($connected) {
            Write-Host 'Quit Claude completely (right-click its icon near the clock, then Quit) and open it again.'
            Write-Host 'Then ask Claude: "Open the video editor".'
        }
        Write-Host "Open the editor any time with Start Editor in $home_"
        Write-Host 'You can chat with Claude in the panel on the right, without the Claude app open.'
        Write-Host 'If the editor was already open, close its window and start it again to get the new version.'
    } catch {
        Write-Host "`nInstall stopped: $($_.Exception.Message)" -ForegroundColor Red
        if ($env:CI) { throw }
    } finally {
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
