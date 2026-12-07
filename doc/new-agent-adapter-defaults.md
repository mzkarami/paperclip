# Company-scoped future-agent defaults

Set `PAPERCLIP_COMPANY_AGENT_DEFAULTS_FILE` to an operator-owned JSON file. Its top-level keys are exact company IDs, each mapping to `{ "adapterType", "adapterConfig" }`:

```json
{
  "00000000-0000-4000-8000-000000000001": {
    "adapterType": "hermes_local",
    "adapterConfig": {
      "hermesCommand": "/operator/bin/hermes-company-runner",
      "env": { "PAPERCLIP_HERMES_COMPANY_CONFIG": "/operator/config/company.json" },
      "maxTurnsPerRun": 20,
      "persistSession": false,
      "model": "operator-selected-model",
      "provider": "openai-codex"
    }
  }
}
```

The ID and paths above are synthetic examples; supply your own. No file or no exact company entry means stock behavior. There is no wildcard, tenant pin, migration, or instance-wide adapter override. Malformed selected configuration fails closed without exposing file contents. The file is read per request; replace it atomically and restrict write access to operators.

Allowed nonsecret configuration fields: `hermesCommand`, `model`, `provider`, `maxTurnsPerRun`, `timeoutSec`, `graceSec`, `persistSession`, `quiet`, and `env.PAPERCLIP_HERMES_COMPANY_CONFIG`. Unknown fields and other environment keys are rejected. Keep credentials and home policy in the separately secured runner configuration, not this file.

Create and hire use the adapter default when adapter and runner are omitted. For a new matching adapter, configuration fills missing fields only; explicit values and environment keys win. Choosing another adapter or an explicit runner prevents the overlay. Agent-authored host-command overrides are still rejected by existing guards: operator defaults are merged only after caller-supplied configuration passes those guards.

Setup creation uses the same behavior. A board switching an unfinished setup onto the default adapter gets missing defaults, including the UI's `runner: "auto"` selection (automatic resolution, not an explicit runner override). A concrete runner choice still suppresses that overlay. Ordinary existing-agent edits and unchanged manual setup adapters are not retrofitted. Completing a setup without adapter/configuration preserves saved choices. Existing approval and authorization gates remain in force.

For company-selected Hermes setup, initial creation lets the server fill explicit
operator defaults. Later saves preserve returned/saved budgets and fill missing
turn/timeout values using the stock serializer (currently 1000 turns and a scaled
timeout). Precedence is explicit saved/user values, then explicit operator
defaults, then stock values. Session persistence is not a budget: it defaults to
false for company-selected setup unless explicitly saved. The single-run company
bridge requires `persistSession=false` because it rejects resume. Its former
`maxTurns`/`timeoutSeconds` policy fields must be removed; use adapter budgets and
Paperclip timeout/grace supervision instead. This does not retrofit existing agents.

The authenticated company-scoped `GET /api/companies/:companyId/agent-defaults` returns only `{ "adapterType": string | null }`, never host configuration. The new-agent dialog uses this initial suggestion without replacing explicit/restored choices.

Hermes callers may explicitly request `inheritRuntimeFrom: "caller"`; same-company and same-adapter checks remain mandatory. Inheritance copies only runtime preferences, never command/home/env/session identity. Operator defaults supply the separately configured company launcher and pointer. Explicit configuration cannot be combined with caller inheritance, as for the existing native runner path.
