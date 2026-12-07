# Company Hermes direct runner

An opt-in Paperclip-owned, single-process bridge to a company Hermes installation.
It invokes `AIAgent` directly, not the shared gateway. No Hermes source changes,
deployment, default activation, or provider credentials are included here.

## Operator contract

Copy `company-config.example.json` **outside this repository**, replace every
fictional value, and set `PAPERCLIP_HERMES_COMPANY_CONFIG` to its absolute path in
the Paperclip service/adapter environment. The JSON file and its parent directories
must be controlled by the service operator. The file must be a regular file owned
by the current user or root and not group/world writable (recommend mode 0600).
Do not let agent prompts or untrusted agent configuration choose this file.

Required settings (unknown fields are rejected):

| Field | Meaning |
| --- | --- |
| `companyId` | Trusted company UUID; never inferred from wake environment |
| `companyHome` | Existing company Hermes home with config.yaml and nonempty skills |
| `runtimeSource` | Qualified Hermes source/import root |
| `bootstrapHome` | Canonical install home used for managed dependency selection before isolation |
| `runRoot` | Private directory for disposable per-wake homes |
| `receiptPath` | Private persistent directory outside disposable homes |
| `apiBase` | Fixed trusted HTTP(S) origin, without trailing slash or `/api` |
| `apiAliases` | Exact accepted injected API URLs (origin or origin + `/api`) |
| `mcpMinima` | Required MCP server names mapped to positive minimum tool counts |
| `receiptTools` | Nonempty allowlist of native MCP tool names for sanitized completion receipts |
| `model`, `provider`, `apiMode` | Explicit qualified inference configuration; no fallback |
| `companyEnv` | Explicit names loaded in memory from company `.env`; never copied to run home |

All filesystem paths are absolute and operator-owned. Keep run and receipt roots
separate from company source/config/auth. This is process-state isolation, **not an
OS sandbox**: terminal tools run as the service user. Inherited environment and
filesystem permissions remain the operator's responsibility. Restrict service
credentials; do not launch from an unrelated credential-rich interactive shell.
The config path itself is not a security boundary against a malicious service user.

Use the qualified runtime interpreter to execute `runner.py`. If the adapter needs
a single executable `hermesCommand`, install an operator-owned executable wrapper
that `exec`s that interpreter and this script with `"$@"`. Do not guess interpreter
paths or change the shared Hermes command. Set adapter `persistSession=false`:
`--resume` is deliberately rejected. Set its outer timeout/grace limits as well;
SIGTERM triggers cleanup, but a stalled native shutdown still requires
Paperclip process-tree SIGKILL supervision after the grace period. There is no
inner runner alarm. The runner implements a side-effect-free `--version`
probe without loading operator config or importing Hermes.

Supported execution shape:

```sh
python3 integrations/hermes-company/runner.py chat -q 'Bounded task' --max-turns 7
python3 integrations/hermes-company/runner.py readiness
```

Both commands require current `PAPERCLIP_API_KEY`, `PAPERCLIP_API_URL`,
`PAPERCLIP_COMPANY_ID`, `PAPERCLIP_AGENT_ID`, and `PAPERCLIP_RUN_ID` values supplied
by Paperclip. Agent/run IDs must be UUIDs. Before bootstrap, auth resolution, or MCP
startup, the runner requests `/api/agents/me` at **the configured fixed origin**,
with redirects and environment proxies disabled. It compares authenticated agent
and company IDs to the wake and operator company. An allowed caller alias never
changes the credentialed request destination. Failures print only stage and error
type, not raw server/credential-bearing errors.

## New-agent setup defaults

When the company defaults endpoint selects `hermes_local`, initial setup creation
sends empty configuration so the server can apply explicit operator defaults.
Subsequent setup saves preserve those returned/saved budgets; missing turn and
timeout values use the stock serializer (currently 1000 turns and its scaled
wall-clock timeout). The simplified page has no budget controls. Explicit saved
values take precedence over operator defaults, which take precedence over stock
values. Explicit API and full configuration-form choices remain supported.

