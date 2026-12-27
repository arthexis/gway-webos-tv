# Select a paired TV by ID

Leave `GWAY_TV_TARGETS` unset for the original single-TV provider and schema.
When enabled, set it to an absolute owner-only directory (0700) outside the
checkout. Keep a private `targets.json` and one separate 0600 pairing file
per ID in that directory, e.g. `east.json` and `west.json`. Use distinct
pairings and replace the illustrative pins and models with trusted values.

```json
{
  "default": "east",
  "targets": {
    "east": {"model":"TV-A","pin":"1111111111111111111111111111111111111111111111111111111111111111","allow":["status"]},
    "west": {"model":"TV-B","pin":"2222222222222222222222222222222222222222222222222222222222222222","allow":["status","capture"]}
  }
}
```

Use `{"operation":"status","target":"west"}` on read. Omit the default
entry to require explicit selection. Unknown IDs never select another TV.
Only the chosen pairing is loaded. Address changes belong in its local
state. Pin or model changes require owner review. The ID targets is reserved.

Allow entries are exact operation names. Native `capture` and file-saving
`screen.capture` require separate grants and both require gateway
`gway:execute`. This policy limits the entire provider. Stdio carries no
trusted user identity. Enable only where every caller with the corresponding
gateway scope is authorized for those targets. Distinct caller permissions
require upstream enforcement. Never trust identity supplied in tool arguments.
