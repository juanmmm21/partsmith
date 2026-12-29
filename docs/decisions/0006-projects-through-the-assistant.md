# 0006. Projects are planned through the person's assistant, in small changes

## Context

The document of ADR 0003 was only useful to the tests. Someone has to be able to ask for a project in a chat, change their mind next week and see what that breaks. The document of a real project takes several thousand words, too many to repeat for every change.

## Decision

- **The assistant decides, partsmith keeps and checks.** The MCP server gains tools to start a project, change it, open it, draw it and go back. There is no model inside, as with parts.
- **Changes are small.** An entry that is already there changes only in the fields that arrive. The answer brings what is different, what is wrong and which checks were done again, not the whole document.
- **Every change is a new version**, in a file that is never written again. Going back adds another version. Two changes at once cannot overwrite each other: the second one is refused.
- **What is not checked is named in every answer**, next to what is. A project without errors has only passed the checks that exist.
- **The guide is generated** from the types and from an example that the tests check. The tools take the document as plain data: its full schema in every conversation would cost more than reading the guide when it is needed.
- **The web page shows and does not plan.** It draws the assembly, moves the joints, shows the checks and goes back to an earlier version. The server describes bodies, joints and shapes once, and the page places them, so a slider does not wait for an answer. A test compares both drawings.

## Consequences

A large project can have more poses than there is time to look at. The assembly stage has a limit for all of them, and says which pairs of bodies were left out.