Session persistence is separate from budgeting: selected-company setup defaults
it to false when absent and preserves an explicitly saved value. Configure
`persistSession=false` for this bridge because it rejects `--resume`.
Unconfigured companies retain stock behavior. The defaults endpoint still returns
only the adapter type, never private runtime paths. The authorized saved-agent
response retains its existing configuration contract. An automatic runner choice
uses company defaults; an explicit runner choice keeps its existing opt-out.

The bridge accepts any positive integer `--max-turns` and passes it unchanged as
native `max_iterations`. When omitted, it does not inject `max_iterations`, leaving
native Hermes budgeting in control. Zero, negative and noninteger values fail
closed. Paperclip's adapter timeout/grace settings own wall-clock supervision.

**Configuration migration:** remove `maxTurns` and `timeoutSeconds` from old runner
policy files; these obsolete keys are rejected, not silently ignored. Move desired
budgets to adapter `maxTurnsPerRun`, `timeoutSec` and `graceSec` (or company agent
defaults). They are defaults/explicit run settings, not runner-enforced ceilings.
No automatic configuration or existing-agent migration is performed.

## Preserved runtime behavior

- Managed-runtime bootstrap uses the configured installation home first, then the
  native home override switches to a mode-0700 disposable per-run home.
- Company skills are copied with size/count limits; hidden files and symlinks in
  the skills tree are excluded. Company SOUL.md/AGENTS.md are preserved.
- An explicit configuration subset preserves company behavior. Messaging/plugin
  lifecycle, memory/profile writes, telemetry, checkpoints, and fallbacks are off.
- `auth.shared_codex_auth_file` from company config is preserved; otherwise the
  company `auth.json` is selected. Credentials are not copied. This uses native
  shared-auth borrowing, whose resolver can refresh credentials: it is not a
  guarantee that the canonical auth file is never mutated.
- Run-scoped Paperclip environment reaches native secret scope and terminal
  passthrough. Required MCPs are eager and must report connected plus minimum
  inventory before inference; requested toolsets cannot omit required MCPs.
- Native max_iterations receives an explicit requested positive turn budget only. Partial,
  interrupted, failed, empty, or session-marker responses fail closed.
- Agent/MCP resources close and per-run homes are removed on normal/error paths.
  Known run/provider/company environment secrets are redacted from final output.

## Receipt evidence and acceptance

Receipts are exclusive mode-0600 JSONL files named by run UUID under `receiptPath`.
Only allowlisted native `tool.completed` callbacks are retained: company/agent/run
IDs, tool name, outcome, and UTC timestamp. Arguments, results, errors and customer
content are never retained. Unknown callback outcomes do not count as success;
write failures are latched because native callback dispatch can swallow exceptions.
Receipts are operational evidence, not tamper-proof audit against the service user.
Reusing an existing run UUID fails rather than overwriting evidence.

Ordinary tasks do not have to invoke every receipt tool. Add
`--require-read-receipts` only to an explicit acceptance task: it requires successful
completion receipts for **all** configured receiptTools. The operator must choose
read-only tools; tool naming alone does not establish read-only behavior. Remove
the flag after acceptance. A model-authored claim is not independent tool evidence.

`readiness` authenticates identity and performs real discovery when installed, but
does not resolve provider auth or call the model. It is not side-effect-free: MCP
processes start and the managed runtime may acquire leases. It is not the adapter's
`--version` probe and is not business-tool acceptance.

## Verification and release limits

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s integrations/hermes-company -p 'test_*.py' -v
```

These tests use synthetic identity/provider/model/module boundaries and temporary
fictional fixtures. They cover destination pinning, identity mismatch, receipt
filtering/failure, operator validation, projection, mandatory MCP inventory,
consecutive-run isolation, cleanup and native-constructor argument forwarding.
They **do not** qualify the current native Hermes installation, actual provider
auth, real MCP discovery/business reads, service execution conditions, or UI/hire
lifecycle. Historical qualification of an earlier operator-specific runner does
not transfer to this sanitized candidate. Native internal APIs can change.

Before activation, separately qualify the final executable interpreter and actual
Hermes API signatures, adapter argv/environment test, fresh authenticated run
identity, actual child credential passthrough, shared-auth resolution, mandatory
MCP discovery under service privilege restrictions, and a bounded real task with
read receipts and an authenticated result comment. Keep other agents paused until
approved acceptance; verify UI-created and hired agents independently. No live
acceptance or deployment is performed by this test suite.
