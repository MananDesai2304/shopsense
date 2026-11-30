---
name: api-conventions
description: ShopSense API conventions for FastAPI routes, response envelopes
  and errors. Use when adding or changing endpoints in apps/api.
user-invocable: true
---
# API conventions

- Every response uses the envelope `{data, meta, error}`. Never return a bare list.
- On success `error` is null. On failure `data` is null and `error` has `code` and `message`.
- Route paths are plural nouns: `/products`, `/products/{product_id}`.
- Every new route gets a test in `apps/api/tests/` covering success and one error case.

