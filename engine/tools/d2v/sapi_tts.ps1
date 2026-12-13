# Offline preview voice (Windows SAPI). Writes a WAV of the text file's contents.
param(
  [Parameter(Mandatory = $true)][string]$TextFile,
  [Parameter(Mandatory = $true)][string]$Out,
  [string]$Lang = "en",
  [string]$Voice = ""
)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = $s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo }
$pick = $null
if ($Voice) { $pick = $voices | Where-Object { $_.Name -like "*$Voice*" } | Select-Object -First 1 }
if (-not $pick) { $pick = $voices | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq $Lang } | Select-Object -First 1 }
if (-not $pick) {
  $pick = $voices | Select-Object -First 1
  Write-Output "no '$Lang' voice installed; using $($pick.Name) ($($pick.Culture)) as a timing placeholder"
} else {
  Write-Output "voice: $($pick.Name) ($($pick.Culture))"
}
$s.SelectVoice($pick.Name)
$s.Rate = 1
$s.SetOutputToWaveFile($Out)
$s.Speak([IO.File]::ReadAllText($TextFile, [Text.Encoding]::UTF8))
$s.Dispose()
