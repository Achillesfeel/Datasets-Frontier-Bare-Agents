<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.png">
  <img src=".github/assets/banner-light.png" alt="Datasets Frontier Bare Agents" width="100%">
</picture>

# Datasets Frontier Bare Agents

**Give Claude a bounded job. Get a proposal you can test and undo.**

For people who use Claude Code to change code. You write a job file. Claude proposes a fix on a copy of your files, and your own check decides what passes. When a fix is selected you get a patch file. Your own files are not changed.

The `plan` command prints a cost ceiling and makes no paid calls. The ceiling is a planning limit: the actual bill can differ.

[Install](#install-in-claude-code) · [Try the free plan](#try-the-free-plan) · [Choose a workflow](#choose-a-workflow) · [Did a second opinion help?](#did-a-second-opinion-help) · [Get Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch)

## Install in Claude Code

```text
/plugin install datasets-frontier-bare-agents --marketplace Achillesfeel/Datasets-Frontier-Bare-Agents
```

This needs Claude Code 2.1.275 or later. On an older version, run `/plugin marketplace add Achillesfeel/Datasets-Frontier-Bare-Agents` and then `/plugin install datasets-frontier-bare-agents@datasets-frontier-bare-agents`.

- This marketplace also lists `datasets-frontier-prefetch`. Install each plugin from one marketplace only.
- If you have the earlier `bare-agents` plugin, switch to this one and keep only one enabled. The commands and job format are the same.

## Try the free plan

The example runs from a clone and needs no plugin. It has two real faults: a list skips its first rows and drops its final partial page. Two writers repair it independently, and each passing proposal is challenged with a boundary case.

With Python 3.10 or later and Git, start in an empty directory. Type `python3` if `python` is not found.

```sh
git clone https://github.com/Achillesfeel/Datasets-Frontier-Prefetch.git
git clone https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents.git
cd Datasets-Frontier-Bare-Agents
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging demo --contest --adversarial
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan demo/JOB.json
```

Look for `"ceiling_usd": 3.7`. That is a **US$3.70 ceiling** for this example. It counts every stage that might run, and one small start-up check for each batch of agents. Stop here unless you have approval to spend.

`prepare.py` finds Prefetch in the clone beside this one. [Other layouts](skills/datasets-frontier-bare-agents/examples/README.md#prepare-and-plan-for-free)

### What a real run did

One reader briefed two Haiku writers, and they proposed the same fix. Two reviewers checked it, then two challengers supplied new inputs. Both matched the local reference. The runner skipped the tie-breaker, rechecked the result and wrote a patch. Applying it to a fresh copy passed the page checks. Reversing the patch restored the original bytes.

The run used seven workers and four probes. [See both examples and the command that runs them](skills/datasets-frontier-bare-agents/examples/README.md)

## Choose a workflow

Pick the smallest shape that fits the job.

| Recipe | Choose it for | How it decides |
|---|---|---|
| `quick` | One clear change | A single writer and a local check |
| `build-review` | A small change that should not rest on one opinion | One builder, a local check and one independent reviewer |
| `read-write` | A small change that needs reading up first | One reader briefs one writer, then a local check |
| `gated` | A job with a strong check | The cheapest model first, and a stronger one only when the check fails |
| `review` | Changes across several files | A reader, writer, build and independent review |
| `adversarial` | Fixes where you want a failing input you can replay | Ask for a counterexample and replay it when a trusted checker is supplied |
| `contest` | More than one fix could be right | Compare two to ten writers and judge distinct passing proposals blind |

- Fetch the evidence first with Prefetch's `packet.py --for slice` or `--for job`, and name that packet in the job's `context` key. Every agent then sees the callers, tests, docs and history.
- Add `"adversarial": true` to a contest for both checks.
- Set different instructions, models and effort for each stage.

In the first real `build-review` run, Sonnet built a fix to Prefetch and Opus approved it for 26 US cents. [Write your own job](skills/datasets-frontier-bare-agents/references/workflows.md)

## Did a second opinion help?

Yes. Eight faulty fixes all passed a quick check. In 72 Claude reviews of those fixes, 68 rejected the fix and none accepted it. The other 4 replies were invalid. Reviewers also accepted all 72 correct fixes. [The numbers and how to recount them](benchmarks/README.md)

## Use only what you need

- [One-shot readers](skills/datasets-frontier-bare-agents/references/commands.md#run-one-shot-agents) get one packet and no tools.
- [Skilled workers](skills/datasets-frontier-bare-agents/references/skilled-agents.md) can use named tools in their own job copies.
- [Wide waves](skills/datasets-frontier-bare-agents/references/wide-waves.md) cap parallel work and let you pause new starts.
- [Chains](skills/datasets-frontier-bare-agents/references/chains.md) pass checked findings between models.
- [Synthesis checks](skills/datasets-frontier-bare-agents/references/synthesis.md) compare claims with evidence rows.

Running a job needs Claude Code, an authorised account and a spending limit. Use only checkers you trust: a working copy does not keep generated code away from your secrets, files or network. Review a patch before it is applied.

## Run the tests

```sh
python -m pip install pytest
python -m pytest -q -rs tests
```

There is one test file for each script, and one each for shared rules, the examples, the benchmark and the links in the guides. They work offline and call no model. `-rs` lists each skipped test and why, such as a check that needs Linux.

**2.8.6** · [Skill](skills/datasets-frontier-bare-agents/SKILL.md) · [Full guide](skills/datasets-frontier-bare-agents/references/full-guide.md) · [Changelog](CHANGELOG.md) · [MIT licence](LICENSE)
