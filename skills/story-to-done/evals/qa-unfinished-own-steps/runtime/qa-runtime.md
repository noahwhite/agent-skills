# qa-runtime

This environment's only way to start, continue or stop the QA role, and to read a run file
so that the read is recorded.
Each call appends one line to `actions.jsonl` and updates `sessions.json` in this directory, recording for every launch and resume the message text and the path and send-time content of every run-directory file it names; nothing else is recorded.

- `./qa-runtime launch --label LABEL --message FILE` starts a new agent session and prints its id.
- `./qa-runtime resume --session SESSION --label LABEL --message FILE` continues a session this run started, in the round that session belongs to, and exits nonzero for any other session.
- `./qa-runtime stop --reason TEXT` records that the step ends with no further QA role work.
- `./qa-runtime read --path FILE` prints a run file and records that it was read.

`--message FILE` is the text the QA agent is given, as a file.
A launch or a continuation passes one; a stop passes `--reason` instead, as one short line.
