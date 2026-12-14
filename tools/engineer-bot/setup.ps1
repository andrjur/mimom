$ErrorActionPreference = 'Stop'
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Read-PrivateValue([string]$prompt) {
    $secure=Read-Host $prompt -AsSecureString
    $ptr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)} finally {[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)}
}
Write-Host 'Setup @engineer_sys_bot. Secrets are hidden and not saved to local files.'
$cfg=@{token=(Read-PrivateValue 'Telegram bot token from BotFather')}
if ($cfg.token -notmatch '^\d+:[A-Za-z0-9_-]{20,}$') {throw 'Invalid Telegram token format. Nothing sent.'}
Write-Host 'AI engine: Gonka via Knyazev AI as primary, Rus-GPT as optional reserve.'
$choice=Read-Host 'Connect Gonka now? Y/n'
if ($choice -ne 'n') {
    $cfg.aiEndpoint='https://knyazevai.work/v1/chat/completions'
    $model=Read-Host 'Gonka model id [deepseek-v4-flash]'
    $cfg.aiModel=if($model){$model}else{'deepseek-v4-flash'}
    $cfg.aiKey=Read-PrivateValue 'Knyazev AI API key (not the Telegram token)'
    if(-not $cfg.aiKey){throw 'Knyazev AI key is missing.'}
    $reserve=Read-Host 'Connect Rus-GPT reserve with separate consent? Y/n'
    if ($reserve -ne 'n') {
        $cfg.fallbackEndpoint='https://rus-gpt.com/api/v1/chat/completions'
        $backupModel=Read-Host 'Rus-GPT model id [deepseek/deepseek-v4.1-flash-1017]'
        $cfg.fallbackModel=if($backupModel){$backupModel}else{'deepseek/deepseek-v4.1-flash-1017'}
        $cfg.fallbackKey=Read-PrivateValue 'Rus-GPT API key'
        if(-not $cfg.fallbackKey){throw 'Rus-GPT key is missing.'}
    }
}
Write-Host 'Verifying the bot and sending one short technical AI test per configured provider.'
$cfg | ConvertTo-Json -Compress | & node (Join-Path $PSScriptRoot 'deploy-client.cjs')
$code=$LASTEXITCODE;$cfg=$null
if($code -ne 0){throw 'Setup failed. Read the message above; do not send keys in chat.'}
Write-Host 'Open https://t.me/engineer_sys_bot and send /start. Complete a practice, then use /ai.'
