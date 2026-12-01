#!/usr/bin/env bash
# Alerts from the fleet.
#   scripts/notify.sh relay --relay <host> [--hosts a,b]   through Home Assistant's Supernotify (see scripts/notify_relay_setup.py)
#   scripts/notify.sh init [--hosts <host>|all|a,b]        the older Pushover reporting through Apprise (see scripts/notify_init.py)
here="$(dirname "$0")"
case "${1:-}" in
  relay)
    shift
    py="${ACCESS_PYTHON:-python3}"
    if ! "$py" -c 'import yaml, ansible' 2>/dev/null; then
      for cand in $(type -ap ansible 2>/dev/null); do
        shebang="$(head -1 "$cand" 2>/dev/null | sed -n 's/^#! *//p')"
        case "$shebang" in */python*) if [ -x "${shebang%% *}" ]; then py="$shebang"; break; fi ;; esac
      done
    fi
    "$py" -c 'import yaml' 2>/dev/null || { echo "ERROR: no python with PyYAML found; set ACCESS_PYTHON to one (the interpreter that runs ansible, or a pyenv virtualenv's bin/python)" >&2; exit 1; }
    exec "$py" "$here/notify_relay_setup.py" "$@" ;;
  init) shift; exec python3 "$here/notify_init.py" "$@" ;;
  *) sed -n '2,4p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
