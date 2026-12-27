# Guided setup. Safe to run again: it skips whatever is already done.
$Api = 'http://127.0.0.1:8080'
Set-Location $PSScriptRoot
$SettingsPath = Join-Path $PSScriptRoot 'settings.env'
if (-not (Test-Path $SettingsPath)) { Copy-Item (Join-Path $PSScriptRoot 'settings.example.env') $SettingsPath }
$Settings = [IO.File]::ReadAllText($SettingsPath)  # UTF-8
$Group = [regex]::Match($Settings, '(?m)^GROUP_NAME=([^\r\n]*)').Groups[1].Value.Trim()

function Stop-Setup($Text) { Write-Host "`n$Text" -ForegroundColor Yellow; exit 1 }
function Step($Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }
function Invoke-Signal($Method, $Path, $Body) {
    $request = @{ Method = $Method; Uri = "$Api$Path"; ContentType = 'application/json; charset=utf-8'; TimeoutSec = 90 }
    if ($Body) { $request.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Compress)) }
    Invoke-RestMethod @request -ErrorAction Stop
}
function Get-Problem($Err) {
    if ($Err.ErrorDetails.Message) { $Err.ErrorDetails.Message } else { $Err.Exception.Message }
}
function Format-Number($Text) {
    # Returns +<country code><number>, or nothing if it does not look like a phone number.
    # [^0-9] also drops the invisible characters that come along when a number is pasted.
    $digits = $Text -replace '[^0-9]', ''
    if ($Text -match '\+') { $result = "+$digits" }
    elseif ($digits.Length -eq 10) { $result = "+1$digits" }
    elseif ($digits.Length -eq 11 -and $digits[0] -eq '1') { $result = "+$digits" }
    else { return }
    if ($result -match '^\+[1-9][0-9]{6,14}$' -and ($result -notmatch '^\+1' -or $result.Length -eq 12)) { $result }
}
function Save-Setting($Key, $Value) {
    $line = "$Key=$Value".Replace('$', '$$')
    $script:Settings = [regex]::Replace($script:Settings, "(?m)^$Key=[^\r\n]*", $line)
    [IO.File]::WriteAllText($SettingsPath, $script:Settings)  # UTF-8 without a byte-order mark
}
function Read-YesNo($Question) {
    while ($true) {
        $reply = Read-Host "$Question [yes/no]"
        if ($reply -match '^\s*y(es)?\s*$') { return $true }
        if ($reply -match '^\s*no?\s*$') { return $false }
    }
}
function Get-Groups {
    @(Invoke-Signal GET "/v1/groups/$Number" | ForEach-Object { $_ } | Where-Object { $_.id })
}
function Read-Person($Question) {
    # A phone number or Signal username (like riker.42), or nothing when left blank.
    while ($true) {
        $typed = "$(Read-Host $Question)".Trim()
        if (-not $typed) { return }
        if ($typed -match '^@?([A-Za-z_][A-Za-z0-9_]{2,31}\.[0-9]{2,9})$') { return $Matches[1] }
        $phone = Format-Number $typed
        if ($phone) { return $phone }
        Write-Host 'Enter a full phone number, or a Signal username with its number, like riker.42' -ForegroundColor Yellow
    }
}
function Send-Invites($GroupId, $People) {
    foreach ($person in $People) {
        try {
            [void](Invoke-Signal POST "/v1/groups/$Number/$GroupId/members" @{ members = @($person) })
            Write-Host "Invited $person" -ForegroundColor Green
        } catch {
            Write-Host "Could not invite ${person}: $(Get-Problem $_)" -ForegroundColor Yellow
        }
    }
}
function Read-People {
    $people = @()
    while ($true) {
        $person = Read-Person 'Person to invite [press Enter when done]'
        if (-not $person) { break }
        if ($people -notcontains $person) { $people += $person }
    }
    if ($people.Count -and -not (Read-YesNo "Invite $($people -join ', ')?")) { $people = @() }
    $people
}
function Get-AccountNumbers {
    # Newer versions list {number, aci} objects; older ones list plain numbers.
    Invoke-Signal GET '/v1/accounts' | ForEach-Object { $_ } | ForEach-Object {
        if ($_ -is [string]) { $_ } else { $_.number }
    }
}
function Wait-Signal {
    foreach ($i in 1..45) {
        try { [void]@(Get-AccountNumbers); return } catch { Start-Sleep 2 }
    }
    Stop-Setup 'The Signal connection did not start. Run: docker compose logs signal'
}
function Test-SavedRegistration {
    # Signal's own saved account file says whether registration was finished.
    foreach ($file in @(Get-ChildItem 'signal-data/data' -File -ErrorAction SilentlyContinue)) {
        try { $saved = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json } catch { continue }
        if ($saved.number -eq $Number -and $saved.registered -eq $true) { return $true }
    }
    $false
}
function Test-Registered {
    if (@(Get-AccountNumbers) -contains $Number) { return $true }
    if (-not (Test-SavedRegistration)) { return $false }
    # Registered, but not loaded: restart the connection and give it time.
    Write-Host 'This number is registered. Waiting for Signal to load it...'
    docker compose restart signal | Out-Host
    Wait-Signal
    foreach ($i in 1..15) {
        if (@(Get-AccountNumbers) -contains $Number) { return $true }
        Start-Sleep 2
    }
    Stop-Setup "$Number is registered, but Signal could not load it. Run: docker compose logs signal"
}

