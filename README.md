<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.png">
  <img src=".github/assets/banner-light.png" alt="Datasets Frontier Bare Agents" width="100%">
</picture>

# Datasets Frontier Bare Agents

**Give Claude a bounded job. Get a proposal you can test and undo.**

For people who use Claude Code to change code. You write a job file. Claude proposes a fix on a copy of your files. Your own check decides what passes. When a fix is selected, you get a patch file. Your own files are not changed.

The `plan` command prints the cost ceiling. It makes no paid calls. Use one writer for a clear change. Use a pair, a builder and an independent reviewer, for a small change that should not rest on one opinion. Use two to ten competing writers when more than one fix could be right.

In a test, 8 faulty fixes all passed a quick check. In 72 Claude reviews of those fixes, 68 rejected the fix and none accepted it. 4 replies were invalid. [See the numbers](#did-a-second-opinion-help)

[Try the free plan](#try-the-free-plan) · [Choose a workflow](#choose-a-workflow) · [Review benchmark](benchmarks/README.md) · [Get Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch)

## Try the free plan

The example has two real faults. A list skips its first rows and drops its final partial page. Ask two writers for independent repairs and challenge each passing proposal with a boundary case.

This example runs from a clone. You do not need the plugin for it. To use the skill inside Claude Code, [install the plugin](#install-in-claude-code).

With Python 3.10 or later and Git, start in an empty directory. Substitute `python3` where needed.

```sh
git clone https://github.com/Achillesfeel/Datasets-Frontier-Prefetch.git
git clone https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents.git
cd Datasets-Frontier-Bare-Agents
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging demo --contest --adversarial
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan demo/JOB.json
```

The plan prints JSON. Check for `"ceiling_usd": 3.7`, a **US$3.70 ceiling** for this example, which counts every stage that might run and one small start-up check for each batch of agents. Planning makes no paid calls and writes no files. Stop here unless you have approval to spend.

`prepare.py` creates `demo/` in the current directory and finds Prefetch in the sibling clone. For any other layout, pass `--prefetch PATH/TO/job_packet.py` when preparing the job. [How it finds Prefetch](skills/datasets-frontier-bare-agents/examples/README.md#prepare-and-plan-for-free)

### What a real run did

One reader briefed two Haiku writers, and they proposed the same fix. Two reviewers checked it, then two challengers supplied new inputs. Both matched the local reference. The runner skipped the tie-breaker, rechecked the result and wrote a patch. Applying it to a fresh copy passed the page checks. Reversing the patch restored the original bytes.

The run used seven workers and four probes. The ceiling is a planning limit. Actual cost varies. [See both examples and the execution command](skills/datasets-frontier-bare-agents/examples/README.md)

## Choose a workflow

| Recipe | Choose it for | How it decides |
|---|---|---|
| `quick` | One clear change | A single writer and a local check |
| `build-review` | A small, targeted change | One builder, a local check and one independent reviewer |
| `read-write` | A small change that needs reading up first | One reader briefs one writer, then a local check |
| `review` | Changes across several files | A reader, writer, build and independent review |
| `adversarial` | Fixes where you want a failing input you can replay | Ask for a counterexample and replay it when a trusted checker is supplied |
| `contest` | Multiple defensible solutions | Compare two to ten writers and judge distinct passing proposals blind |

Pick the smallest shape that fits the job. Fetch its evidence first with Prefetch's `packet.py --for slice` or `--for job` and name that packet in the job's `context` key, so every agent sees the callers, tests, docs and history. In the first real `build-review` run, Sonnet built a fix to Prefetch and Opus approved it for 26 US cents.

Add `"adversarial": true` to a contest for both checks. Set different instructions, models and effort per stage. A selected change produces `selected.patch` and a summary. The source stays untouched. [Write your own job](skills/datasets-frontier-bare-agents/references/workflows.md)

## Did a second opinion help?

Yes. It caught faults that the first smoke check missed. Independent review rejected 68 of 72 faulty submissions and accepted none. Adversarial challenge, which also asks for a failing input, rejected 68 and accepted 1.

Eight pairs of synthetic solutions all passed the first smoke check. Three Claude models assessed each solution three times in each role, for 288 reviews. Each row below covers 72 correct and 72 faulty submissions.

| Role | Correct accepted | Faulty rejected | Faulty accepted | Invalid replies |
|---|---:|---:|---:|---:|
| Independent review | 72 | 68 | 0 | 4 |
| Adversarial challenge | 72 | 68 | 1 | 3 |

Adversarial challenge rejected no more faulty submissions than independent review. It did produce 68 reproducible counterexamples, which are inputs that show the fault. Keep strong local tests in the workflow. [Replay the fixtures and check the totals](benchmarks/README.md)

## Use only what you need

- [One-shot readers](skills/datasets-frontier-bare-agents/references/commands.md#run-one-shot-agents) get one packet and no tools. Plan before spending.
- [Skilled workers](skills/datasets-frontier-bare-agents/references/skilled-agents.md) can use named tools in their own job copies.
- [Wide waves](skills/datasets-frontier-bare-agents/references/wide-waves.md) let you cap parallel work and pause new starts.
- [Chains](skills/datasets-frontier-bare-agents/references/chains.md) pass checked findings between models.
- [Synthesis checks](skills/datasets-frontier-bare-agents/references/synthesis.md) compare claims with evidence rows. Read the prose against the source too.

Execution needs Claude Code, an authorised account and a spending limit. Use trusted checkers. A working copy alone cannot isolate generated code from secrets, files or the network. Review proposed changes before applying them.

## Install in Claude Code

```text
/plugin install datasets-frontier-bare-agents --marketplace Achillesfeel/Datasets-Frontier-Bare-Agents
```

This needs Claude Code 2.1.275 or later. On an older version, run `/plugin marketplace add Achillesfeel/Datasets-Frontier-Bare-Agents` and then `/plugin install datasets-frontier-bare-agents@datasets-frontier-bare-agents`.

This marketplace also lists `datasets-frontier-prefetch`. Install each plugin once. If Prefetch is already installed from [its own repository](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch), keep that copy.

You can also use the scripts directly from a checkout. The skill's full name is `datasets-frontier-bare-agents:datasets-frontier-bare-agents`: the plugin name, then the skill name.

Only if the earlier `bare-agents` plugin is installed: switch to `datasets-frontier-bare-agents` and keep only one enabled copy. The Python commands and job format are unchanged. Check the reported version in a fresh session.

## Verify the release

Run `python -m pytest -q -rs skills/datasets-frontier-bare-agents/scripts` from the repo with pytest installed. The tests use local fixtures. A good run ends with a line that says `passed` and does not say `failed` or `error`. `-rs` lists each skipped test with its reason. Check those reasons for platform and model requirements.

**2.8.2** · [Skill](skills/datasets-frontier-bare-agents/SKILL.md) · [Changelog](CHANGELOG.md) · [Earlier public source](https://github.com/Achillesfeel/bare-agents/tree/7d3690236fd6533ea835436cd4140c09f5295e2f) · [MIT licence](LICENSE)
