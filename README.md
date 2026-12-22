<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.png">
  <img src=".github/assets/banner-light.png" alt="Datasets Frontier Bare Agents" width="100%">
</picture>

# Datasets Frontier Bare Agents

**Give Claude a bounded job. Get a proposal you can test and undo.**

Start with a free plan. Use one reader for a complete packet, a worker in its own job copy to edit files or several competing writers when the approach is uncertain. Keep your own checker in charge of what passes.

[Try the free plan](#try-the-free-plan) · [Choose a workflow](#choose-a-workflow) · [Review benchmark](benchmarks/README.md) · [Get Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch)

## Try the free plan

The example has two real faults. A list skips its first rows and drops its final partial page. Ask two writers for independent repairs and challenge each passing proposal with a boundary case.

With Python 3.10 or later and Git, start in an empty directory. Substitute `python3` where needed.

```sh
git clone https://github.com/Achillesfeel/Datasets-Frontier-Prefetch.git
git clone https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents.git
cd Datasets-Frontier-Bare-Agents
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging demo --contest --adversarial
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan demo/JOB.json
```

The plan prints JSON. Check for `"ceiling_usd": 3.7`, a **US$3.70 ceiling** for this example, including conditional stages and probes. Planning makes no paid calls and writes no files. Stop here unless you have approval to spend.

`prepare.py` creates `demo/` in the current directory and finds Prefetch in the sibling clone. For any other layout, pass `--prefetch PATH/TO/job_packet.py` when preparing the job. [How it finds Prefetch](skills/datasets-frontier-bare-agents/examples/README.md#prepare-and-plan-for-free)

### What a real run did

One reader briefed two Haiku writers, and they proposed the same fix. Two reviewers checked it, then two challengers supplied new inputs. Both matched the local reference. The runner skipped the tie-breaker, rechecked the result and wrote a patch. Applying it to a fresh copy passed the page checks. Reversing the patch restored the original bytes.

The run used seven workers and four probes. The ceiling is a planning limit. Actual cost varies. [See both examples and the execution command](skills/datasets-frontier-bare-agents/examples/README.md)

## Choose a workflow

| Recipe | Choose it for | How it decides |
|---|---|---|
| `quick` | One clear change | A single writer and a local check |
| `review` | Changes across several files | A reader, writer, build and independent review |
| `adversarial` | Plausible fixes with difficult edge cases | Ask for a counterexample and replay it when a trusted checker is supplied |
| `contest` | Multiple defensible solutions | Compare two to ten writers and judge distinct passing proposals blind |

Add `"adversarial": true` to a contest for both checks. Set different instructions, models and effort per stage. A selected change produces `selected.patch` and a summary. The source stays untouched. [Write your own job](skills/datasets-frontier-bare-agents/references/workflows.md)

## Did a second opinion help?

Eight pairs of synthetic solutions all passed the first smoke check. Three Claude models assessed each solution three times in each role, for 288 reviews. Each row below covers 72 correct and 72 faulty submissions.

| Role | Correct accepted | Faulty rejected | Faulty accepted | Invalid replies |
|---|---:|---:|---:|---:|
| Independent review | 72 | 68 | 0 | 4 |
| Adversarial challenge | 72 | 68 | 1 | 3 |

The challenge produced **68 reproducible counterexamples**. Ordinary review caught as many bad proposals. One challenge wrongly cleared a fault. Keep strong local tests in the workflow. [Replay the fixtures and check the totals](benchmarks/README.md)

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

This marketplace also lists `datasets-frontier-prefetch`. Install each plugin once. If Prefetch is already installed from [its own repository](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch), keep that copy.

Already using the earlier marketplace? Switch from the earlier `bare-agents` plugin to `datasets-frontier-bare-agents`. Keep only one enabled copy. The Python commands and job format are unchanged. Check the reported version in a fresh session. The active skill is `datasets-frontier-bare-agents:datasets-frontier-bare-agents`. You can also use the scripts directly from a checkout.

## Verify the release

Run `python -m pytest -q skills/datasets-frontier-bare-agents/scripts` from the repo with pytest installed. The tests use local fixtures. Check the skip summary for platform and model requirements.

**2.5.2** · [Skill](skills/datasets-frontier-bare-agents/SKILL.md) · [Changelog](CHANGELOG.md) · [Earlier public source](https://github.com/Achillesfeel/bare-agents/tree/7d3690236fd6533ea835436cd4140c09f5295e2f) · [MIT licence](LICENSE)
