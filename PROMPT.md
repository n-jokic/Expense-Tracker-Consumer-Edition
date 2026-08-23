# Original planning request (verbatim)

Do a code review; 

Think about how the LLM application can be improved in this app -- i was thinking of having a possibility of using the LLM to generate custom dashboard panels?

I think we can improve OCR by using OvisOCR2 -- Finds similar specialized models with small footprint which we can integrate into this app; I want to lean heavy into local ML side.

The dashboard certainly could use a touchup -- make suggestions for the UI overhaul of the whole app.

The mobile app side needs review as well, did we pick a right framework? 

Review the financial logic, does it make sense (0 sum game under and allocated/unallocated funds split)

I think we need to have a monthly/quarterly/yearly filter -- in general a way to filter which data gets displayed.

When initially setting up the app I think we need to enable to the used how to input initial data with ease (unallocated funds/loans/savings/stock holdings etc...)

Stock holdings section needs a major overhaul, the travel section could use a touch-up. 

Make a detailed plan where you specify what needs to  be changed, files impacted and what are the criteria for success. 

Plan needs to be braked up into smaller chunks that can be implemented in sequence.

Don't leave any ambiguity -- ask me for clarifications if you are not sure about intent or need to lock to a decision. 

Flag any bugs/issues that you find. 

Use the following: 

PROMPT.md

This contains the entire original prompt verbatim.

And:

STATE.md

This gets continuously updated with things like:

Current mission

Current phase

What has already been completed

What is still TODO

Important decisions

Files changed

Tests run

Blockers

Exact next action

Update  STATE.md after every major step. 

Also use: 

DECISIONS.md

That stores architecture decisions, alternatives considered, and why specific approaches were rejected.

So the pattern becomes:

PROMPT.md     → What am I supposed to do?
STATE.md      → Where am I right now?
DECISIONS.md  → Why did we choose this approach?
git diff      → What have I actually changed?

# Implementation request (verbatim)

Please implement this plan. Use Luna agents as workhorses, make their scope limited and focused. You are an orhistrator, focus on architetural decisions. Work on mobile app is not fully finished in the latest commit -- you can finish what has left, the progress in documented in mobile/plan.md 

Use the following: 
PROMPT.md
This contains the entire original prompt verbatim.
And:
STATE.md
This gets continuously updated with things like:
Current mission
Current phase
What has already been completed
What is still TODO
Important decisions
Files changed
Tests run
Blockers
Exact next action
Update  STATE.md after every major step. 
Also use: 
DECISIONS.md
That stores architecture decisions, alternatives considered, and why specific approaches were rejected.
So the pattern becomes:
PROMPT.md     → What am I supposed to do?
STATE.md      → Where am I right now?
DECISIONS.md  → Why did we choose this approach?
git diff      → What have I actually changed?
