#!/usr/bin/env python3
"""Set up alerts through Home Assistant's Supernotify (framework decision 31), in one safe step.

  scripts/notify.sh relay --relay <host> [--hosts <host>[,<host>...]] [--url <home-assistant-url>]     first time
  scripts/notify.sh relay --hosts <host>[,<host>...]                                                   add senders later

First time: make a NON-ADMIN Home Assistant user for alerts and create a long-lived access token while signed in as it.
You are asked for Home Assistant's address (as the relay host reaches it) and the token (hidden input). The token is
checked, the Supernotify action is looked for, and you pick who to tell from the people Home Assistant knows. You can send
one test alert before anything is written. Then the relay host is tagged util: [notify_relay] and each sending host (the
relay included) feat: [notify]; the settings go to config/vars/group/, and the token and a new random key are encrypted
without a plaintext file touching the disk. Nothing is printed or kept in shell history.

All or nothing: if any step fails or you press Ctrl-C, the files are put back. Nothing is committed or pushed. This machine
must be able to reach Home Assistant at the same address as the relay host.
"""
import getpass
import importlib.util
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import access      # noqa: E402
import cw_add      # noqa: E402  (snapshot, restore, sops: the same all-or-nothing helpers)
import next_steps  # noqa: E402
import tag_hosts   # noqa: E402
from hostkind import container_reconciled  # noqa: E402

ROOT = access.ROOT
Stop = cw_add.Stop
ACTION = "supernotify/notify"
RELAY_PORT = 8087
RELAY_SECRET = "config/secrets/notify/relay.yml"
CLIENT_SECRET = "config/secrets/notify/client.yml"
RELAY_VARS = "config/vars/group/util_notify_relay.yml"
CLIENT_VARS = "config/vars/group/feat_notify.yml"


