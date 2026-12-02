# Generate explicitly synthetic English test phrases with local Windows voices.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$directory = Join-Path $root 'data\audio\staged_speech'
New-Item -ItemType Directory -Force -Path $directory | Out-Null
$voice = New-Object -ComObject SAPI.SpVoice
$voices = $voice.GetVoices()
if ($voices.Count -lt 1) { throw 'No Windows speech voices are installed.' }
$cases = @(
    @{ id='distress_trapped'; text='Help me, I am trapped in here.'; label='staged_distress'; voice=0 },
    @{ id='distress_injured'; text='I am injured. Please send rescue.'; label='staged_distress'; voice=1 },
    @{ id='distress_emergency'; text='Emergency! I cannot get out.'; label='staged_distress'; voice=0 },
    @{ id='normal'; text='The team is ready. We will meet at the station.'; label='normal_speech'; voice=1 },
    @{ id='negated_help'; text='I do not need help. Everything is fine.'; label='negated_control'; voice=0 },
    @{ id='offer_help'; text='I can help you carry the equipment.'; label='non_distress_help'; voice=1 },
    @{ id='drill'; text='This is only a drill. No one is trapped.'; label='negated_control'; voice=0 }
)
$records = @()
foreach ($case in $cases) {
    $voiceIndex = [Math]::Min([int]$case.voice, $voices.Count - 1)
    $voice.Voice = $voices.Item($voiceIndex)
    $path = Join-Path $directory ($case.id + '.wav')
    $stream = New-Object -ComObject SAPI.SpFileStream
    try {
        $stream.Open($path, 3, $false)
        $voice.AudioOutputStream = $stream
        [void]$voice.Speak($case.text, 0)
    } finally { $stream.Close() }
    $records += @{file=($case.id+'.wav'); intended_text=$case.text; evaluation_label=$case.label;
                  voice=$voice.Voice.GetDescription(); provenance='Windows local text-to-speech; staged, not a real rescue call'}
}
@{ provenance='Synthetic staged English text-to-speech; evaluation labels must not be fed into inference'; samples=$records } |
    ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $directory 'annotations.json') -Encoding utf8
Write-Output ("Generated {0} synthetic voice clips." -f $records.Count)
