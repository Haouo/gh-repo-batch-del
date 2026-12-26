# GitHub repository batch deletion

Select repositories with a terminal checkbox list and delete them using the active GitHub.com account saved by `gh`. The list includes personal repositories owned by that account.

## Run

Install [uv](https://docs.astral.sh/uv/) and a recent [GitHub CLI](https://cli.github.com/). GitHub CLI 2.108.0 supports the private fork confirmation this tool requires.

From the project directory, run `uv sync --locked` to create `.venv` and install the versions recorded in `uv.lock`. `uv run` uses that environment automatically. To activate it in your shell on macOS or Linux, run `source .venv/bin/activate`.

```sh
uv sync --locked
uv run batch_delete.py --dry-run
uv run batch_delete.py
```

Use ↑/↓ to move, Space to check or uncheck a repository, and Enter to review the selection. Every checkbox starts unchecked. Type the displayed `DELETE N` phrase to start deleting. Press Enter at the confirmation prompt or Ctrl+C in the picker to cancel. The dry run ends after showing the selection.

The list comes from `gh repo list <account> -L <limit> --json ...`. It fetches up to 100 repositories by default. Use `--limit` to change that cap and `--filter` to match a substring in the fetched names, ignoring case. [GitHub CLI repository list](https://cli.github.com/manual/gh_repo_list)

```sh
uv run batch_delete.py --dry-run --limit 200 --filter sandbox
```

## GitHub authentication

The script uses the credentials already saved by `gh`. If you need to sign in, run `gh auth login --hostname github.com`. If your login lacks the `delete_repo` scope, grant it to the existing login. [GitHub CLI repository deletion](https://cli.github.com/manual/gh_repo_delete)

```sh
gh auth refresh --hostname github.com --scopes delete_repo
```

The script checks each selected repository's ID before calling `gh repo delete`. If deleting a private repository would also delete its forks, `gh` asks for separate confirmation. The final count reflects the deletions reported successful by `gh`.
