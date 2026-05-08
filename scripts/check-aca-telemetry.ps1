param(
    [Parameter(Mandatory=$true)][string]$Identifier,
    [string]$Endpoint = $env:ACA_ENDPOINT
)

if (-not $Endpoint) {
    throw "Pass -Endpoint or set ACA_ENDPOINT (the session pool's poolManagementEndpoint)."
}

.\.venv\Scripts\python.exe -c @"
from azure.identity import DefaultAzureCredential
import requests, json
c = DefaultAzureCredential()
t = c.get_token('https://dynamicsessions.io/.default')
url = '$Endpoint'
r = requests.get(f'{url}/telemetry', params={'identifier': '$Identifier'}, headers={'Authorization': f'Bearer {t.token}'}, timeout=30)
print('Status:', r.status_code)
try:
    d = r.json()
    entries = d.get('entries', d if isinstance(d, list) else [])
    for e in entries:
        ev = e.get('event','?')
        data = e.get('data','')
        s = json.dumps(data) if not isinstance(data,str) else data
        print(f'{ev:30s} | {s[:600]}')
except Exception as ex:
    print('Body:', r.text[:2000])
"@
