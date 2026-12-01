#!/usr/bin/env python3
"""Give hosts a Cert Warden certificate in one step: tag them, check the keys, store the secret.

  scripts/cw-add.sh <certificate-name> --host <host>[,<host>...]    tag the host(s) and store the keys
  scripts/cw-add.sh <certificate-name>                             store the keys (a host already has cert: [name])
  options: --url <cert-warden-url>   only needed when the fleet's variables do not say which Cert Warden to use

First create the certificate in Cert Warden, under exactly this name. You are asked for its API key and its private
key's API key (hidden input); nothing is printed or kept in your shell history. The keys are tested with a real
download, then written to config/secrets/cw/<name>.yml, encrypted without a plaintext file ever touching the disk.
If the secret already exists, --host just tags the host and lets it read the secret (no keys are asked for).

All or nothing: if any step fails or you press Ctrl-C, the files are put back as they were. Nothing is committed
or pushed.
"""
import getpass
import json
import os
import re
import subprocess
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import access      # noqa: E402
import next_steps  # noqa: E402
import tag_hosts   # noqa: E402

ROOT = access.ROOT
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")


class Stop(Exception):
    pass


def hosts_table():
    table = (access.load(access.HOSTS, {}).get("all", {}) or {}).get("hosts", {}) or {}
    return {str(k).lower(): (v or {}) for k, v in table.items()}


def host_vars(name, entry):
    """The variables that decide a host's Cert Warden address, later files winning, in Ansible's group order."""
    out = {}
    files = ["group/all.yml", "group/feat_certwarden.yml"]
    if entry.get("org"):
        files.append(f"group/org_{entry['org']}.yml")
    files.append(f"host/{name}.yml")
    for rel in files:
        out.update(access.load(os.path.join(ROOT, "config", "vars", rel), {}))
    return out


def server_url(cert, names, table):
    found = {}
    for h in names:
        v = host_vars(h, table[h])
        url = (v.get("certwarden_agent_server_urls") or {}).get(cert) or v.get("certwarden_agent_server_url") or ""
        found[h] = str(url)
    urls = set(found.values())
    if len(urls) != 1:
        raise Stop("these hosts use different Cert Wardens for this certificate: "
                   + ", ".join(f"{h} -> {u or '(none)'}" for h, u in found.items())
                   + ". Set certwarden_agent_server_urls for it, or pass --url.")
    url = urls.pop()
    if not url or "CHANGE" in url or "{{" in url:
        raise Stop("the fleet's variables do not give a usable Cert Warden address "
                   "(certwarden_agent_server_url); pass --url.")
    return url


def test_keys(url, cert, cert_key, private_key):
    # The header goes to curl on stdin, so the keys never appear in the process list.
    cfg = f'header = "X-API-Key: {cert_key}.{private_key}"\n'
    p = subprocess.run(["curl", "-s", "-K", "-", "-o", os.devnull, "-m", "15", "-w", "%{http_code}",
                        f"{url.rstrip('/')}/certwarden/api/v1/download/privatecertchains/{cert}"],
                       input=cfg, capture_output=True, text=True)
    code = p.stdout.strip()
    if code == "200":
        return
    if code == "401":
        raise Stop("HTTP 401: the certificate exists but those keys are wrong (are the two swapped, "
                   "or the API key not saved in Cert Warden?).")
    if code == "404":
        raise Stop(f"HTTP 404: Cert Warden has no certificate named '{cert}' at {url} (names are case-sensitive).")
    raise Stop(f"unexpected answer (HTTP {code or 'none'}) from {url}.")


def sops(args, stdin=None):
    p = subprocess.run(["sops"] + args, cwd=ROOT, input=stdin, capture_output=True, text=True, env=access.sops_env())
    if p.returncode != 0:
        raise Stop("sops failed: " + ((p.stderr.strip().splitlines() or ["?"])[-1]))
    return p.stdout


def encrypt(rel, cert_key, private_key):
    # JSON is valid YAML, and quotes any key safely.
    plain = "---\n" + "".join(f"{k}: {json.dumps(v)}\n" for k, v in (("cert", cert_key), ("key", private_key)))
    out = sops(["--encrypt", "--input-type", "yaml", "--output-type", "yaml", "--filename-override", rel, "/dev/stdin"],
               stdin=plain)
    path = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(out)


def snapshot(paths):
    out = {}
    for p in paths:
        if os.path.exists(p):
            with open(p, "rb") as fh:
                out[p] = fh.read()
        else:
            out[p] = None
    return out


def restore(saved):
    for p, data in saved.items():
        if data is None:
            if os.path.exists(p):
                os.remove(p)
        else:
            with open(p, "wb") as fh:
                fh.write(data)


