# Sous Windows, PowerShell 5.1 ou plus. Le script Python analyse les options.
$ErrorActionPreference = 'Stop'
$arguments = @($args)
$bootstrap = ($arguments -contains '--with-prerequisites') -and
             -not ($arguments -match '^(plan|status|doctor|stop|uninstall|--help|-h)$')
Push-Location $PSScriptRoot
try {
    function Find-LocalLegalPython {
        foreach ($candidate in @('py.exe', 'python.exe', 'python3.exe')) {
            $command = Get-Command $candidate -ErrorAction SilentlyContinue
            if ($null -eq $command) { continue }
            if ($command.Source -like '*\WindowsApps\python*.exe') { continue }
            $params = @()
            if ($candidate -eq 'py.exe') { $params += '-3' }
            & $command.Source @params -c 'import sys; sys.exit(sys.version_info < (3, 9))'
            if ($LASTEXITCODE -eq 0) { return $command.Source }
        }
    }
    function Install-LocalLegalPackage([string]$id) {
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'Installez App Installer (winget) ou installez Python 3.9+ et Docker Desktop manuellement.'
        }
        & winget.exe install --exact --id $id --source winget
        if ($LASTEXITCODE -ne 0) { throw "Installation de $id interrompue. Redemarrez si demande, puis relancez la commande." }
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                    [Environment]::GetEnvironmentVariable('Path', 'User')
    }
    if ($bootstrap) {
        if (-not (Find-LocalLegalPython)) { Install-LocalLegalPackage 'Python.Python.3.14' }
        if (-not (Get-Command docker.exe -ErrorAction SilentlyContinue)) {
            Install-LocalLegalPackage 'Docker.DockerDesktop'
        }
    }
    $python = Find-LocalLegalPython
    if (-not $python) {
        throw 'Installez Python 3.9+ ou relancez avec --with-prerequisites. Apres installation, rouvrez PowerShell.'
    }
    $params = @()
    if ((Split-Path $python -Leaf) -eq 'py.exe') { $params += '-3' }
    $env:PYTHONUTF8 = '1'
    & $python @params -B deploy/manage.py @arguments
    exit $LASTEXITCODE
}
finally { Pop-Location }
