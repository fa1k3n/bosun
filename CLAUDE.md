# Working rules

Bosun: what an IT organisation runs so its teams can work with AI agents, and what their people use to follow their jobs. Its purpose, beside `wb` (fa1k3n/watchbill), the VS Code extension (fa1k3n/watchbill-vscode) and the First Mate (fa1k3n/first-mate), is in [README.md](README.md#its-purpose-beside-wb-the-extension-and-the-first-mate). How the work is run is as in fa1k3n/watchbill, `docs/working.md`, unless this file says otherwise.

- Every issue is held to Bosun's purpose and its test: one that fails it goes to `wb`, the extension or the First Mate, or is closed. Only the owner changes the purpose (#135).
- Bosun calls `wb` and holds no rule of the work. A decision about the work (hold a plan, answer, accept, start a role) is `wb`'s and the extension's; an operation on processes and machines (hold a queued job, stop and requeue, backends, slots, resources) is Bosun's. The owner decided this on 2026-12-13.
- Bosun never starts a model itself (#143). It runs commands: `wb start`, whose runner the organisation's policy decides, builds, and a person's own commands. No line of Bosun's code starts `claude` or another model.
