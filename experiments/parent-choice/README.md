# Does a real preference for good parents help OpenEvolve?

In 23 of 66 shipped configs the archive holds every living program. The 70 % "exploitation" draws then pick evenly among all of them. This folder compares that with two ways to prefer good parents, with the same number of model calls. OpenEvolve itself is unchanged.

| Arm | What differs |
|-|-|
| S | nothing, the shipped config |
| W | the weighted parent rule of ShinkaEvolve (arXiv 2509.19349), as a `select_parent` hook. It also leaves out failed programs and draws a parent less often after each use |
| C | `archive_size: 15` |

This branch is an experiment in a fork. It never becomes a pull request. The study was not started with a real model. The kit stays as a base for other experiments.

## Freeze the code before the first counted run

```
python experiments/parent-choice/plan.py code > experiments/parent-choice/FROZEN.txt
```

The hash covers the kit, its workflow, OpenEvolve, and the problems. It leaves out `RUN.json`, this README, and the tests. Every run stores the hash of its own code. The analysis stops when the runs differ from each other, or from `FROZEN.txt` when that file exists.

## Start a stage

1. Edit `RUN.json`.
2. Commit it, and push the branch. Only a change of `RUN.json` starts the workflow.

| Field | Meaning |
|-|-|
| `stage` | `scout`, `compare`, or `confirm` |
| `arms`, `problems`, `seeds` | every problem with every seed is one job, and its arms run side by side |
| `calls` | iterations of one run. The plan needs 100. A run may send a tenth more requests, for repeated ones |
| `backend` | `fake` costs nothing and needs no secret. `anthropic` calls claude-haiku-5-5 |
| `fake_inheritance` | fake model only: the share of its parent's quality that a child keeps |
| `calls_before` | needed for `anthropic`: the calls that the study already used. No run starts that could pass 13,000 |
| `most_dollars` | needed for `anthropic`: the most that this push may cost. It must cover $1.50 for each run, the limit of awf |
| `earlier_runs` | numbers of earlier workflow runs of the same stage, for the analysis |

With `anthropic`, `settings.py` refuses every arm, problem, or seed that the plan does not name for the stage.

| Stage | arms | problems | seeds |
|-|-|-|-|
| `scout` | S | heilbronn_triangle, hexagon_packing/11, kissing_number | 201 |
| `compare`, first look | S, W | the same three | 1 to 5 |
| `compare`, second look | S, W | the same three | 6 to 10, with the first workflow run in `earlier_runs` |
| `confirm`, only after a win | S, W, C | heilbronn_convex/13, hexagon_packing/12 | 101 to 110 |

To repeat an invalid run, name only its arm, problem, and seed, and put the first workflow run into `earlier_runs`. The analysis accepts one repeat.

## Read the result

Open the workflow run and scroll to the summary of the job `analyse`.

- The table shows for each run whether it is valid, its calls, tokens, and price. It never shows scores.
- A run is invalid when more than 3 iterations are lost to the API or the runner. Lost are API errors, replies that the API filtered (`content_filter`), replies without text, timeouts of an iteration, dead workers, and programs that the box could not run. A reply that was cut off at `max_tokens`, a bad diff, and a bad program are results.
- `awf saw` is the count of the firewall. `(!)` marks a difference from our own count. A higher count of the firewall means that a paid answer arrived too late.
- The bold line at the end is the verdict. Until a look is complete it says `NOT COMPLETE`, and no score is shown.
- `NO GAIN SHOWN` does not mean that there is no gain. The table gives a 95 % interval of the gain for each problem. The interval takes one problem and one look on its own.

The artifacts `block-*` hold every program, prompt, and reply. Do not open them between the looks. They are public for 90 days. Before the upload, the job `claude` removes links, organization and workspace IDs, and all files of awf except `token-usage.jsonl`. It then searches the rest for the key as it is written. When it finds the key or cannot search, it deletes the results and fails.

### How large a gain must be to be found

The study misses most gains of a likely size. The table comes from 800 simulated studies per row with normal scores, in which C has 0.8 of the gain of W. A spread is the standard deviation of the best score between runs.

| Gain of W in spreads | `compare` finds W | `compare` and `confirm` find W | both find C |
|-|-|-|-|
| 0.5 | 53 % | 22 % | 11 % |
| 0.66 | 73 % | 42 % | 23 % |
| 0.75 | 83 % | 57 % | 35 % |
| 1 | 97 % | 86 % | 64 % |

With an inheritance of about 0.35, where the scout says `GO ON`, the simulated gain of W was 0.57 to 0.66 spreads.

## Before the real model

`plan.py` refuses the real model until a selfcheck of exactly this code was green. Start any run with `"backend": "fake"` for that. The job `selfcheck` then leaves an artifact with the hash of the code, which counts for 90 days. After a change of the code, start the fake run again. When this was written, no selfcheck had run on GitHub yet, so nothing below about awf and systemd has been seen at work.

