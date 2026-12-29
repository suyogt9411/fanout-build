# Qoder session API — verified shapes for fan-out

All of this was read live on 2026-12-28 from `mcp_get` schemas, `manage_app_setting
describe/invoke`, and one throwaway worker session that was created, supervised, made
to write a file and archived. Tool IDs are fully-qualified; call them through
`mcp_call({toolName, arguments})` when they are not exposed directly.

## Lifecycle receipts

Create (omit `workspaceId` to inherit the calling session's execution location):

```json
{"toolName":"mcp__builtin__create_chat_session",
 "arguments":{"prompt":"<child prompt from fan.py dispatch>",
              "title":"fan 20261228-174258-app T01",
              "callbackMode":"supervise"}}
→ {"kind":"qoder.chatSession.created","sessionId":"ed03d9f3-ae60-507d-a2ba-9368333cc7e1"}
```

The receipt carries **no** `sessionRef`. Build one from `list_chat_sessions` if you need
to target a peer endpoint; never invent `authorityEndpointId`.

Wait (also usable as a one-shot status snapshot with `timeoutMs:0`, max 8 ids):

```json
{"toolName":"mcp__builtin__wait_chat_sessions",
 "arguments":{"sessionIds":["<id>"],"timeoutMs":20000}}
→ {"kind":"qoder.chatSessions.waited","outcome":"turn_completed","runtimeState":"ready",
   "revision":43,"activeTurnId":null,"queuedTurnCount":0,"pendingInteractionCount":0,
   "backgroundAgentCount":0,"backgroundProcessCount":0,
   "lastAssistantText":"CWD=C:\\repos\\api\nWRITE=ok"}
```

`outcome` values: `turn_completed`, `idle`, `needs_attention`, plus failure/interrupted.
`turn_completed`/`idle` describe execution state, not acceptance of the work — validate
with the handoff file (`fan.py done`).

Archive (the agent-facing cleanup route; batching ≤50):

```json
{"toolName":"mcp__qoder-settings__manage_app_setting",
 "arguments":{"action":"invoke","key":"chat.sessions","operation":"archive",
              "params":{"sessionIds":["ed03d9f3-ae60-507d-a2ba-9368333cc7e1"]}}}
→ {"ok":true,"result":{"kind":"chat-sessions-archived",
                       "results":[{"sessionId":"ed03d9f3…","status":"archived"}]}}
```

Verified on a **running** session: archive stopped it and released it in the background;
`list_chat_sessions {archived:true}` then showed `runtimeState:"cold"`, `archived:true`.
The calling session and its owning main session are auto-skipped, so the main chat can
never archive itself by accident.

## Execution-location facts

- Sessions not bound to a Workspace each get their own folder
  `~/Documents/Qoder/<date>/<first-8-of-sessionId>/`. The probe child ran in
  `…\ed03d9f3` while its parent ran in `…\f0919b72`.
- Despite separate cwds, the child wrote `HANDOFF-OK` to the parent's folder through an
  absolute path. Absolute paths are therefore a valid cross-session transport even
  without a shared Workspace. Prefer a real Workspace anyway: relative tooling, test
  runners and venvs all assume one root.
- `workspaceId:null` is **not** "unspecified": it mints a new system-managed folder and
  drops the source roots. Omit the field to inherit.
- `deviceId` is only valid together with `workspaceId:null`, must come from
  `list_devices`, and a `local-ipc` CLI entry is not a device.
- A peer session's `sessionId` works with read/wait/send/stop. Peer callbacks travel the
  same connection: unreachable device ⇒ delayed callbacks, never rerouted.

## The read window is bounded (why handoffs are files)

`read_chat_session` returns a *bounded snapshot*, not a transcript. The numbers below are the live
input schema, re-read from `mcp_get` rather than remembered, and they are the reason `fan.py` folds
`handoff/<id>.md` off disk instead of reading the worker's chat:

| Field | Schema | Consequence for a fold |
| --- | --- | --- |
| `turnLimit` | integer 1-20, **"Defaults to 5"** (20 with `voiceSessionId`) | a worker that kept writing past 5 user turns is not in the window |
| `maxOutputCharsPerItem` | integer 200-8000, **"Defaults to 2000"** | each message and each included tool output is cut at that budget; the cap is 8000 even when asked |
| `includeToolOutputs` | **"Defaults to false; tool names and statuses are always returned"** | the Write/Edit calls that produced the deliverable are absent unless requested, and then bounded |
| `projection` | `olderContentUnavailable` when earlier content lies outside the synced copy | a short read is not evidence the worker said little |

The doc string states it directly: *"Messages and optional tool outputs may be truncated. Preserve
these source limits when reporting findings."* So a deliverable folded through this call can lose a
`FILES:` path or a `NOTES:` line and still look complete. The ceiling is arithmetic too: five turns
at two thousand characters is the order of a few kilobytes, which is why `FOLD.md` is sized in the
same range and the worker's real output is expected on disk.

Read the window to follow *conversation* — a question, a blocker, a permission prompt. Read the
handoff file to fold *work*. `tools/demo.py` measures both sides of that split on every run and
`docs/demo-stats.json` keeps the byte counts.

## chat.sessions operations and agent executability

From `manage_app_setting describe chat.sessions`. `available:true` +
`agent.executable:true` means you can invoke it; the rest are human-UI only.

| Operation | Agent | Note |
| --- | --- | --- |
| `getState` | yes | title, sidebar state, revision, available actions |
| `rename` | yes | conditional on the observed title; fails if it changed |
| `setGlobalPinned`, `setWorkspacePinned` | yes | |
| `listGroups`, `createGroup`, `setSidebarGroupMembership` | yes | custom sidebar grouping |
| `getModels` | yes | returns `modelKey` values; never infer one from a display name |
| `archive` | **yes** | the cleanup route for fan-out |
| `create` | no | use `create_chat_session` instead |
| `createEmpty`, `fork`, `editAndResend`, `setModel`, `setPermissionMode` | no | |
| `createSideChat`, `cleanupSideChat`, `continueSideChat`, `addSideChatResponse`, `referenceSideChat`, `reference` | no | Side Chat is a human feature |
| `restore`, `delete`, `removeLocalCopy`, `retryRemoteStopResume`, `updatePresentation`, `sendMessage` | no | |

`chat.sessions delete` is registered but `available:false`, and its prerequisites demand
a human choosing the target in the sidebar/header/archive settings and confirming
permanent deletion each time. `archive.tab` (`refresh`, `deleteResults`) and
`archive.taskGroup` (`restore`, `delete`) are also `agent.executable:false`. So:
agent archives, human deletes. Do not go looking for a file-level shortcut in Qoder's
app data — that is the shadow store, not the authority, and `delete` on the authority is
the only safe path.

## Settings you may read, never write

```json
{"action":"get","key":"chatSession.nestedDelegationEnabled"}
→ {"value":false,"writable":false,
   "note":"Agent 仅可读取；在设置 > 实验功能手工修改。…"}
```

Observed `false` on 2026-12-28 (revision `47c1abd7…`). With `false`, a worker cannot
create sessions at all, so the "no further delegation" clause in the child prompt is
belt-and-braces. With `true` (operator enabled it) there is no depth limit — keep the
clause, or one runaway worker forks a forest.

`chat.conversationNavigation` also exposes human-ish UI ops (`open`, `scrollToLatest`,
`continueInNewChat`, `startNewTask`); none of them move code between sessions.

## Supervision callbacks

`callbackMode:"supervise"` on create or send notifies on: permission decision, user
question, turn completion, failure/interrupt. For the first two, the callback supplies an
`interactionRef` — pass it verbatim to `respond_chat_session_interaction` with
`type:"permission"` + `decision:"allow"|"deny"`, or `type:"userQuestion"` +
`indexedAnswers:[…]` in question order. Return values: `applied`, `expired`,
`target_terminal`. Callbacks are best-effort: if one is overdue, take a
`timeoutMs:0` snapshot instead of assuming the worker is done or dead.

## Polling discipline

`wait_chat_sessions` blocks this turn and returns when **any** target changes state, so
8 ids per call is the batch unit. Prefer one `timeoutMs:0` snapshot per suspected stall.
Every snapshot response lands in the main context; 20 polls of 8 sessions cost more
than the transcripts you were avoiding.

## Error codes seen

| Code | Meaning | Move |
| --- | --- | --- |
| `STALE_CURSOR` | catalog changed while paging | restart without `cursor`, dedupe ids; not an empty list |
| `CHAT_SESSION_CONFLICT` | `wait_chat_sessions` on an id you already archived | expected: archive is terminal for observation. Confirm with `list_chat_sessions {archived:true}` |
| `CONFIG_SIDEBAR_SESSION_UNAVAILABLE` | `chat.sessions/getState` with a non-catalog id (e.g. `"self"`) | use a real `sessionId` from `list_chat_sessions` |
| `archived` list shows `runtimeState:"cold"` | history retained, runtime released | restore needs the human Archive tab |

## Re-verifying before a run

Schemas move, so check them instead of trusting this file.

- `mcp_get({toolName:"mcp__builtin__create_chat_session"})` → live argument schema.
- `mcp_call({toolName:"mcp__qoder-settings__manage_app_setting", arguments:{
  action:"describe", key:"chat.sessions", operation:"archive"}})` → live `inputSchema`
  plus `available` and `agent.executable`. Add `operation:"delete"` to watch it report
  `available:false`, `agent.executable:false`.
- `mcp_call({toolName:"mcp__qoder-settings__manage_app_setting", arguments:{
  action:"describe", key:"chat.sessions"}})` → every operation with its executability.

One moved field (like `create` returning no `sessionRef`) silently breaks a run, so
re-run these at the start of a fan-out rather than mid-run.
