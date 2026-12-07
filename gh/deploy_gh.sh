#!/bin/bash
# deploy_gh.sh -- upload gh.py and GH.COM to OpenVMS (macOS side, bash 3.2 safe)
#
# Creates [.GH] if needed (idempotent), uploads:
#   gh/gh.py   -> [.GH]gh.py     (top dir is the VMS login default directory)
#   gh/GH.COM  -> GH.COM         (login top directory, so `@GH` resolves there)
# then verifies both with directory listings.
#
# Uses /Users/mikewommack/vms-tooling/vms_ssh.py run/put/ls (SSH/SFTP).
# No token handling in this script. Safe to re-run; uploads overwrite
# (each re-upload creates a new VMS file version, e.g. GH.PY;2 -- the
# bare filename still resolves to the newest version). See TOOLING.md.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TOOLING_DIR="${VMS_TOOLING_DIR:-/Users/mikewommack/vms-tooling}"
SSH_PY="$TOOLING_DIR/vms_ssh.py"
GH_PY_LOCAL="$SCRIPT_DIR/gh.py"
GH_COM_LOCAL="$SCRIPT_DIR/GH.COM"

# /usr/bin/python3 is Apple-signed and keeps the macOS Local Network
# permission (repo AGENTS.md); fall back to PATH python3 if absent.
if [ -x /usr/bin/python3 ]; then
    PY=/usr/bin/python3
elif command -v python3 >/dev/null 2>&1; then
    PY="$(command -v python3)"
else
    echo "deploy_gh.sh: no python3 found" >&2
    exit 1
fi

if [ ! -f "$SSH_PY" ]; then
    echo "deploy_gh.sh: vms_ssh.py not found at $SSH_PY (set VMS_TOOLING_DIR)" >&2
    exit 1
fi
if [ ! -f "$GH_PY_LOCAL" ]; then
    echo "deploy_gh.sh: $GH_PY_LOCAL missing -- gh.py not implemented yet, nothing to deploy" >&2
    exit 1
fi
if [ ! -f "$GH_COM_LOCAL" ]; then
    echo "deploy_gh.sh: $GH_COM_LOCAL missing -- launcher not found next to this script" >&2
    exit 1
fi

# Run vms_ssh.py from the tooling directory (its documented invocation).
cd "$TOOLING_DIR"

# 1. Create [.GH]. CREATE/DIR fails if the directory already exists;
#    that failure is expected on re-runs. Existence is hard-verified
#    by the SET DEFAULT below and by the listings at the end.
if ! "$PY" "$SSH_PY" run 'CREATE/DIR [.GH]'; then
    echo "deploy_gh.sh: CREATE/DIR [.GH] failed (expected if [.GH] already exists); verifying"
fi
"$PY" "$SSH_PY" run 'SET DEFAULT [.GH]' >/dev/null
echo "deploy_gh.sh: [.GH] present on VMS"

# 2. Upload. Global --timeout must precede the subcommand (argparse).
"$PY" "$SSH_PY" --timeout 300 put "$GH_PY_LOCAL" "[.GH]gh.py"
echo "deploy_gh.sh: uploaded gh.py -> [.GH]gh.py"
"$PY" "$SSH_PY" --timeout 300 put "$GH_COM_LOCAL" "GH.COM"
echo "deploy_gh.sh: uploaded GH.COM -> GH.COM (login top directory)"

# 3. Verify by directory listing (do not trust SSH exec output alone).
listing="$("$PY" "$SSH_PY" ls "[.GH]")"
printf '%s\n' "$listing"
if ! printf '%s\n' "$listing" | grep -qi 'GH.PY'; then
    echo "deploy_gh.sh: FAIL gh.py not found in [.GH] listing" >&2
    exit 1
fi

top_listing="$("$PY" "$SSH_PY" ls "GH.COM")"
printf '%s\n' "$top_listing"
if ! printf '%s\n' "$top_listing" | grep -qi 'GH.COM'; then
    echo "deploy_gh.sh: FAIL GH.COM not found in top-directory listing" >&2
    exit 1
fi

echo "deploy_gh.sh: OK gh.py in [.GH], GH.COM in top directory"
echo "deploy_gh.sh: smoke test next (see TOOLING.md): vms_telnet_driver.py run '@GH --version'"
