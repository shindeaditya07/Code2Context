# Secret Masking

**Status:** Phase 1.4. **Rules:** BR-SEC-01, BR-IN-05. **Spec:** FR-2, `mcp-tool-contracts.md` (masking is the last step of every tool).

## What it does

`mask_text(text) -> MaskResult(text, events)` in `services/api/masking/`.

- Replaces each secret with `[MASKED:<type>]`. Keeps the line count, so evidence line numbers still line up.
- `events` are `{type, count}` only. The secret value is never stored, logged or returned.
- Pure and synchronous. A non-`str` input raises `TypeError`; nothing is caught and ignored (fail closed).
- Idempotent: masking already-masked text changes nothing and reports no events.

## Detection, most specific first

| Type | Catches |
|---|---|
| `private_key` | PEM private key blocks. An unterminated block is masked to the end of the text. |
| `aws_access_key_id`, `github_token`, `slack_token`, `google_api_key`, `jwt`, `bearer_token` | Provider-shaped tokens |
| `url_credentials`, `jdbc_credentials` | Credentials embedded in a URL, and in an Oracle thin JDBC string |
| `credential_assignment` | Names such as password, secret, api key and token assigned a literal: quoted values, `key=value` lines in properties and YAML, parameters inside connection strings, and setter calls with a literal argument |
| `high_entropy` | Long base64-like tokens with digits, mixed classes and at least 4.0 bits per character |

## Known limits (be honest about them)

- **Recall is measured only against the synthetic fixture** (`tests/fixtures/secrets.jsonl`). The spec target is 100% on that fixture; it says nothing about secrets in real systems. Recheck on each reference system in Phase 3.
- A secret passed positionally, for example `getConnection(url, "user", "pass")`, is only caught if it is high-entropy.
- Bare hex strings of 32, 40 or 64 characters are treated as hashes (MD5, SHA-1, SHA-256) and left alone, unless they follow a key name.
- A password assigned from another variable or from a method call is left alone on purpose: that is code, not a literal. A secret held that way is not caught here.
- Short or low-entropy passwords after a key name are masked; short or low-entropy secrets without a key name are not.
- Personal data (BR-SEC-02) is not handled by this module.

## Fixtures

Secrets in the fixture are written as fragments and joined by the test, so no complete fake secret sits in the repository (secret scanners and GitHub push protection flag them). `tests/fixtures/benign.jsonl` holds code that must not be masked.
