# Banc des moteurs sur le PC Windows à carte graphique (RTX 3090) : RealityScan, COLMAP CUDA,
# OpenMVS et moteur intégré, sur les mêmes salles ETH3D (scan laser comme vérité).
#
# Une fois, dans PowerShell, depuis le dossier traitement du dépôt :
#     powershell -ExecutionPolicy Bypass -File banc\banc_pc.ps1
# Options :
#     -RealityScan "D:\Epic\RealityScan\RealityScan.exe"   (sinon cherché dans Program Files)
#     -Acmmp "C:\...\acmmp\bin\ACMMP.exe"                  (artefact « acmmp-windows » de la PR,
#                                                           ou acmmp\bin de l'appli bureau ≥ 0.17.0)
#     -Moteurs "realityscan,acmmp"                          (sinon tous)
#     -Scenes "eth3d_kicker"                                (sinon les 3 salles ETH3D)
# Tout est installé dans %USERPROFILE%\vcap-banc (Python, OpenMVS, COLMAP CUDA, données ETH3D) ;
# rien n'est installé ailleurs sur la machine. Durée : plusieurs heures pour tous les moteurs.
# Résultat : %USERPROFILE%\vcap-banc\moteurs\comparaison.md (à renvoyer à Claude).
param(
    [string]$RealityScan = "",
    [string]$Acmmp = "",
    [string]$Moteurs = "integre,openmvs,openmvs_pleine,colmap,acmmp,realityscan,combine",
    [string]$Scenes = "eth3d_office,eth3d_kicker,eth3d_terrains"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Base = Join-Path $env:USERPROFILE "vcap-banc"
$Traitement = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force -Path $Base | Out-Null

# Python 3.12 + OpenMVS 2.4.0 (conda-forge, même version que l'appli bureau) par micromamba
$MM = Join-Path $Base "micromamba.exe"
if (-not (Test-Path $MM)) {
    Invoke-WebRequest -Uri "https://github.com/mamba-org/micromamba-releases/releases/download/2.4.0-0/micromamba-win-64" -OutFile $MM
}
$Env = Join-Path $Base "env"
if (-not (Test-Path (Join-Path $Env "python.exe"))) {
    $env:MAMBA_ROOT_PREFIX = Join-Path $Base "mamba"
    & $MM create -y -q -p $Env -c conda-forge "python=3.12" "openmvs=2.4.0=cpu*"
    if ($LASTEXITCODE -ne 0) { throw "micromamba : échec de l'installation" }
}
$Py = Join-Path $Env "python.exe"
& $Py -m pip install -q -r (Join-Path $Traitement "requirements.txt") scipy rtree py7zr
if ($LASTEXITCODE -ne 0) { throw "pip : échec de l'installation" }
$env:OPENMVS_BIN = Join-Path $Env "Library\bin"
$env:PATH = "$env:OPENMVS_BIN;$Env;$env:PATH"

# COLMAP CUDA officiel (même version que pycolmap, même empreinte que l'appli bureau)
$Colmap = Join-Path $Base "colmap"
$ColmapExe = Get-ChildItem -Path $Colmap -Recurse -Filter colmap.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ColmapExe) {
    $Zip = Join-Path $Base "colmap.zip"
    Invoke-WebRequest -Uri "https://github.com/colmap/colmap/releases/download/4.2.1/colmap-x64-windows-cuda.zip" -OutFile $Zip
    $H = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower()
    if ($H -ne "e9c5cbd84c2ea986d2e970a2473fc2d2e6b34a2cdcf5d3df2765c319a63af881") { throw "colmap.zip : empreinte inattendue $H" }
    Expand-Archive -Path $Zip -DestinationPath $Colmap -Force
    Remove-Item $Zip
    $ColmapExe = Get-ChildItem -Path $Colmap -Recurse -Filter colmap.exe | Select-Object -First 1
}
$env:VENUECAPTURE_COLMAP = $ColmapExe.FullName

if ($RealityScan) { $env:REALITYSCAN_EXE = $RealityScan }
if ($Acmmp) { $env:ACMMP_EXE = $Acmmp }
$env:BANC_DONNEES = Join-Path $Base "donnees"
$env:PYTHONUTF8 = "1"
$env:PYTHONUNBUFFERED = "1"

Push-Location $Traitement
try {
    & $Py banc\comparer_moteurs.py --scenes $Scenes --moteurs $Moteurs --sortie (Join-Path $Base "moteurs")
} finally {
    Pop-Location
}
Write-Host ""
Write-Host "Tableau : $(Join-Path $Base 'moteurs\comparaison.md')"
