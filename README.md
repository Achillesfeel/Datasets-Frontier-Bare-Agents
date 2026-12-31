> [!IMPORTANT]
> **Bare Agents is retired. It is part of [Frontier Loadout](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows) now.** Sending cheap agents is now `one-shot`, `tracers`, `escalate`, `pipeline` and `builder` there. The tests and results from here are in [its evidence](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/main/research/EVIDENCE.md). This repository stays as the record and gets no more changes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.png">
  <img src=".github/assets/banner-light.png" alt="Datasets Frontier Bare Agents" width="100%">
</picture>

# Datasets Frontier Bare Agents

**Give a Claude Code worker a specific job and check what it returns.**

A reader can work from a text file with no tools. For repairs, you can run several proposals against the same local check, then ask a reviewer to find an input that would break a passing fix. The checked workflow writes a patch for you to inspect.

The `plan` command prints the maximum planned spend without calling a model. Actual charges can differ.

[Install](#install-in-claude-code) · [Try the free plan](#try-the-free-plan) · [Choose a workflow](#choose-a-workflow) · [Did a second opinion help?](#did-a-second-opinion-help) · [Get Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch)

[Development history](docs/HISTORY.md) · [Claude project notes](.claude/CLAUDE.md) · [Shared evidence](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/docs/evidence.md) · [Combined marketplace](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows)

## Install in Claude Code

Use this standalone marketplace for Bare Agents. It also lists Prefetch. If you already installed either plugin through another marketplace, check the source and keep one enabled copy.

```text
/plugin marketplace add Achillesfeel/Datasets-Frontier-Bare-Agents
/plugin install datasets-frontier-bare-agents@datasets-frontier-bare-agents
```

A one-shot reader can use a packet you provide. Checked patch workflows also need Prefetch’s `job_packet.py`. You can install Prefetch from the same marketplace.

```text
/plugin install datasets-frontier-prefetch@datasets-frontier-bare-agents
```

To try the installed skill in Claude Code, enter this request.

```text
/datasets-frontier-bare-agents:datasets-frontier-bare-agents Plan a review of one packet. Show the inputs and cost. Do not launch workers.
```

The [skill guide](skills/datasets-frontier-bare-agents/SKILL.md#find-the-scripts) explains how to locate the scripts in an installation or a copied skill. Invoking the skill alone gives no permission to spend, send data or change files.

## Try the free plan

The two-file example uses a Prefetch checkout beside this one. An archive skips the first ten records and loses the final page. The plan allows for two independent writers and a challenge to each passing proposal. The commands stop before any model call.

With Python 3.10 or later and Git, start in an empty directory. Type `python3` if `python` is not found.

```sh
git clone https://github.com/Achillesfeel/Datasets-Frontier-Prefetch.git
git clone https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents.git
cd Datasets-Frontier-Bare-Agents
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging ../demo --contest --adversarial
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan ../demo/JOB.json
```

Look for `"ceiling_usd": 3.7`. That is a **US$3.70 ceiling** for this example. It counts every stage that might run, and one small start-up check for each batch of agents. Stop here unless you have approval to spend.

The example builder finds the sibling Prefetch clone and writes a new `demo` folder beside the checkouts. For any other layout, supply the full path to its `job_packet.py` with `--prefetch`. See [discovery rules](skills/datasets-frontier-bare-agents/examples/README.md#prepare-and-plan-for-free).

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
| `gated` | A job with a strong check | Try models in the order you specify and stop at the first passing proposal |
| `review` | Changes across several files | A reader, writer, build and independent review |
| `adversarial` | Fixes where you want a failing input you can replay | Ask for a counterexample and replay it when a trusted checker is supplied |
| `contest` | More than one fix could be right | Compare two to ten writers and judge distinct passing proposals blind |

- Fetch the evidence first with Prefetch's `packet.py --for slice` or `--for job`, and name that packet in the job's `context` key. A slice gives workers the relevant code, callers and tests. Use a job packet to add documentation and history when available.
- Add `"adversarial": true` to a contest for both checks.
- Set different instructions, models and effort for each stage.

In the first real `build-review` run, Sonnet built a fix to Prefetch and Opus approved it for 26 US cents. [Write your own job](skills/datasets-frontier-bare-agents/references/workflows.md)

## Did a second opinion help?

Yes. Eight faulty fixes all passed a quick check. In 72 Claude reviews of those fixes, 68 rejected the fix and none accepted it. The other 4 replies were invalid. Reviewers accepted the eight correct fixes in all 72 reviews. [The numbers and how to recount them](benchmarks/README.md)

## Use only what you need

- [One-shot readers](skills/datasets-frontier-bare-agents/references/commands.md#run-one-shot-agents) get one packet and no tools.
- [Skilled workers](skills/datasets-frontier-bare-agents/references/skilled-agents.md) can use named tools in their own job copies.
- [Wide waves](skills/datasets-frontier-bare-agents/references/wide-waves.md) cap parallel work and let you pause new starts.
- [Chains](skills/datasets-frontier-bare-agents/references/chains.md) pass checked findings between models.
- [Synthesis checks](skills/datasets-frontier-bare-agents/references/synthesis.md) compare claims with evidence rows.

Before running a job, confirm approval covers the account, data, tools and spend. Use trusted checkers and fresh, isolated worker folders. Tools can reach beyond a working copy. With `--skill`, the launcher replaces same-name skill copies and can change local project settings. [Allow for discovery](skills/datasets-frontier-bare-agents/references/skilled-agents.md#get-approval) in addition to the printed estimate. Review a patch before applying it within the agreed scope.

## One reader, no Prefetch checkout

If you already have a text packet, the one-shot launcher can plan a single reader. From this repository root, use the supplied brief for a fictional notice as a small example. This command only prints a plan. The plan warns that `brief.md` looks like a brief: here it is the packet on purpose. `--out-dir` names a folder beside the checkout, because a launch without it writes `answers` beside the packet, inside this repository.

```sh
python -I -B skills/datasets-frontier-bare-agents/scripts/run_oneshot.py --prompt-file skills/datasets-frontier-bare-agents/examples/notice/request.txt --packet skills/datasets-frontier-bare-agents/examples/notice/src/brief.md --out-dir ../oneshot-answers --model sonnet --budget-usd 0.70 --cap-usd 0.75 --plan
```

In a separate six-job experiment, review produced 22 correct results in 36 attempts. The adversarial route produced 18 correct results, two wrong ones and 16 stops. If a wrong result is costly, keep the stopped jobs in view. [Compare the scoring rules](docs/HISTORY.md).

## Run the tests

From the repository root, run the Bare Agents suite on its own.

```sh
python -m pip install pytest
python -m pytest -q -rs tests
```

There is one test file for each script, and one each for shared rules, worker limits, the examples, the benchmark and the links in the guides. They work offline and call no model. `-rs` lists each skipped test and why, such as a check that needs Linux.

**2.8.13** · [Skill](skills/datasets-frontier-bare-agents/SKILL.md) · [Full guide](skills/datasets-frontier-bare-agents/references/full-guide.md) · [Changelog](CHANGELOG.md) · [MIT licence](LICENSE)
