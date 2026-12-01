#!/usr/bin/env bash
# Give hosts a Cert Warden certificate in one step: see scripts/cw_add.py (or run with --help).
#   scripts/cw-add.sh <certificate-name> --host <host>[,<host>...] [--url <cert-warden-url>]
# Needs a python3 with PyYAML and Ansible's libraries: the one that runs ansible (as scripts/access.sh does).
here="$(dirname "$0")"
py="${ACCESS_PYTHON:-python3}"
if ! "$py" -c 'import yaml, ansible' 2>/dev/null; then
  for cand in $(type -ap ansible 2>/dev/null); do
    shebang="$(head -1 "$cand" 2>/dev/null | sed -n 's/^#! *//p')"
    case "$shebang" in */python*) if [ -x "${shebang%% *}" ]; then py="$shebang"; break; fi ;; esac
  done
fi
"$py" -c 'import yaml' 2>/dev/null || { echo "ERROR: no python with PyYAML found; set ACCESS_PYTHON to one (the interpreter that runs ansible, or a pyenv virtualenv's bin/python)" >&2; exit 1; }
exec "$py" "$here/cw_add.py" "$@"
