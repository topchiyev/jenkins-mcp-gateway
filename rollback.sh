#!/usr/bin/env bash
# Remove only gateway routes/services. Keep encrypted state and keys for recovery.
set -euo pipefail
if [[ "$(id -u)" != 0 ]]; then
    echo 'Run rollback as root on the Jenkins host.' >&2
    exit 1
fi
python3 - <<'PY'
from pathlib import Path
p=Path('/etc/nginx/sites-enabled/default')
s=p.read_text()
p.write_text(s.replace('    include /etc/nginx/snippets/jenkins-mcp-oauth.conf;\n',''))
PY
nginx -t
systemctl reload nginx
systemctl disable --now jenkins-mcp-oauth-cleanup.timer jenkins-mcp-oauth.service
# Do not delete gateway.env or oauth.sqlite: they contain recoverable encrypted state.
