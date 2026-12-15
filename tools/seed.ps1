#Requires -Version 7.3
param(
    [Parameter(Position = 0)][string]$Command,
    [string]$Distribution = 'Seed-Agent-C',
    [string]$Project
)

$PSNativeCommandArgumentPassing = 'Standard'
$bashArgs = @()
if ($PSBoundParameters.ContainsKey('Command')) {
    $bashArgs = '-c', $Command.Replace("`r`n", "`n")
}
if ($Project) {
    if (!$Project.StartsWith('/')) { throw 'Use an absolute Linux path for -Project.' }
    wsl.exe -d $Distribution --cd $Project --exec /bin/bash @bashArgs
} else {
    # A literal tilde avoids PowerShell expanding it to the Windows home.
    wsl.exe -d $Distribution --cd '~/seed-agent-c' --exec /bin/bash @bashArgs
}
exit $LASTEXITCODE
