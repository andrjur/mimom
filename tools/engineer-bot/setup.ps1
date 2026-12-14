$ErrorActionPreference = 'Stop'
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Write-Host 'Setup @engineer_sys_bot. Token input is hidden. It is not saved to local files.'
$secret = Read-Host 'Telegram bot token from BotFather' -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
if ($token -notmatch '^\d+:[A-Za-z0-9_-]{20,}$') { throw 'Invalid token format. Nothing sent.' }
$cfg = @{token=$token}
$choice=Read-Host 'Configure an OpenAI-compatible AI provider now? y/N'
if ($choice -eq 'y') {
    $cfg.aiEndpoint=Read-Host 'Full HTTPS chat completions endpoint'
    $cfg.aiModel=Read-Host 'Exact model id'
    $aiSecret=Read-Host 'AI API key (hidden)' -AsSecureString
    $aiPtr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($aiSecret)
    try {$cfg.aiKey=[Runtime.InteropServices.Marshal]::PtrToStringBSTR($aiPtr)} finally {[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($aiPtr)}
    if (-not $cfg.aiEndpoint.StartsWith('https://') -or -not $cfg.aiModel -or -not $cfg.aiKey) {throw 'Incomplete AI configuration. Nothing sent.'}
}
$cfg | ConvertTo-Json -Compress | & node (Join-Path $PSScriptRoot 'deploy-client.cjs')
$code=$LASTEXITCODE
$token=$null;$cfg=$null;$secret=$null;$aiSecret=$null
if ($code -ne 0) {throw 'Setup failed. Read the message above; do not send tokens in chat.'}
Write-Host 'Open https://t.me/engineer_sys_bot and send /start. Then test one practice, /export and /delete.'
