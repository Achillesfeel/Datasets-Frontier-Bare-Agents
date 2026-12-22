# Check the citations in a synthesis

1. Save the two examples below as `FINDERS.json` and `SYNTHESIS.json` in a work folder outside the skill folder.
2. Open a terminal in the skill folder (`skills/datasets-frontier-bare-agents` in a clone).
3. Run this command. Replace `WORK` with the full path of your work folder. Keep the quotes, so a path with a space stays one argument. If `python` is not found, use `python3`.

```sh
python -I -B scripts/synthesis_check.py "WORK/FINDERS.json" "WORK/SYNTHESIS.json"
```

The checker reads two UTF-8 JSON lists. It never opens cited paths or starts a worker.

**FINDERS.json** records what each finder reported. Ask each finder for rows with `id`, `path`, `line` and `says`, as in the example. Join all the rows into one list and save it. Give every row a different `id`.

```json
[{"id":7,"path":"src/gate.py","line":8,"says":"closed"}]
```

**SYNTHESIS.json** links each claim to a finder. `row` holds that finder's `id`.

```json
[{"claim":"The gate is closed.","row":"7","path":"src/gate.py","line":8,"says":"closed"}]
```

Use string or integer IDs. The checker compares their string forms. Use positive line numbers
as integers or decimal strings. Paths follow Windows rules for case, slash direction and dot
segments on every platform. Keep case-sensitive source trees separate. The checker compares
`says` text exactly, including case and spaces. Messages count list entries from one.

| Exit | Meaning |
|---|---|
| 0 | Every claim's `row`, `path`, `line` and `says` match a finder. |
| 1 | The checker found at least one problem and printed a label such as `CONTRADICTS`. The list under this table explains each label. |
| 2 | Check the arguments, file access, UTF-8, JSON structure, field types, duplicate finder IDs or empty synthesis. |

- **NO ROW** means the claim has no `row`. **UNKNOWN ROW** means no finder has that `id`.
- **WRONG PLACE** means the claim's `path` or `line` differs from the finder's. **CONTRADICTS** means its `says` differs.
- **FINDERS DISAGREE** means two finders gave different `says` for the same place, even if only one was cited.
- **MISSING VALUE** means a `path`, `line` or `says` is absent, blank, null or the text `"None"` in either list. A value of the wrong type, such as a list for `path`, gives exit 2.

The examples as written give exit 0. Change only `says` in the synthesis to `open` and run again. Expect exit 1 and `CONTRADICTS 7 in synthesis 1`. The 7 is the finder's `id` and the 1 is the claim's place in the list. Restore `closed` before the next check.

**Read each claim against the source even after exit 0.** Changing the example claim to “The gate is open” leaves
every structured field intact. Only a reader comparing the words with the source can catch that reversal.