Step "The bot's phone number"
Write-Host 'Use a number that is not already on Signal. Outside the US and Canada, start with + and the country code.'
while ($true) {
    $Number = Format-Number (Read-Host 'Phone number')
    if ($Number) { break }
    Write-Host 'That does not look like a full phone number. Example: (617) 555-0123 or +44 7700 900123' -ForegroundColor Yellow
}
Save-Setting 'BOT_NUMBER' $Number
Write-Host "Using $Number"

Step 'Checking virtualization'
$hypervisor = (Get-CimInstance Win32_ComputerSystem).HypervisorPresent
$firmware = (Get-CimInstance Win32_Processor | Select-Object -First 1).VirtualizationFirmwareEnabled
if (-not $hypervisor -and -not $firmware) {
    Stop-Setup "Virtualization is turned off in this PC's BIOS/UEFI, and Docker cannot run without it. Nothing was installed. Turn on Intel VT-x (Intel) or SVM Mode (AMD) there, then run this setup again."
}
Write-Host 'Virtualization is available.'

Step '1. Docker Desktop'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    $env:Path += ";$env:ProgramFiles\Docker\Docker\resources\bin"
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host 'Installing with winget. Approve the Windows prompt when it appears.'
    winget install -e --id Docker.DockerDesktop
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'winget did not finish the install. Copy the message shown here into the chat.' }
    Stop-Setup 'Docker Desktop is installed. Restart the PC if asked, open Docker Desktop, wait until its engine is running, then run this setup again.'
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Docker is installed but not running. Open Docker Desktop, wait until its engine is running, then run this setup again.' }
Write-Host 'Docker is running.'

Step '2. Signal connection'
docker compose up -d signal
if ($LASTEXITCODE -ne 0) { Stop-Setup 'Could not start the Signal connection. Copy the message shown here into the chat.' }
Wait-Signal

Step "3. Signal account for $Number"
if (Test-Registered) {
    Write-Host 'Already registered, so there is no captcha or code this time.' -ForegroundColor Green
} else {
    Write-Host "This registers $Number as a new Signal account."
    Write-Host 'If the number is already used for Signal on a phone, that phone will be signed out.' -ForegroundColor Yellow
    if ((Read-Host 'Type yes to continue') -ne 'yes') { Stop-Setup 'Stopped. Nothing was registered.' }
    Write-Host "`nA browser page will open. Solve the captcha, then right-click 'Open Signal' and copy the link."
    Start-Process 'https://signalcaptchas.org/registration/generate.html'
    [void](Read-Host 'Press Enter once the link is copied')
    $captcha = ("$(Get-Clipboard -Raw)".Trim()) -replace '^signalcaptcha://', ''
    if ($captcha -notmatch '^signal-') { Stop-Setup 'That was not a Signal captcha link. Run this setup again and copy the Open Signal link.' }
    $voice = (Read-Host 'Get the code by text or call? Type text or call') -eq 'call'
    $done = $false
    try { [void](Invoke-Signal POST "/v1/register/$Number" @{ captcha = $captcha; use_voice = $voice }) }
    catch {
        $problem = Get-Problem $_
        if ($problem -notmatch 'already registered') { Stop-Setup "Signal refused: $problem" }
        $done = $true
    }
    # Signal can also restore an earlier registration without sending any code.
    if (-not $done) { $done = @(Get-AccountNumbers) -contains $Number }
    if ($done) {
        Write-Host 'Signal already has this number registered, so no code is needed.' -ForegroundColor Green
    } else {
        while (-not ($code = "$(Read-Host 'Enter the code Signal sent')" -replace '[^0-9]', '')) { }
        try { [void](Invoke-Signal POST "/v1/register/$Number/verify/$code") }
        catch {
            $problem = Get-Problem $_
            if ($problem -notmatch 'already registered') { Stop-Setup "The code was not accepted: $problem" }
        }
    }
    docker compose restart signal
    Wait-Signal
    foreach ($i in 1..15) { if (@(Get-AccountNumbers) -contains $Number) { break }; Start-Sleep 2 }
    try { [void](Invoke-Signal PUT "/v1/profiles/$Number" @{ name = 'Trivia Computer' }) }
    catch { Write-Host "Could not set the bot's name yet: $(Get-Problem $_)" -ForegroundColor Yellow }
    Write-Host 'Registered.' -ForegroundColor Green
}