def sync_rules():
    if access.cmd_sync(access.load(access.ACCESS, {}), update=False) != 0:
        raise Stop("could not write .sops.yaml")


def parse(argv):
    cert, hosts, url = None, [], None
    it = iter(argv)
    for a in it:
        if a in ("--host", "--hosts", "--url"):
            val = next(it, None)
            if not val or val.startswith("-"):
                raise Stop(f"{a} needs a value")
            if a == "--url":
                url = val
            else:
                hosts += [h.strip().lower() for h in val.split(",") if h.strip()]
        elif a.startswith("-"):
            raise Stop(f"unknown option {a}")
        elif cert is None:
            cert = a
        elif url is None and a.startswith("http"):
            url = a   # the older form: cw-add.sh <name> <url>
        else:
            raise Stop(f"unexpected argument {a}")
    if not cert or not NAME_RE.match(cert):
        raise Stop("give the certificate's name as it appears in Cert Warden (letters, digits, . _ -)")
    return cert, list(dict.fromkeys(hosts)), url


def run(cert, new_hosts, url, ask=getpass.getpass):
    table = hosts_table()
    unknown = [h for h in new_hosts if h not in table]
    if unknown:
        raise Stop(f"not in the host table: {', '.join(unknown)}")
    holders = [h for h, v in table.items() if cert in (v.get("cert") or [])]
    if not new_hosts and not holders:
        raise Stop(f"no host has cert: [{cert}]. Say which host serves it:  scripts/cw-add.sh {cert} --host <host>")
    keys = {str(k).lower() for k in (access.load(access.ACCESS, {}).get("hosts") or {})}
    no_key = [h for h in new_hosts if h not in keys]
    if no_key:
        raise Stop(f"{', '.join(no_key)}: no age key registered, so it could not read the secret "
                   "(scripts/access.sh add-host <name> <key>)")
    rel = f"config/secrets/cw/{cert}.yml"
    path = os.path.join(ROOT, rel)
    exists = os.path.exists(path)
    if exists and not new_hosts:
        raise Stop(f"{rel} already exists (change the keys with: scripts/secrets.sh edit cw.{cert}; "
                   "give another host the certificate with --host)")
    if not exists:
        url = url or server_url(cert, new_hosts or holders, table)

    saved = snapshot([access.HOSTS, access.SOPS_YAML, path])
    try:
        if new_hosts:
            with open(access.HOSTS) as fh:
                lines = fh.read().split("\n")
            changed, _ = tag_hosts.apply(lines, "cert", cert, new_hosts, set(), False)
            if changed:
                with open(access.HOSTS, "w") as fh:
                    fh.write("\n".join(lines))
            now = hosts_table()
            missing = [h for h in new_hosts if cert not in (now[h].get("cert") or [])]
            if missing:
                raise Stop(f"could not add cert: {cert} to {', '.join(missing)} in the host table; "
                           "check how its cert: line is written")
            print(f"cert: {cert} on: {', '.join(new_hosts)}" + ("" if changed else " (already there)"))
        sync_rules()
        if exists:
            sops(["updatekeys", "-y", rel])
            print(f"{rel} already exists: its readers are up to date.")
        else:
            print(f"Cert Warden: {url}")
            cert_key = ask(f"API key of the CERTIFICATE '{cert}' (Certificates > {cert} > API Key): ").strip()
            private_key = ask(f"API key of its PRIVATE KEY (Private Keys > the key used by {cert} > API Key): ").strip()
            if not cert_key or not private_key:
                raise Stop("both keys are needed")
            if any(c in cert_key + private_key for c in '"\\\n\r'):
                raise Stop("a key contains a quote, backslash or line break; copy it again")
            test_keys(url, cert, cert_key, private_key)
            print("Cert Warden accepted the keys (HTTP 200).")
            encrypt(rel, cert_key, private_key)
            print(f"Created {rel} (encrypted).")
        errors, _ = access.problems(access.load(access.ACCESS, {}))
        mine = [e for e in errors if f"cw.{cert}" in e or f"/cw/{cert}.yml" in e]
        if mine:
            raise Stop("; ".join(mine))
    except BaseException:
        restore(saved)
        print("Nothing was changed: the files are as they were.", file=sys.stderr)
        raise
    print(next_steps.text(ROOT, ["config/inventory/hosts.yml", ".sops.yaml", rel], f"feat(certs): add the {cert} certificate",
                          "cert-" + re.sub(r"[^A-Za-z0-9-]+", "-", cert).strip("-")))


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    try:
        run(*parse(argv))
    except Stop as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
