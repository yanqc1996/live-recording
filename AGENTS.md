# Local release preferences

- After code changes, commit and push the changes to the tracking remote branch.
- Package and replace the installed app only when the user requests it.
- When the user asks to replace/update the local app, proceed even during recording: build and test first, then safely stop and save recordings, pause uploads, replace, and restore previous monitoring/upload state. Do not force-kill recording processes. Briefly disclose the recording gap.
- Use `npm run desktop:update-local`. It now implements this policy by default; `--idle-only` is the explicit no-interruption alternative.
- Never bring the app or test windows to the foreground or play real audio during verification. Keep quiet-startup checks enabled.
- Move old packages/apps to recoverable Trash; do not empty Trash or delete recording data.
