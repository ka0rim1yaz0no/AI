param(
    [Parameter(Mandatory)][string]$Target,
    [Parameter(Mandatory)][string]$Workbook,
    [Parameter(Mandatory)][string]$CheckedAt,
    [Parameter(Mandatory)][ValidateSet('US')][string]$Market,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
if ($Target -notmatch '^root@[a-zA-Z0-9.-]+$') { throw 'Supply the existing Hostinger root SSH target.' }
$converter = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools/import_affiliate_export.py'
$data = & $Python -B $converter --checked-at $CheckedAt --market $Market $Workbook
if ($LASTEXITCODE -ne 0 -or !$data) { throw 'No eligible records. Nothing sent.' }
$batch = $data | ConvertFrom-Json
if ($batch.market -ne 'US' -or $batch.currency -ne 'USD' -or !$batch.records.Count) { throw 'Invalid batch.' }
# Send only the normalized listing fields over SSH stdin. The server stores the
# dated batch outside its site root. The app rechecks its age on every read.
$receiver = @'
import json,os,sys,tempfile,hashlib
from pathlib import Path
from affiliate_export import MAX_BYTES,observation_time,valid_record
data = sys.stdin.buffer.read(MAX_BYTES+1)
if len(data)>MAX_BYTES: raise SystemExit(1)
batch=json.loads(data)
stamp=observation_time(batch["checkedAt"]).strftime("%Y%m%dT%H%M%SZ")
if batch["market"]!="US" or batch["currency"]!="USD" or not all(map(valid_record,batch["records"])): raise SystemExit(1)
folder=Path("/var/lib/aissistly/affiliate-exports")
folder.mkdir(mode=0o700,exist_ok=True)
if folder.is_symlink() or folder.stat().st_uid!=os.geteuid(): raise SystemExit(1)
final=folder/(stamp+"-"+hashlib.sha256(data).hexdigest()[:16]+".json")
with tempfile.NamedTemporaryFile(dir=folder,delete=False) as part:
    part.write(data)
    part.flush()
    os.fsync(part.fileno())
os.replace(part.name,final)
print("Loaded",len(batch["records"]),"US records checked at",batch["checkedAt"])
'@
$receiver = $receiver.Replace("`r", '')
$data | ssh -o BatchMode=yes -o StrictHostKeyChecking=yes $Target "cd /opt/aissistly/current/server && sudo -u aissistly /opt/aissistly/runtime/app/bin/python -B -c '$receiver'"
if ($LASTEXITCODE -ne 0) { throw 'The Hostinger batch update failed.' }
