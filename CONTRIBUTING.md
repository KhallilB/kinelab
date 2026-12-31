# Contribute to Kinelab

Try [the project preview and coverage check](README.md#try-it) first. For the commands below,
start in the repository root.

```sh
uv sync --locked
uv run --locked pytest -q -k identical_omissions
```

This test checks that Kinelab reports a missing interval in both runs.

## Where to make a change

| I want to change… | Start here |
|---|---|
| How each run compares with the plan | [pairing.py](src/kinelab/pairing.py) |
| Which review topics a project lists | [workspace.py](src/kinelab/workspace.py) |
| The advice people see after a comparison | [feedback.py](src/kinelab/feedback.py) |
| Commands, exit codes or JSON output | [cli.py](src/kinelab/cli.py) |
| The browser example | [report.py](examples/report.py) |
| Which files ship | [check_dist.py](scripts/check_dist.py) |

## Add a feature

Start with a small example of what someone could get wrong. See the
[comparison tests](src/kinelab/test_pairing.py) for examples. Extend an existing
case when it covers the same decision. Check the result people rely on,
such as a blocked comparison or an exit code.

Keep each rule in one place. For example, the terminal and browser both call
`compare()` for the result and `next_step()` for advice.

Put tests beside the code they cover. For example, `pairing.py` and
`test_pairing.py` live together in `src/kinelab/`. Run one file while you work.

```sh
uv run --locked pytest src/kinelab/test_pairing.py
```

Use an existing module when the rule belongs there. For a new workflow, add a
small example and instructions in `examples/`. Keep JSON codes stable. If a file
format must change, give it a new version and show how to migrate.

## Write for the person doing the task

Name the input, the result and the next step. Use the same terms in the
guide, terminal and report. For example, use “interval” in instructions
and `windows` when you refer to the TOML field.

- Explain who can use a feature and what it does today. Label planned work.
- State what you checked. “Both runs list the planned intervals” tells
  readers more than “The test passed.” They still need to review the motion.
- When a command stops, say which input needs attention, what changed
  and how to retry. Keep file paths and private values out of errors.
- Use comments to explain a constraint or a choice that the code leaves
  unclear. Skip comments that repeat the code.

## Before you submit

```sh
uv run --locked ruff format --check
uv run --locked ruff check
uv run --locked pytest -q
```

CI tests the installed package on Python 3.12 and 3.13. uv leaves `test_*.py`
out of both archives. When you add a runtime module, update the list in
`scripts/check_dist.py` and check the build.

```sh
uv build --no-sources
uv run --locked python scripts/check_dist.py dist
```

- For browser changes, check a narrow screen, keyboard navigation and the text
  version. Try the page with and without KBUI.
- Use synthetic examples. Check staged files for private paths, data, logs
  and credentials. Include `uv.lock` when dependencies change.
- Explain what changed, how you checked it and what you couldn't verify.
  Link a public issue if one exists.

## Preview review questions

From the root, generate the synthetic review and open `review.html` in a browser.
Choose a question with Tab and Enter. The examples refer to files in
[locomotion-demo](examples/locomotion-demo/). You can read the questions and
instructions offline with scripts disabled.

```sh
uv run --locked python examples/review.py > review.html
```

For the shared styles, use the approved [KBUI CSS 0.17.0](https://www.npmjs.com/package/@kb.ui/css/v/0.17.0)
release from npm. It is optional and stays outside the Python distributions.

```sh
npm install --no-save --package-lock=false --ignore-scripts @kb.ui/css@0.17.0
```

Keep the [MIT license](examples/KBUI-LICENSE.txt) with the stylesheet.
The page loads the package from disk before [Kinelab CSS](examples/kinelab.css).
To remove it, run `npm uninstall --no-save --package-lock=false --ignore-scripts @kb.ui/css`
in this checkout. Refresh the page to check the fallback.
