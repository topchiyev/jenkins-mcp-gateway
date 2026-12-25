#!/usr/bin/env bash
# Run as root on the Jenkins host: bash install.sh jenkins.example.com
set -euo pipefail
source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
app_dir=/opt/jenkins-mcp-oauth
nginx_site=/etc/nginx/sites-enabled/default
nginx_backup="/etc/nginx/jenkins-mcp-oauth-backup-$(date -u +%Y%m%dT%H%M%S)"

if [[ "$(id -u)" != 0 ]]; then
    echo 'Run this installer as root on the Jenkins host.' >&2
    exit 1
fi
if (( $# > 1 )); then
    echo 'Usage: install.sh [jenkins-hostname]' >&2
    exit 1
fi

# Read only the saved origin; never source the key file as shell code.
host=$(python3 - "$nginx_site" "${1:-}" "$source_dir/VERSION" <<'PY'
from pathlib import Path
import re
import sys

site, host, version_path = sys.argv[1:]
version = Path(version_path)
if not version.is_file() or not re.fullmatch(
    r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', version.read_text(encoding='ascii').strip()
):
    sys.exit('Missing or invalid gateway VERSION. Expected MAJOR.MINOR.PATCH.')

config = Path('/etc/jenkins-mcp-oauth/gateway.env')
if config.exists():
    origins = [line.removeprefix('PUBLIC_ORIGIN=') for line in config.read_text().splitlines()
               if line.startswith('PUBLIC_ORIGIN=')]
    if len(origins) != 1 or not origins[0].startswith('https://'):
        sys.exit('Check PUBLIC_ORIGIN in the existing gateway configuration.')
    saved = origins[0].removeprefix('https://').removesuffix('/')
    if host and host != saved:
        sys.exit('Hostname does not match the saved PUBLIC_ORIGIN.')
    host = saved
elif any(Path('/var/lib/jenkins-mcp-oauth').glob('oauth.sqlite*')):
    sys.exit('Existing state has no configuration. Restore the original keys before upgrading.')

label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
if not host or len(host) > 253 or not all(re.fullmatch(label, part) for part in host.split('.')):
    sys.exit('Supply the Jenkins DNS hostname only, without scheme, path or port.')
marker = f'    server_name {host};'
if Path(site).read_text().splitlines().count(marker) != 1:
    sys.exit('Expected one matching server_name line in the Jenkins nginx site. See README.md.')
print(host)
PY
)
id jenkins-mcp-oauth >/dev/null 2>&1 || useradd --system --home-dir /var/lib/jenkins-mcp-oauth --shell /usr/sbin/nologin jenkins-mcp-oauth
install -d -m 0755 "$app_dir" "$app_dir/templates"
install -d -m 0700 /etc/jenkins-mcp-oauth
install -d -m 0700 -o jenkins-mcp-oauth -g jenkins-mcp-oauth /var/lib/jenkins-mcp-oauth
for file in VERSION gateway.py models.py jenkins.py job_tools.py mcp_tools.py mcp_server.py mcp_gateway.py requirements.txt; do
    install -m 0644 "$source_dir/$file" "$app_dir/$file"
done
install -m 0644 "$source_dir"/templates/*.html "$app_dir/templates/"
python3 -m venv "$app_dir/.venv"
"$app_dir/.venv/bin/pip" install --disable-pip-version-check -r "$app_dir/requirements.txt"

# Generate once; retain the same key and state on upgrades. Never print secrets.
"$app_dir/.venv/bin/python" - "$host" <<'PY'
from pathlib import Path
from cryptography.fernet import Fernet
import os, secrets, sys
path = Path('/etc/jenkins-mcp-oauth/gateway.env')
if not path.exists():
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as output:
        output.write('PUBLIC_ORIGIN=https://' + sys.argv[1] + '\n')
        output.write('JENKINS_URL=http://127.0.0.1:8080\n')
        output.write('SESSION_SECRET=' + secrets.token_urlsafe(48) + '\n')
        output.write('ENCRYPTION_KEY=' + Fernet.generate_key().decode() + '\n')
PY
install -m 0644 "$source_dir"/jenkins-mcp-oauth*.service /etc/systemd/system/
install -m 0644 "$source_dir/jenkins-mcp-oauth-cleanup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now jenkins-mcp-oauth.service
systemctl restart jenkins-mcp-oauth.service
for attempt in {1..15}; do
    if curl --fail --silent --header "Host: $host" http://127.0.0.1:8766/mcp-oauth/health >/dev/null; then
        break
    fi
    sleep 1
done
curl --fail --silent --header "Host: $host" http://127.0.0.1:8766/mcp-oauth/health >/dev/null
systemctl enable --now jenkins-mcp-oauth-cleanup.timer

cp -p "$nginx_site" "$nginx_backup"
install -d -m 0755 /etc/nginx/snippets
install -m 0644 "$source_dir/nginx-locations.conf" /etc/nginx/snippets/jenkins-mcp-oauth.conf
install -m 0644 "$source_dir/nginx-rate.conf" /etc/nginx/conf.d/jenkins-mcp-oauth-rate.conf
python3 - "$nginx_site" "$host" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text()
include='    include /etc/nginx/snippets/jenkins-mcp-oauth.conf;'
if include not in s:
    marker = f'    server_name {sys.argv[2]};'
    lines = s.splitlines(keepends=True)
    index = lines.index(marker + '\n')
    lines.insert(index + 1, '\n' + include + '\n')
    p.write_text(''.join(lines))
PY
if ! nginx -t; then
    cp -p "$nginx_backup" "$nginx_site"
    echo 'nginx validation failed; original site configuration restored. Gateway remains loopback-only.' >&2
    exit 1
fi
systemctl reload nginx
printf 'Gateway installed. nginx backup: %s\n' "$nginx_backup"
