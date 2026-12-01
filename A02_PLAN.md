# Task A-02: Vault v2.1 Envelope Encryption, Session-Bound Handles & Sole-Decrypt Hydrator

**Status**: STARTING  
**Branch**: `feature/dev-a/a02-vault-envelope-hydrator`  
**Base**: `integration` commit `0f8425c`  
**Responsible**: Dev A

---

## Objective

Upgrade `src/cloakroom/vault/` to v2.1 specifications:
1. **Envelope Encryption**: OS Keychain Master Key (MK) wraps per-vault Data Encryption Keys (DEKs)
2. **Session-Bound Handles**: Per-session `issued_handles` tracking with uniform `UNKNOWN_HANDLE` rejection
3. **Sole-Decrypt Hydrator**: `src/cloakroom/vault/hydrator.py` as the only decryption caller
4. **Fail-Closed Missing-Key Startup**: Raise `VaultError` if keychain MK absent (never auto-generate)
5. **Rotation & Export**: `rotate_keys()`, `export_backup()`, `purge_older_than()`

---

## Implementation Plan

### Phase 1: Envelope Encryption Architecture

**Files to modify:**
- `src/cloakroom/vault/_keychain.py`: Dedicated Ledger Signing Key (separate from Vault MK)
- `src/cloakroom/vault/_owner.py`: No changes needed initially
- `src/cloakroom/vault/storage.py`: 
  - Add `vault_state.wrapped_dek` column
  - Add envelope wrapping/unwrapping logic
  - Implement `rotate_keys()` and `export_backup()`

**Tests:**
- `tests/unit/test_vault_v2.py`: Property tests for envelope rotation
- `tests/security/test_vault_storage.py`: Keychain integration and fail-closed startup

### Phase 2: Session-Bound Handle Validation

**Files to modify:**
- `src/cloakroom/vault/engine.py`:
  - Add `issued_handles: dict[str, set[str]]` per-session tracking
  - Implement `validate_session_handles(session_id, tokens) -> list[HandleMetadata]`
  - Return uniform `UNKNOWN_HANDLE` for unrecognized tokens (zero existence oracle)

**Tests:**
- `tests/unit/test_vault_v2.py`: Handle validation and existence oracle enforcement
- `tests/security/test_vault_storage.py`: Handle collision and replay attack tests

### Phase 3: Sole-Decrypt Hydrator Gate

**Files to create:**
- `src/cloakroom/vault/hydrator.py` (new):
  - Implement `HydratorPort` from `src/cloakroom/ports/vault.py`
  - Sole caller of `vault.decrypt()`
  - Verify `hydrated_payload_hash` via constant-time comparison
  - Return hydrated args or fail-closed `BlockedRestore`

**Files to modify:**
- `src/cloakroom/vault/storage.py`: Extract decryption to public method (for hydrator only)
- `src/cloakroom/cloak/engine.py`: Import `HydratorPort` from ports

**Tests:**
- `tests/security/test_vault_storage.py`: Hydrator constant-time checks and hash verification
- `tests/unit/test_vault_v2.py`: Handle validation through hydrator

### Phase 4: Integration Tests & Verification

**Files to create:**
- `tests/unit/test_vault_v2.py`: 50+ tests covering:
  - Envelope encryption (wrap/unwrap DEK)
  - Key rotation (re-wrap without entity row changes)
  - Export/import with Argon2id + AES-256-GCM
  - Session handle validation and existence oracle
  - Hydrator constant-time digest verification
  - Fail-closed missing-key startup

**Tests to run:**
- `uv run pytest tests/unit/test_vault_v2.py -W error -v`
- `uv run pytest tests/security/test_vault_storage.py -W error -v`
- `uv run pytest tests/unit/test_cloak_pipeline.py -W error -v` (regression)

---

## Key Design Decisions

### 1. Two-Key System (Vault MK + Ledger Signing Key)

**Why separate?**
- Vault MK: Encrypts/decrypts entity data (high sensitivity)
- Ledger Signing Key: Signs WAL chain (separate audit concern)
- Prevents single-key compromise from affecting both concerns
- Keychain items have separate names: `cloakroom.vault.master_key` vs. `cloakroom.ledger.signing_key`

**Implementation:**
- Both stored in OS Keychain via `_keychain.py`
- Each has its own rate-limiting and operation timeout
- Rotation of Vault MK doesn't require Ledger Signing Key change

### 2. DEK Wrapping (MK → DEK Chain)

**Current** (before A-02):
```
MK (in Keychain) -> Plain DEK (in memory) -> Encrypt entity rows
```

**After A-02:**
```
MK (in Keychain) -> Wrapped DEK (in vault_state.wrapped_dek) -> Decrypt on-demand
                                                               -> Sole caller: HydratorPort
```

**Why DEK in DB?**
- Vault can be transported/backed up with wrapped DEK
- MK stays only in Keychain (never persisted)
- Rotate MK → re-wrap DEK in-place (no entity row rewrites)

### 3. Session-Bound Handles (Existence Oracle Prevention)

**Problem:**
- Attacker requests `validate_session_handles(session_id="X", tokens=["[ACCT_1]", "[ACCT_2]", ...])`
- If we return `{[ACCT_1]: metadata, [ACCT_2]: error}`, we leak which handles exist

