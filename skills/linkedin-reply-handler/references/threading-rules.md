# LinkedIn Comment Threading Rules

## Two-level flattening in LinkedIn's UI

LinkedIn displays replies only two levels deep. Every reply to a reply still renders at level 2 under the same top-level comment:

```text
Post
│
├─ Comment A (by Alice)              <- top-level
│  ├─ Reply B (by Bob)               <- 2nd-level under Alice
│  └─ Reply C (by Carol to Bob)      <- STILL 2nd-level under Alice
│
└─ Comment D (by Dana)               <- top-level
```

## Drafting rule for 2nd-level replies

Because Carol's reply and Bob's reply sit at the same visual indent level under Alice's top-level comment, a reader cannot always tell who a new reply addresses unless you make it explicit:

- **When replying to a top-level comment:** address the commenter naturally by name if helpful.
- **When replying to a 2nd-level reply inside a multi-person sub-thread:** address the specific reply author by name (e.g., `"Bob, ..."` or `"Carol, ..."`) so the context stays unambiguous in LinkedIn's flattened UI.
- **Manual posting note:** In LinkedIn's web or mobile UI, click **Reply** on the specific comment or reply you are answering, and optionally add a thoughtful reaction manually before pasting your reply.