Step '4. Signal group'
$owner = $null
$current = Get-Groups | Where-Object { $_.id -eq $Group -or $_.name -eq $Group } | Select-Object -First 1
if ($current) {
    Write-Host "The bot is already in $($current.name)."
    if (Read-YesNo 'Invite more people?') { Send-Invites $current.id @(Read-People) }
} else {
    while (($choice = "$(Read-Host 'Create a new group, or use one you already have? Type new or existing')".Trim()) -notin 'new', 'existing') { }
    $suggested = if ($Group -and $Group -notlike 'group.*') { $Group } else { 'Star Trek Trivia' }
    $name = "$(Read-Host "Group name [press Enter for $suggested]")".Trim()
    if (-not $name) { $name = $suggested }
    if ($choice -eq 'new') {
        Write-Host 'Invite people by phone number, or by Signal username (like riker.42).'
        while (-not ($owner = Read-Person 'Your own number or username')) { }
        $people = @(Read-People)
        $link = if (Read-YesNo 'Also make a join link? Anyone who has the link can join') { 'enabled' } else { 'disabled' }
        try {
            $groupId = (Invoke-Signal POST "/v1/groups/$Number" @{
                name = $name; members = @(); group_link = $link; description = 'Daily Star Trek trivia. Send !help for the rules.'
            }).id
        } catch { Stop-Setup "Could not create the group: $(Get-Problem $_)" }
        if (-not $groupId) { Stop-Setup 'Signal did not confirm the new group. Check your phone, then run this setup again.' }
        Save-Setting 'GROUP_NAME' $groupId  # the id keeps working if someone renames the group
        Write-Host "Created $name" -ForegroundColor Green
        Send-Invites $groupId (@($owner) + @($people | Where-Object { $_ -ne $owner }))
        if ($link -eq 'enabled') {
            $url = (Get-Groups | Where-Object { $_.id -eq $groupId }).invite_link
            if ($url) { Write-Host "Join link: $url" }
        }
    } else {
        Save-Setting 'GROUP_NAME' $name
        Write-Host "On your phone, add $Number to the group named exactly: $name"
        [void](Read-Host 'Press Enter when done')
    }
}

Step '5. Start the bot'
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Stop-Setup 'The bot did not start. Copy the message shown here into the chat.' }
if ($owner) {
    # Done after the bot starts, because Signal only reports who has joined while it is connected.
    Write-Host "`nOn your phone, open Signal and accept the group invitation. It may be under message requests."
    [void](Read-Host 'Press Enter once you have joined')
    Start-Sleep 5
    try {
        [void](Invoke-Signal POST "/v1/groups/$Number/$groupId/admins" @{ admins = @($owner) })
        Write-Host 'You are now a group admin.' -ForegroundColor Green
    } catch {
        Write-Host "Could not make you an admin: $(Get-Problem $_). The game still works without it." -ForegroundColor Yellow
    }
}
Write-Host "`nThe bot is running. Look for 'Playing in group' below. You can close this window; the bot keeps going." -ForegroundColor Green
docker compose logs -f bot
