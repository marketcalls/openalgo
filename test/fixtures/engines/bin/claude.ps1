$a = @($args | ForEach-Object { if ($_ -eq '') { '""' } else { $_ } })
& python "$PSScriptRoot\..\fake_claude.py" @a
exit $LASTEXITCODE
