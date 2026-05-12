Get-ScheduledTask -TaskPath '\dutching\' | ForEach-Object {
    $rep = $_.Triggers[0].Repetition
    "$($_.TaskName): start=$($_.Triggers[0].StartBoundary)  interval=$($rep.Interval)  duration=$($rep.Duration)"
}