## The key

The model runs only in the job `claude`, which uses the GitHub environment `anthropic`. Create that environment by hand:

1. Add yourself under **Required reviewers**.
2. Under **Deployment branches and tags**, choose **Selected branches and tags** and add only this branch.
3. Turn off **Allow administrators to bypass configured protection rules**.

The job `plan` reads the first two rules from GitHub and stops a run with `anthropic` when one is missing. It cannot see whether the branch in the second rule is the right one, and it does not check the third. It also stops every rerun. To repeat a run, commit a new `RUN.json`.

GitHub asks you before the job `claude` starts. Compare `RUN.json` of that commit with what you agreed to, and only then approve.

Then choose one of two ways to give the model access.

- **A key.** Store it as the secret `ANTHROPIC_API_KEY` of the environment. Give the key a workspace of its own with a spend limit.
- **No key.** Set up workload identity federation in the Claude Console. The subject is the output of the command below, followed by `:environment:anthropic`. In a repository with immutable subjects it contains the numbers of the owner and of the repository, and a subject without them is refused. Never shorten it with `*`, because other workflows of the repository could then get a token too. The audience is `https://api.anthropic.com` and the scope is `workspace:inference`.

  ```
  gh api repos/OWNER/openevolve/actions/oidc/customization/sub --jq .sub_claim_prefix
  ```

  Store the four IDs as secrets of the environment, because GitHub does not hide variables in the public log: `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`, `ANTHROPIC_SERVICE_ACCOUNT_ID`, and `ANTHROPIC_WORKSPACE_ID`. Remove the `#` before `id-token: write` in the workflow. Every step of the job can then ask GitHub for an identity token, not only the step that starts awf.

Before the first counted run, start `scout` with one problem and `"calls": 3`. It shows whether the API accepts the calls, for at most four cents. Never name that workflow run in `earlier_runs`.

## What runs where

```
runner ── box.py: one throwaway user for each program, no network, killed after 30 s
  │         ▲ program     │ what its function returned
  │         │             ▼
  └─ awf sandbox: OpenEvolve, the shipped scorer, no key
            │
            ▼
     awf sidecar: holds the key, counts, passes on ──► api.anthropic.com/v1/chat/completions
```

[awf](https://github.com/github/gh-aw-firewall) v0.30.3 is GitHub's firewall for agents. The workflow pins its action by commit, and its program by SHA-256. The digests of its images come from its release at run time and are not in this repository.

awf gives us these things:

- The key goes to the sidecar. The sandbox gets a placeholder and the address of the sidecar.
- The sandbox reaches no host except api.anthropic.com, and there it has no key.
- For chat completions, the sidecar refuses other models, more calls than the arms of the job may use, and more than $1.50 for each arm.
- `token-usage.jsonl` has tokens and price of every answered call, with the name of our run.

awf does not give us these things:

- It counts only answered calls. `client.py` counts every request, below the repeats of OpenEvolve and of its SDK.
- Its price is a list price that it knows. The bill is what the Console shows. The spend limit of the workspace is the last stop.
- Its limits hold for one job. `most_dollars` for one push and `calls_before` for the study are numbers that you type. The spend limit of the workspace is the only limit that does not depend on them. It counts by month, so a study that goes on into the next month can get it twice.
- It lets the sandbox write to the whole workspace. So the paid job runs no file of the workspace after awf.
- The key is in the environment of the step and in a file of awf on the runner while awf runs. Afterwards one more step gets it, to search the results for it. A process with root on the runner could read it.
- It has no second user. It starts everything as the user of the runner, so the programs of the model run in the box outside.
- It shares the kernel with the runner. A hole in the kernel breaks it.

The program and the scorer never share a process. A program can only choose what its function returns, and the shipped scorer judges that. An answer above 1.001 times the best known value gets 0 in every arm, and the job `analyse` lists it for a check by hand. This stops the known hole of the hexagon scorer, which accepts an outer side of 1e-9. A wrong answer that a shipped scorer accepts and rates below 1.001 is not noticed.

The job `selfcheck` runs before every stage with a made-up key. It tries to reach the internet, the key, root, the files of the runner, the sidecar, and the score file. If one gets out, or an attempt itself crashes, nothing else starts.

An attempt that fails for its own reasons proves nothing. So 14 of the 17 attempts must first succeed on the runner without walls, and the search for the key must find a made-up key in a file and in a process. Three attempts have no such control: the sidecar, the metadata service, and the write to the system.

The selfcheck must reach the fake model, so its config of awf allows the runner as a host. The config of the paid job allows only api.anthropic.com. No job tests that config.

## Test it here

```
python -m pytest experiments/parent-choice/tests
```

The tests need no container. They use the box without a second user, so only `selfcheck` on the runner tests the walls.
