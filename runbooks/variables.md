# From a variable in this repo to a setting inside an app

A value you write in this repo reaches an app in three hops. Nothing is magic: each hop is a file you can open.

```
 fleet repo (yours)                   framework role (shared)                            the app
 config/vars/group/util_grafana.yml → hosts/roles/grafana_server/defaults/main.yml ──► templates/docker-compose.yml.j2 ──► GF_SECURITY_ALLOW_EMBEDDING=true
   grafana_server_allow_embedding:      grafana_server_allow_embedding: false             GF_SECURITY_ALLOW_EMBEDDING: {{ ... }}
   true                                 (the default; yours wins)
```

1. **Your value** lives in `config/vars/group/<tag>.yml` (everything tagged `util: [grafana]`) or `config/vars/host/<host>.yml` (one host). Host beats group beats the role's default.
2. **The role's `defaults/main.yml`** is the catalogue: every setting the role understands, with its default and a comment saying what it does and which app setting it becomes. Variables are named `<role>_<thing>`; a name starting with `_` is the role's own working value, not a setting.
3. **The role's template** (for example `templates/docker-compose.yml.j2`) is where the variable is turned into the app's own name: an environment variable, a line in the app's config file. Open it and search for the variable to see exactly what the app receives.
4. **The app's own documentation** says what that setting means. A setting an app does not have has no variable.

## Worked example: Grafana

| You set (fleet repo) | Grafana sees | What it does |
|---|---|---|
| `grafana_server_allow_embedding: true` | `GF_SECURITY_ALLOW_EMBEDDING=true` | Grafana may be shown in a frame (the route still says by whom) |
| `grafana_server_oidc_scopes: "openid profile email groups"` | `GF_AUTH_GENERIC_OAUTH_SCOPES` | what sign-in asks the identity provider for |

**The groups scope is always requested**, by Grafana and cmdr alike, because the groups claim is how roles are decided.
Environment settings win over what is in an app's own config file.

## Finding out what a host really gets

- The rendered result is on the host: `scripts/fleet-run.sh <host> --yes -- 'cat /opt/<service>/docker-compose.yml'` (it holds secrets for some services: look, do not paste).
- The repo's view of every route, tile and variable file: `scripts/routes.sh <host>`; the page `cmdr` lists what each host is tagged with and what that tag brings.
- When a setting seems ignored: it is set in a host file that overrides the group file, or the app is user-editable and its own UI value won (`runbooks/what-consigliere-owns.md`).
