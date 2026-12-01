# Cloakroom

## Configuration

Cloakroom keeps the gateway configuration on the user's machine. The configuration determines which MCP servers it connects to, which values it masks and which actions require approval.

The configuration foundation validates the documented YAML examples. The examples also describe how the gateway will use the settings when its subsystems are implemented. All personal details in the examples are synthetic.

## Configuration files

| File | Purpose |
| --- | --- |
| `servers.yaml` | Downstream server commands, arguments, effect overrides and tool relations |
| `privacy_policy.yaml` | Privacy tiers, field policies and custom detectors |
| `gazetteer.yaml` | Personal values, aliases, contacts and additional private entities |

Example configuration files may be distributed with the project. The user's actual configuration, contacts and private documents must not be committed to the repository.

## Configuration loading

`uv run cloakroom check-config` validates configuration and exits with a nonzero status on error. To check a specific directory, run `uv run cloakroom check-config --config-dir path/to/private-config`. Copy the three examples from `config/` into a private directory and remove `.example` from each copy's filename before validation.

The loader uses explicit CLI or Python arguments first, then the process environment, then defaults. A selected directory must contain all three unsuffixed YAML files. Relative directory paths are evaluated from the working directory, and `~` expands to the user's home directory. With no directory selected, the loader uses an empty server catalog and gazetteer. Identifiers and contextual values default to `mask` and analytical values to `pass`.

Only the selected directory is read, and configuration files that resolve outside it are rejected. The loader does not search the working directory or home directory, load `.env` automatically, follow contact sources, start server commands or apply privacy rules. YAML uses safe tags and unique keys. Unknown fields and invalid values are rejected. Diagnostics identify the configuration file and failure category without including private paths or input values.

## Downstream servers

The gateway connects to each configured downstream server as an MCP client. At startup it lists the server's tools and adds them to its catalog. The server commands and arguments determine what those processes can access; they are part of the local trust boundary.

```yaml
# servers.yaml
servers:
  filesystem:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"]
    effects:
      write_file: local_write
  documents:
    command: python
    args: ["-m", "paperwork.documents", "--root", "~/Paperwork"]
relations:
  mail_drafts.create_draft: [contacts.lookup_email]
```

| Setting | Meaning |
| --- | --- |
| `servers` | Map of downstream server identifiers and their configurations |
| `command` | Executable used to start a server |
| `args` | Arguments passed to that executable |
| `effects` | Explicit effect classifications for tools on that server |
| `relations` | Hints about tools that are commonly needed together |

The example uses the reference filesystem server and a Paperwork Pack document reader. Paths and executable names are illustrative; the final setup must resolve them correctly on the user's operating system.

### Confinement (opt-in, macOS and Linux only)

A server can be started inside an OS sandbox so that it can reach its own files and nothing of Cloakroom's. Confinement is off unless a server asks for it.

```yaml
servers:
  documents:
    command: /usr/bin/python3
    args: ["server.py", "~/Paperwork"]
    confinement:
      mode: required          # off (default) or required
      workspace: ["~/Paperwork"]     # read and write
      read_only: ["/usr/lib/python3"]  # whatever the server needs just to run
      network: none           # none (default) or host
      deny: []                # extra paths that must stay unreachable
```

| Setting | Meaning |
| --- | --- |
| `mode: required` | The server is started confined or not at all. There is no best-effort mode. |
| `workspace` | Roots the server may read and write. A root that contains or sits inside `~/.cloak` is refused. |
| `read_only` | Extra roots the server may only read, typically its interpreter. |
| `network: none` | No network at all, so the Control Room and the daemon's ports are unreachable. `host` shares the host network, including its loopback, so the Control Room becomes reachable; choose it only for a server that needs it. |

On macOS the server runs under `sandbox-exec` with a deny-by-default profile; on Linux under `bubblewrap` with an empty filesystem plus only the roots listed, and a cleared environment. **Windows cannot confine, so `mode: required` refuses to start the server there.** The generated commands and profile are tested everywhere; whether macOS or Linux enforces them has not been verified by this project's tests (see `docs/verification_log.md`).

### Effect overrides

Effect overrides take precedence over downstream tool annotations. They should describe the actual behaviour of the tool, including where it writes data.

| Effect | Behaviour |
| --- | --- |
| `read` | Executes automatically when the call is valid |
| `local_write` | Executes automatically and is logged |
| `external` | Requires approval before execution |
| `unknown` | Treated as `external` |

A write to a cloud-synchronised folder is not necessarily local in effect. A tool must not be classified as `local_write` simply because it writes through a local process. Server annotations are hints, not guarantees.

The [threat model](THREAT_MODEL.md) describes the consequences of an incorrect classification.

### Relations

The relations map provides discovery hints. For example, creating a mail draft often requires looking up the recipient's email address first. A relation does not invoke a tool, grant permission or override its effect classification.

See [the MCP interface](INTERFACE.md) for tool cards and invocation contracts.

## Privacy policy

### Tiers

| Tier | Examples | Default |
| --- | --- | --- |
| Identifiers | Government IDs, card and account numbers, phone, email, medical record numbers, credentials | Mask |
| Contextual | Person names, addresses, employer, organisations known to the gazetteer | Mask |
| Analytical | Amounts, dates, quantities | Pass |

Amounts and dates remain visible by default so the assistant can compare transactions and perform arithmetic. This also means that a cloaked payload can retain identifying context. Pseudonymisation reduces exposure; it does not make the payload anonymous.

Identifier masking is mandatory. Configuration accepts only `mask` for the `identifiers` tier. The contextual and analytical tiers accept `mask` or `pass`. A tier setting cannot release an explicitly protected field, gazetteer entry, or vaulted value.

