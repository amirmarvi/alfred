# Alfred in a company

Alfred connects to the servers a company already has: Jira (Cloud, Data Center or Server), Mattermost, and OpsVault.
Each person signs in as themselves, so the server's own permissions and logs apply. Without the file below there are no
limits, and people type the addresses themselves.

## The company file

An administrator puts one file on each computer, by hand or with the company's device management:

| System | Place |
|---|---|
| Linux | `/etc/alfred/company.json` |
| macOS | `/Library/Application Support/Alfred/company.json` |
| Windows | `%ProgramData%\Alfred\company.json` |

Make sure only administrators can write to the file and its folder (on Windows, check the folder's permissions: by default
other users may be able to create files in ProgramData). It holds no secrets and must be readable by everyone. Alfred
notices changes by itself.

```json
{
  "name": "Acme",
  "ca_file": "/etc/alfred/acme-ca.pem",
  "jira": { "url": "https://acme.atlassian.net", "only": true },
  "mattermost": { "url": "https://chat.acme.example", "only": true },
  "opsvault": { "url": "https://vault.acme.example", "client_id": "opsvault-alfred" },
  "off": ["skills"],
  "ask": ["mattermost", "jira"],
  "vault_lock_minutes": 60
}
```

Every key is optional.

| Key | What it does |
|---|---|
| `name` | The company's name, in messages such as "turned off by Acme" |
| `ca_file` | Full path of a PEM file with the company's own certificate authority, trusted for these three services. Public certificates and the ones this computer trusts keep working |
| `jira`, `mattermost`, `opsvault` | `url` is filled in for people. With `"only": true` no other address is accepted, and an existing connection to another one stops |
| `opsvault.client_id` | The Keycloak client for Alfred, if it isn't `opsvault-alfred` |
| `off` | Turns features off: `vault`, `opsvault`, `jira`, `mattermost`, `skills` (making and changing skills), `scout` (looking for ideas on the internet for a project map). `vault` includes `opsvault` |
| `ask` | Alfred always shows the person first, whatever their own setting: before using a secret (`vault`, `opsvault`), changing Jira (`jira`) or writing in Mattermost (`mattermost`) |
| `vault_lock_minutes` | The longest the vault stays open unused: 15, 60, 240 or 720 |

If the file has a mistake, Alfred closes all five features and says why, instead of ignoring the rule. Check a file
before rolling it out. This also tries each address and its certificate:

```
# an installed Alfred on Linux
PYTHONPATH=/opt/alfred/lib /opt/alfred/python/bin/python3 -m alfredo.company company.json
# from the source, in core/
python -m alfredo.company company.json
```

These settings guide an honest installation. Somebody with administrator rights on their computer can change them, so what
must never happen belongs in the servers' own permissions.

## What each service needs

- **Jira Cloud:** each person's Atlassian email and an API token. **Data Center or Server:** a personal access token
  (Jira 8.14 or newer).
- **Mattermost:** a username and password (and authenticator code), or a personal access token. If people sign in through
  a company login page, turn on personal access tokens in the System Console and allow them for these people.
- **OpsVault:** the route and the Keycloak client for Alfred, from the OpsVault project (`deploy/k8s/alfred/`,
  `keycloak/scripts/configure-alfred-client.sh`).
- **Proxy:** Alfred follows the computer's usual proxy settings (`HTTPS_PROXY`, `NO_PROXY`, or the system's on Mac and Windows).
- **Windows:** commands that use a secret need Git for Windows. Typing a secret into a window works on Linux only for now.

## Where things are kept

Tokens are in Alfred's settings folder of that person, in files only they can read; passwords are never kept. Vault items
are encrypted with the person's master password. What Alfred did, and what was refused, is in his activity log on that computer.
