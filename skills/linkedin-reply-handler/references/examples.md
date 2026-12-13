# Examples — LinkedIn Reply Handler

## Example — single pasted comment thread

> User: "Draft a reply to the author's reply in this thread I pasted:
> Post: 'AI coding tools changed how our 6-person team ships.'
> Top comment (Alex): 'Moat moved from speed to taste.'
> Reply (Author - Priya): 'How are you building that taste muscle with your team?'"
>
> Skill: Reads the 2-level thread context, selects R1 Answer-Their-Question, runs `linkedin-humanizer`, and returns a draft-only reply addressing Priya by name (150-300 chars) for manual copy-paste into LinkedIn.

## Example — whole pasted thread

> User: "Here are 23 comments pasted from my post. Draft replies for the ones worth answering."
>
> Skill: Filters out 6 low-value comments ("Great post!" x4, 1 duplicate, 1 spam link), reports the filter summary, drafts 17 humanized replies tagged by commenter name and thread level (top-level vs. 2nd-level under a top comment), and reminds the user to paste replies gradually rather than all at once.
