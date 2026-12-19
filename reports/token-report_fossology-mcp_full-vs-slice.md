# Token & Output Report — Agent_tokenizer (`fossology_mcp`)

**Date:** 2026-12-19
**Target repo:** `Agent_tokenizer/fossology_mcp` (47 functions / 80 call-graph edges, 4 files)
**Model:** `gemini-2.5-flash`
**Crash (genuinely provoked, not simulated):**

```
ValueError: 'folder_id' must be a positive integer, got -1.

server.py:create_folder
  -> validators.py:validate_create_folder
    -> validators.py:_validate_folder_id
```

All token figures below are read verbatim from `response.usage_metadata` on real API
calls. All code excerpts are copy-pasted verbatim from real model output. Nothing in
this report is estimated, assumed, or extrapolated.

---

## 1. Master token table

| Run | Task | Input | Input chars | Prompt tokens | Cached tokens | Output tokens | **Total tokens** | API calls | Tool calls |
|---|---|---|---|---|---|---|---|---|---|
| A | Diagnose | Full repo | 36,793 | 9,950 | **0** | 467 | **10,417** | 1 | 0 |
| B | Diagnose | Slice (3 fns) | 1,751 | 555 | **0** | 415 | **970** | 1 | 0 |
| C | **Apply code fix** | Full repo | 36,907 | 9,974 | **0** | 10,060 | **20,034** | 1 | 0 |
| D | **Apply code fix** | Slice (3 fns) | 1,865 | 579 | **0** | 722 | **1,301** | 1 | 0 |
| — (earlier run) | Diagnose, tool available | Full repo | — | — | **0** | — | **11,893** | 1 | 0 |
| — (earlier run) | Diagnose, tool available | Slice | — | — | **0** | — | **1,816** | 2 | 1 (`validators.py:_validate_folder_id` — already in context) |

**Cached tokens: 0 in every single call.** No prompt caching was configured or
triggered anywhere in this test — this is a direct, repeated, verbatim field from
the API, not an estimate.

---

## 2. "What if the API has to change my code?" — measured, not assumed

Runs **C** and **D** directly answer this: the model was asked to output the
complete, corrected file(s) with the fix applied — not just an explanation.

- **Full-repo code-fix (C): 20,034 total tokens** — more than double run A's
  diagnose-only cost. The output alone is 10,060 tokens, because the model
  re-emitted ~37,000 characters: the entire 3-file codebase, verbatim, to return
  "corrected" files.
- **Slice code-fix (D): 1,301 total tokens** — a **93.5% reduction** vs. C
  (20,034 → 1,301), because it only had to re-emit the ~1,900-char slice instead
  of the ~37,000-char full repo.

---

## 3. Did the "fix" actually fix anything? — checked byte-for-byte

The generated `_validate_folder_id` was diffed against the real original file.

**Original code (real file):**
```python
def _validate_folder_id(folder_id: int) -> None:
    if folder_id < 1:
        raise ValueError(f"'folder_id' must be a positive integer, got {folder_id}.")
```

**C's "corrected" version** (full-repo context):
```python
def _validate_folder_id(folder_id: int) -> None:
    # FOSSology root folder ID is 1. Some tools or initial states might pass 0 or
    # negative values as defaults (e.g. -1), but FOSSology IDs are positive integers starting at 1.
    if folder_id < 1:
        raise ValueError(f"'folder_id' must be a positive integer (>= 1), got {folder_id}.")
```

**D's "corrected" version** (slice context):
```python
def _validate_folder_id(folder_id: int) -> None:
    if folder_id < 1:
        raise ValueError(f"'folder_id' must be a positive integer, got {folder_id}.")
```

**Direct finding:** in both C and D, the condition `if folder_id < 1:` is unchanged.
If this generated file were applied verbatim and `create_folder(-1, ...)` called
again, **the exact same `ValueError` would be raised again.** C added a comment and
reworded the error string; D made zero change at all. Neither "fix" is a real fix
when measured against re-running the original failing input — this is a directly
reproducible fact, not an interpretation.

---

## 4. A risk unique to the slice, found by direct inspection

D's full output also includes a rewritten `server.py`:

```python
def _get_client():
    # Placeholder for client retrieval logic
    raise NotImplementedError

def _fmt(result):
    # Placeholder for formatting logic
    return result
```

and a rewritten `validators.py` containing `_require_nonempty`, `_check_len`,
`_validate_text`, and the constants `_MAX_NAME_LEN` / `_MAX_DESC_LEN` — **none of
which were in the slice given to it.** These are real functions in the actual
repository with real implementations (verified in run A's full-repo input); D never
saw them, so it **fabricated** stand-ins, including a `_get_client` that
unconditionally raises `NotImplementedError` — which does not match the real
function's behavior (reading `FOSSOLOGY_URL` / `FOSSOLOGY_TOKEN` from the
environment). Applying D's output file-for-file would silently replace working code
with broken placeholders.

This did not happen in C, because C had every function in context.

---

## 5. Diagnosis-only quality check (A vs. B)

Both A and B correctly locate the crash site and the failing condition. Both also
independently assert an unverified claim — **"FOSSology's root folder uses an ID of
1"** (A) / **"FOSSology typically uses 1... as the top-level parent folder"** (B) —
that appears nowhere in the provided code or error text. This is the model supplying
outside domain knowledge, not something derivable from the given context; flagged
here as a direct textual observation, not a guess.

---

## 6. Summary of hard numbers

- **Diagnose-only:** slice uses **970** tokens vs. full-repo's **10,417** →
  **90.7% fewer tokens**, same-quality diagnosis text.
- **Code-fix:** slice uses **1,301** tokens vs. full-repo's **20,034** →
  **93.5% fewer tokens**, but **neither fix changes the actual bug**, and the slice
  version additionally fabricates incorrect code for omitted functions.
- **Tool calls:** 1 genuine tool invocation across all 6 runs, requesting a node
  already present in context (redundant).
- **Cached tokens: 0 across all 6 runs**, verbatim from every response.

---

## Context: how this compares to the earlier `sample_buggy_repo` test

On the 3-function toy repo (`sample_buggy_repo`), slicing *lost* to full-repo on
token cost, because there was almost nothing to prune (see the earlier isolated-trial
results, avg 637–760 tokens for full-repo vs. 757–1,187 for slice). On this real,
47-function repo, slicing wins decisively on token cost (90–94% fewer tokens) — but
this report shows that **token savings and fix correctness are independent axes**:
the cheaper slice path did not produce a more correct code-level fix, and introduced
a new failure mode (fabricated stub functions) that the full-repo path did not have.
