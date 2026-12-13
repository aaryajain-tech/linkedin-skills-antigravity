# Examples — LinkedIn Hook Extractor

## Example (manual paste)

> **User:** "Analyze this post I pasted:
> 'Every B2B software company is building an agentic version of their product.
>
> Three shifts are forcing it:
> 1. Buyers want outcomes, not another dashboard.
> 2. Seat pricing collapses when headcount shrinks.
> 3. Support teams expect workflows to run end-to-end.
>
> Seen this play out in your market yet?'"

> **Output:**
> - **Formula:** F10 Contrarian + Historical / Market Shift (primary) with structural list (F5/F1 elements).
> - **Hook (first 210 chars):** "Every B2B software company is building an agentic version of their product."
> - **Body:** bold market claim -> 3 numbered forcing functions -> short direct close
> - **Close:** topic-specific closing question inviting practitioner examples
> - **Blank template:**
>   ```text
>   Every {category} is moving toward {concrete shift}.
>
>   {N} forces are driving it:
>   1. {Buyer/market pressure 1}
>   2. {Economic shift 2}
>   3. {Operational reality 3}
>
>   {Topic-specific closing question}
>   ```
> - **Cautions:** Clean structure; when filling the template, add at least one concrete number with a named referent or first-hand example so it does not read abstract.
