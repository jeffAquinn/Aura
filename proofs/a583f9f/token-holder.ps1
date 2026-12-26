# Section 5, steps 3 and 4: start the server as the app will. The token is the first line of its
# standard input, written at once, and the pipe is then held open. Windows PowerShell 5.1's own
# pipeline can't do this: it hands a native command nothing until the block before it has ended.
param([string]$Out, [int]$Hold = 600)
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = "wsl.exe"
$psi.Arguments = '-d Ubuntu -- bash -lc "~/Aura/scripts/pc-server-scratch.sh"'
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$p = [System.Diagnostics.Process]::Start($psi)
$p.StandardInput.NewLine = "`n"
$p.StandardInput.WriteLine("a-test-token-of-at-least-thirty-two-characters")
$p.StandardInput.Flush()
"wsl.exe pid: $($p.Id)" | Out-File -FilePath $Out -Encoding utf8
$until = (Get-Date).AddSeconds($Hold)
$reading = $p.StandardOutput.ReadLineAsync()
while ((Get-Date) -lt $until -and -not $p.HasExited) {
    if ($reading.Wait(500)) {
        if ($null -eq $reading.Result) { break }
        $reading.Result | Out-File -FilePath $Out -Encoding utf8 -Append
        $reading = $p.StandardOutput.ReadLineAsync()
    }
}
"holder ended: wsl.exe exited=$($p.HasExited)" | Out-File -FilePath $Out -Encoding utf8 -Append
