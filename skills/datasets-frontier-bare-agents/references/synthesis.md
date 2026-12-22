# Check the citations in a synthesis

Run this from the skill folder (`skills/datasets-frontier-bare-agents` in a clone). Save the two examples below as `FINDERS.json` and `SYNTHESIS.json` in a separate work folder and substitute their full paths in the command.

```sh
python -I -B scripts/synthesis_check.py FINDERS.json SYNTHESIS.json
```

The checker reads two UTF-8 JSON lists. It never opens cited paths or starts a worker.

**FINDERS.json** records what each finder reported.

```json
[{"id":7,"path":"src/gate.py","line":8,"says":"closed"}]
```

**SYNTHESIS.json** links each claim to a finder ID.

```json
[{"claim":"The gate is closed.","row":"7","path":"src/gate.py","line":8,"says":"closed"}]
```

Use string or integer IDs. The checker compares their string forms. Use positive line numbers
as integers or decimal strings. Paths follow Windows rules for case, slash direction and dot
segments on every platform. Keep case-sensitive source trees separate. The checker compares
`says` text exactly, including case and spaces. Messages count list entries from one.

| Exit | Meaning |
|---|---|
| 0 | The structured evidence matches. Read each claim against the source. |
| 1 | Review the findings below. |
| 2 | Check the arguments, file access, UTF-8, JSON structure, field types, duplicate finder IDs or empty synthesis. |

- **NO ROW** means the claim lacks a reference. **UNKNOWN ROW** means the ID has no finder.
- **WRONG PLACE** means the path or line changed. **CONTRADICTS** means the cited `says` changed.
- **FINDERS DISAGREE** means two finders gave different answers at the same place, even if only one was cited.
- **MISSING VALUE** flags an absent, blank, null or literal `"None"` path, line or answer in either list.

The examples as written give exit 0. Change only `says` in the synthesis to `open` and run again. Expect exit 1 and `CONTRADICTS 7`. Restore `closed` before the next check.

**Read the prose even after exit 0.** Changing the example claim to “The gate is open” leaves
every structured field intact. Only a reader comparing the words with the source can catch that reversal.