**Solution:**
- Per-session `issued_handles: dict[str, set[str]]` stores tokens minted in that session
- `validate_session_handles()` returns uniform `UNKNOWN_HANDLE` for all unissued tokens
- Attacker learns nothing about which tokens are valid elsewhere
- Rate-limiting alerts on too many failed lookups (optional in Core MVP, mandatory in v1.0)

### 4. Hydrator Sole-Decrypt Invariant

**Contract** (enforced by `.importlinter`):
- Only `src/cloakroom/vault/hydrator.py` may call vault decryption
- No other module imports `decrypt()` or `_decrypt_entity()`
- All restoration flows through `HydratorPort.hydrate_verified()`

**Verification:**
- Constant-time comparison of `SHA-256(canonical_json(hydrated_args))` vs. expected hash
- If mismatch: return `BlockedRestore(VAULT_UNAVAILABLE)` without leaking difference
- Prevents decryption oracle attacks

---

## Testing Strategy

### Unit Tests (45+ tests in `test_vault_v2.py`)

**Envelope Encryption (12 tests):**
- DEK wrap/unwrap with various MK states
- Keychain MK retrieve and cache timeout
- Fail-closed on missing MK (never auto-generate)
- DEK rotation (atomic re-wrap)

**Session Handles (15 tests):**
- Issue handle to session A, verify not visible to session B
- Reject unissued handles with uniform error
- Handle collision detection
- Concurrent session independence

**Hydrator (12 tests):**
- Hash verification with property-based mutation testing
- Constant-time comparison implementation
- Round-trip encrypt → hydrate → decrypt
- Block unverified payloads

**Export/Purge (6 tests):**
- Argon2id + AES-256-GCM backup creation
- Import backup (verify password + integrity)
- Purge old entries (timestamp-based retention)

### Integration Tests (`test_cloak_pipeline.py` regression)

- End-to-end cloak → encrypt → restore flow
- Existing tests must pass without modification
- Confirm vault upgrade is transparent to pipeline

### Security Tests (`test_vault_storage.py` harness)

- Tampered encrypted data detection
- Keychain MK compromise scenarios
- Session isolation under concurrent access

---

## Files Created

```
src/cloakroom/vault/hydrator.py          (120 LOC) - HydratorPort implementation
tests/unit/test_vault_v2.py              (350 LOC) - Envelope + handles + hydrator tests
```

## Files Modified

```
src/cloakroom/vault/storage.py           (~300 LOC changes)
  - Add wrapped_dek column to vault_state table
  - Implement envelope wrap/unwrap
  - Add rotate_keys(), export_backup(), purge_older_than()
  - Extract public decrypt method for hydrator
  
src/cloakroom/vault/_keychain.py         (~100 LOC changes)
  - Add dedicated Ledger Signing Key retrieval
  - Separate keychain item names (vault.master_key vs ledger.signing_key)
  
src/cloakroom/vault/engine.py            (~80 LOC changes)
  - Add issued_handles per-session tracking
  - Implement validate_session_handles()
  - Connect to HydratorPort
```

---

## Success Criteria

✅ **Envelope Encryption:**
- DEK stored encrypted in DB (wrapped by MK from Keychain)
- `rotate_keys()` succeeds without entity re-encryption
- Missing Keychain MK causes fail-closed startup

✅ **Session Handles:**
- `validate_session_handles()` rejects unissued tokens uniformly
- Different sessions see independent handle spaces
- Handle lookup rate-limiting can be added without breaking existing code

✅ **Hydrator:**
- Only `hydrator.py` imports vault decryption
- `lint-imports` confirms sole-decrypt invariant
- Hash verification prevents tampered payload admission

✅ **Testing:**
- 50+ unit tests pass (100% branch coverage on hydrator and envelope logic)
- Existing cloak pipeline tests pass (regression verification)
- No external dependencies added (stays zero-torch)

✅ **Documentation:**
- LIMITS.md updated with envelope encryption guarantees (deferred to end of A-02)
- Hydrator sole-decrypt contract documented in ports/vault.py docstrings

---

## Execution Order

1. **Day 1**: Implement `src/cloakroom/vault/storage.py` envelope wrapping + tests
2. **Day 1**: Implement `src/cloakroom/vault/hydrator.py` + constant-time verification
3. **Day 2**: Implement session-bound `validate_session_handles()` + tests
4. **Day 2**: Key rotation, export/purge functions + tests
5. **Day 3**: Integration tests + regression verification
6. **Day 3**: Final polish, LIMITS.md update, prepare PR

---

## Blockers & Dependencies

- **A-01 must merge first**: A-02 depends on escaping functions (even if not used immediately)
- **No external dependencies**: Argon2id via existing `password-validator` or add minimal `argon2-cffi`
- **SQLite schema migration**: Need careful upgrade path for existing vaults (covered in startup logic)

---

## Deferred to v1.1

- Vault key escrow (backup to external service)
- Hardware security module (HSM) support
- Multi-user key derivation (PBKDF2 + user password)
- Vault clustering / distributed key management