def relay_module():
    """The framework's relay itself, so the test alert is exactly the call the relay will make."""
    fw = access.framework_dir(access.load(access.ACCESS, {}))
    path = os.path.join(fw, "hosts", "roles", "notify_relay", "files", "relay.py")
    if not os.path.isfile(path):
        raise Stop(f"{path} is missing: update the framework checkout to its latest main")
    spec = importlib.util.spec_from_file_location("notify_relay_app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):   # never carry the token to another address
        return None


def ha_get(url, path, token):
    req = urllib.request.Request(url + path, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 307, 308):
            raise Stop(f"{url} redirects elsewhere; give the final address") from e
        if e.code == 401:
            raise Stop("Home Assistant refused the token (HTTP 401). Do not retry it repeatedly: failed sign-ins can get "
                       "your address banned.") from e
        raise Stop(f"Home Assistant answered HTTP {e.code} for {path}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise Stop(f"could not reach Home Assistant at {url} ({getattr(e, 'reason', e)})") from e
    except ValueError as e:
        raise Stop(f"{url}{path} did not return JSON; is this Home Assistant?") from e


def clean_url(url):
    url = url.strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.path:
        raise Stop("give Home Assistant's address like http://host:8123 or https://host")
    return url


def check_supernotify(url, token):
    services = {d.get("domain"): set(d.get("services") or {}) for d in ha_get(url, "/api/services", token)}
    domain, name = ACTION.split("/")
    if name not in services.get(domain, set()):
        near = sorted(f"{d}.{s}" for d, names in services.items() for s in names if "supernotif" in f"{d}.{s}")
        raise Stop(f"Home Assistant has no action {domain}.{name}. Is Supernotify installed and loaded? "
                   f"Actions with 'supernotify' in the name: {', '.join(near) or 'none'}")


def people(url, token):
    found = [(s["entity_id"], (s.get("attributes") or {}).get("friendly_name") or s["entity_id"])
             for s in ha_get(url, "/api/states", token) if str(s.get("entity_id", "")).startswith("person.")]
    if not found:
        raise Stop("this user sees no person entities in Home Assistant")
    return sorted(found)


def choose(found, answer):
    picks = []
    for part in answer.replace(" ", "").split(","):
        if not part.isdigit() or not 1 <= int(part) <= len(found):
            raise Stop(f"choose numbers from 1 to {len(found)}, separated by commas")
        entity = found[int(part) - 1][0]
        if entity not in picks:
            picks.append(entity)
    return picks


def check_hosts(table, relay, senders):
    unknown = [h for h in ([relay] if relay else []) + senders if h not in table]
    if unknown:
        raise Stop(f"not in the host table: {', '.join(unknown)}")
    keys = {str(k).lower() for k in (access.load(access.ACCESS, {}).get("hosts") or {})}
    no_key = [h for h in senders if h not in keys]
    if no_key:
        raise Stop(f"no age key registered for: {', '.join(no_key)}")
    for h in senders:
        if container_reconciled(table[h]) or str(table[h].get("os", "")).lower() in ("macos", "windows"):
            raise Stop(f"{h} cannot send alerts yet: the sender needs a Linux host with a package manager, not a container reconciler")
        if "apprise" in (table[h].get("feat") or []):
            raise Stop(f"{h} has feat: apprise; a host takes apprise or notify, not both")
    if relay and "docker" not in (table[relay].get("util") or []):
        raise Stop(f"{relay} does not have util: docker, which the relay needs")


def add_tags(dim, value, names):
    with open(access.HOSTS) as fh:
        lines = fh.read().split("\n")
    changed, _ = tag_hosts.apply(lines, dim, value, names, set(), False)
    if changed:
        with open(access.HOSTS, "w") as fh:
            fh.write("\n".join(lines))
    now = cw_add.hosts_table()
    missing = [h for h in names if value not in (now[h].get(dim) or [])]
    if missing:
        raise Stop(f"could not add {dim}: {value} to {', '.join(missing)}; check how that line is written")


def write(rel, text):
    path = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def encrypt(rel, key, value):
    plain = f"---\n{key}: {json.dumps(value)}\n"
    write(rel, cw_add.sops(["--encrypt", "--input-type", "yaml", "--output-type", "yaml", "--filename-override", rel, "/dev/stdin"],
                           stdin=plain))


def parse(argv):
    opts = {"relay": None, "hosts": [], "url": None}
    it = iter(argv)
    for a in it:
        if a not in ("--relay", "--hosts", "--host", "--url"):
            raise Stop(f"unknown argument {a}")
        value = next(it, None)
        if not value or value.startswith("-"):
            raise Stop(f"{a} needs a value")
        if a in ("--hosts", "--host"):
            opts["hosts"] += [h.strip().lower() for h in value.split(",") if h.strip()]
        else:
            opts[a[2:]] = value.lower() if a == "--relay" else value
    return opts


def run(opts, ask=input, ask_hidden=getpass.getpass, tailnet=None):
    table = cw_add.hosts_table()
    have = [os.path.exists(os.path.join(ROOT, p)) for p in (RELAY_SECRET, CLIENT_SECRET)]
    if any(have) and not all(have):
        raise Stop(f"only one of {RELAY_SECRET} and {CLIENT_SECRET} exists; sort that out first")
    first = not any(have)
    relay = opts["relay"]
    if first:
        if not relay:
            raise Stop("say which host will hold the Home Assistant token:  scripts/notify.sh relay --relay <host>")
        existing = [p for p in (RELAY_VARS, CLIENT_VARS) if os.path.exists(os.path.join(ROOT, p))]
        if existing:
            raise Stop(f"{', '.join(existing)} already exists but the secrets do not; check it before running this")
    else:
        if relay or opts["url"]:
            raise Stop("alerts are already set up; to add senders use only --hosts (change settings in config/vars/group/)")
        if not opts["hosts"]:
            raise Stop("alerts are already set up; to add senders:  scripts/notify.sh relay --hosts <host>,<host>")
    senders = list(dict.fromkeys(([relay] if first else []) + opts["hosts"]))
    check_hosts(table, relay if first else None, senders)

    if first:
        if tailnet is None:
            import reconcile_now
            tailnet = reconcile_now.tailnet
        ip = (tailnet().get(relay) or {}).get("ip")
        if not ip:
            raise Stop(f"{relay} has no tailnet address here (tailscale status)")
        app = relay_module()
        url = clean_url(opts["url"] or ask("Home Assistant's address, as the relay host reaches it: "))
        if url.startswith("http://"):
            print("Note: plain http. The token is sent unencrypted unless this address is reached over Tailscale.")
        print("Token of the NON-ADMIN Home Assistant user made for alerts (Profile > Security > Long-lived access tokens).")
        token = ask_hidden("Token (hidden): ").strip()
        if not token or any(c in token for c in "'\"\\\n\r "):
            raise Stop("that does not look like a token; copy it again")
        ha_get(url, "/api/", token)
        print("Home Assistant accepted the token.")
        check_supernotify(url, token)
        print("Supernotify's action is there.")
        found = people(url, token)
        for i, (entity, friendly) in enumerate(found, 1):
            print(f"  {i}. {friendly}  ({entity})")
        targets = choose(found, ask("Who should get the alerts? (numbers, separated by commas): "))
        key = secrets.token_urlsafe(36)
        if ask(f"Send one HIGH priority test alert now to {', '.join(targets)}? [y/N] ").strip().lower() == "y":
            settings = {"ha_url": url, "ha_token": token, "action": ACTION, "targets": targets,
                        "priorities": {"alert": "high", "info": "low"}, "timeout": 20.0}
            ok, why = app.deliver(settings, app.payload(settings, "Fleet alerts: test",
                                                        "Sent while setting up the notification relay.", "alert"))
            if not ok:
                raise Stop(f"the test alert was not accepted: {why}")
            if ask("Home Assistant accepted it. Did it arrive on the phone? [y/N] ").strip().lower() != "y":
                raise Stop("check Supernotify's settings for those people, then run this again")
        else:
            print("No test sent: whether Supernotify accepts the relay's call is not yet checked.")

    paths = [access.HOSTS, access.SOPS_YAML] + [os.path.join(ROOT, p) for p in (RELAY_SECRET, CLIENT_SECRET, RELAY_VARS, CLIENT_VARS)]
    saved = cw_add.snapshot(paths)
    try:
        if first:
            add_tags("util", "notify_relay", [relay])
        add_tags("feat", "notify", senders)
        cw_add.sync_rules()
        if first:
            write(RELAY_VARS, "---\n# The notification relay (framework role notify_relay). Written by scripts/notify.sh relay.\n"
                              f"notify_relay_ha_url: {json.dumps(url)}\nnotify_relay_targets: {json.dumps(targets)}\n")
            write(CLIENT_VARS, "---\n# Hosts that send alerts reach the relay here, over the tailnet. Written by scripts/notify.sh relay.\n"
                               f"notify_client_url: \"http://{ip}:{RELAY_PORT}\"\n")
            encrypt(RELAY_SECRET, "notify_relay_ha_token", token)
            encrypt(CLIENT_SECRET, "notify_client_key", key)
        else:
            cw_add.sops(["updatekeys", "-y", CLIENT_SECRET])
        errors, _ = access.problems(access.load(access.ACCESS, {}))
        mine = [e for e in errors if "notify" in e]
        if mine:
            raise Stop("; ".join(mine))
    except BaseException:
        cw_add.restore(saved)
        print("Nothing was changed: the files are as they were.", file=sys.stderr)
        raise
    print(f"Sending hosts added: {', '.join(senders)}.")
    print(next_steps.text(ROOT, ["config/inventory/hosts.yml", ".sops.yaml", RELAY_SECRET, CLIENT_SECRET, RELAY_VARS, CLIENT_VARS],
                          "feat(notify): set up the alert relay" if first else "feat(notify): add alert senders",
                          "notify-relay-setup" if first else "notify-senders-" + "-".join(senders)))


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    try:
        run(parse(argv))
    except Stop as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