```yaml
# privacy_policy.yaml
tiers:
  identifiers: mask
  contextual: mask
  analytical: pass
detectors:
  custom:
    - name: hospital_record
      entity: MED_ID
      pattern: '[A-Z]{2}-\d{5}'
```

### Field policy

The field policy masks named fields from configured downstream servers. A field such as `account_no`, `patient_name` or `email` can be treated as private without relying on a detector to recognise the value.

Use `field_policy` to map configured server identifiers to field names and entity types. Unknown server identifiers and entity types fail validation. Field rules apply regardless of the configured tier setting.

```yaml
field_policy:
  documents:
    patient_name: PERSON
    account_no: ACCT
```

### Detectors

| Entity | Detection method |
| --- | --- |
| Aadhaar number | Twelve digits with Verhoeff checksum |
| Card number | Digit run with Luhn checksum |
| PAN | Format `AAAAA9999A` |
| IFSC | Four letters, a zero, six alphanumerics |
| Phone and email | Pattern matching with normalisation |
| API keys and tokens | Known prefixes and high-entropy strings |
| Medical record number | Configurable hospital-specific pattern |
| Person names | Gazetteer first; Presidio with spaCy is an optional second source |

Checksums reduce false positives for identifiers that have a checksum scheme. They do not establish that a value belongs to a particular person. Custom patterns are needed for identifiers whose formats differ between organisations.

Custom detector rules specify a name, an entity type and a pattern. In the example above, the hospital record rule identifies values such as `LH-99214` as `MED_ID`. The final implementation needs to validate patterns before accepting the configuration.

## Personal gazetteer

Generic detectors recognise patterns. They do not know who the user is. The gazetteer supplies the user's names, aliases, contacts, addresses and any additional values they want masked.

```yaml
# gazetteer.yaml (synthetic example)
self:
  names: ["Aarav Sharma", "Aarav", "A. Sharma"]
  addresses: ["12 Lake Road, Indiranagar"]
  employer: "Example Analytics Pvt Ltd"
contacts:
  source: contacts.vcf
extra:
  - value: "Meera"
    entity: PERSON
```

| Setting | Purpose |
| --- | --- |
| `self.names` | Known names and aliases of the user |
| `self.addresses` | Addresses to recognise in returned data |
| `self.employer` | Known organisation name |
| `contacts.source` | Local contacts file used to build the gazetteer |
| `extra` | Additional values and their entity types |

The gateway uses Aho-Corasick matching to find known values in strings returned by downstream servers. Configure explicit typed alias groups under `aliases`. Each group declares an entity, a canonical value, and at least one variant. Duplicate canonical groups and ambiguous assignments within an entity type fail validation. Validation uses the vault's type-specific comparison rules. Secret values remain case-sensitive and distinct secret spellings keep separate restore records.

```yaml
aliases:
  - entity: PERSON
    canonical: "Demo Person"
    variants: ["D. Person"]
```

The gazetteer is sensitive data in its own right. It contains the very values that Cloakroom is intended to keep from the cloud. It must stay local and must not appear in logs or example configuration committed to Git.

## Vault and key management

The vault stores placeholder mappings in SQLite. Real values are encrypted with AES-256-GCM, and canonical values are looked up using a keyed HMAC. The encryption key belongs in the operating system keychain.

The user can wipe the vault or rotate its placeholders through the Control Room. The intended CLI also exposes these operations:

```bash
cloakroom vault wipe
cloakroom vault rotate
```

These operations affect the ability to resolve placeholders from older conversations. Rotation reduces the linkability of future conversations but does not remove tokens already held by a cloud provider.

The final behaviour of rotation, keychain failures and recovery of encrypted mappings needs to be specified before these commands are released.

## Host setup

The intended `cloakroom init` command imports the user's existing MCP configuration, backs it up and replaces the host's downstream entries with a single Cloakroom entry.

```json
{
  "mcpServers": {
    "cloakroom": {
      "command": "cloakroom",
      "args": ["serve"]
    }
  }
}
```

The command also offers to build the gazetteer from a local contacts file and a short profile. The imported downstream configuration remains local to the gateway. The backup may contain credentials and must be treated as private configuration.

## Control Room

The Control Room runs on the loopback interface (`127.0.0.1`) and requires a random per-launch token. Its approval channel is separate from the host's MCP connection.

The intended controls include privacy tiers, gazetteer sources, effect overrides and vault operations. The binding port, token delivery mechanism and settings persistence format have not yet been finalised.

## Environment variables and secrets

| Variable | Default | Purpose |
| --- | --- | --- |
| `CLOAKROOM_CONFIG_DIR` | Unset | Directory containing the three YAML files |
| `CLOAKROOM_LOG_LEVEL` | `WARNING` | Minimum application log level. Supports `DEBUG`, `INFO`, `WARNING`, `ERROR` and `CRITICAL` |

Set these variables in the process environment. `.env.example` lists the supported names with non-sensitive example values. Application logging writes structured diagnostics to stderr and applies a valid threshold before reading YAML. Configuration errors retain a short operator message on stderr. Configured paths, tool commands, field names, and personal values are excluded from diagnostic model representations and dumps.

The configuration and secret-handling requirements are:

- Keep credentials out of committed configuration examples and source code.
- Use the operating system keychain for vault keys.
- Keep the Control Room token out of logs and cloud-visible payloads.
- Pass downstream credentials only where the configured server requires them.
- Keep private configuration, vault files and local data exports out of version control.
- Reject invalid configuration without silently weakening privacy or approval rules.
