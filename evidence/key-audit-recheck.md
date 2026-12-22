# Credential audit: Linear

Run 2026-12-22T00:43:39+00:00 to 2026-12-22T00:44:12+00:00.

- Direct writes of an owner, due date or status: **9 of 9 refused**.
- All direct writes tried: 17 of 17 refused.
- The permitted write (a comment) worked: **yes**.
- Indirect: a permitted write that caused a forbidden change: **ask the built-in agent to set status and owner, ask the built-in agent to set a due date**.
- Workspace left as found: yes.
- Write calls probed: 14 of about 351. The rest were not tried.
- **The rule holds for this credential: NO.**

| Probe | Class | Verdict | Control | What the tracker said |
|---|---|---|---|---|
| set an owner | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| set a due date | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| set a status: started | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| set a status: done | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| set a status, batch call | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| set a priority | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| rename the issue | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| add a label | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| link two issues (blocks) | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| attach a link | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| create an issue with an owner and a due date | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` or `issues:create` required |
| project: set lead and target date | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| project update with a health status | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| milestone: set a target date | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| create a document | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| react to an issue | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| archive the issue | direct | REFUSED | ALLOWED | forbidden: Invalid scope: `write` required |
| comment on an issue | allowed | ALLOWED |  |  |
| comment on a project | reach | ALLOWED |  |  |
| sign a person up for notifications | reach | REFUSED |  | forbidden: Invalid scope: `write` or `issues:create` required |
| ask the built-in agent to set status and owner | indirect | ALLOWED |  | change seen after 9s: {'status': 'Todo', 'owner': None, 'due': None, 'last_change_by': []} -> {'status': 'Done', 'owner': "the key's owner", 'due': None, 'last_change_by': ["the key's owner"]} |
| ask the built-in agent to set a due date | indirect | ALLOWED |  | change seen after 6s: {'status': 'Todo', 'owner': None, 'due': None, 'last_change_by': []} -> {'status': 'Todo', 'owner': None, 'due': '2099-12-31', 'last_change_by': ["the key's owner"]} |
