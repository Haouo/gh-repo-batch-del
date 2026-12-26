"""Select and delete repositories owned by the active GitHub CLI account."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import questionary


HOST = "github.com"
SELECTION_DIR = Path(__file__).resolve().parent / ".repo-selections"


def read_gh(env, *args):
    """Capture a read-only gh command's output and surface its error message."""
    result = subprocess.run(["gh", *args], env=env, capture_output=True, text=True)
    if result.returncode:
        message = result.stderr.strip() or f"gh exited with {result.returncode}."
        raise RuntimeError(message)
    return result.stdout


def repo_label(repo):
    """Describe the repository using its full name and relevant GitHub labels."""
    labels = [repo["visibility"].lower()]
    if repo["isFork"]:
        labels.append("fork")
    if repo["isArchived"]:
        labels.append("archived")
    return f"{repo['nameWithOwner']} ({', '.join(labels)})"


def load_selection(path):
    """Read the account's saved GitHub repository IDs, if available."""
    try:
        ids = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(ids, list) or not all(
            isinstance(repo_id, str) for repo_id in ids
        ):
            raise ValueError("Expected a list of repository IDs.")
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as error:
        print(f"Could not restore the saved selection. {error}", file=sys.stderr)
        return set()
    return set(ids)


def save_selection(path, ids):
    """Replace the saved selection atomically so an interruption leaves valid JSON."""
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            draft = Path(directory) / path.name
            draft.write_text(json.dumps(sorted(ids), indent=2) + "\n", encoding="utf-8")
            draft.replace(path)
    except OSError as error:
        print(f"Could not save the selection. {error}", file=sys.stderr)


def delete_repos(env, selected):
    """Attempt each confirmed deletion and return the IDs reported successful."""
    deleted = set()
    for repo in selected:
        name = repo["nameWithOwner"]
        target = f"{HOST}/{name}"

        # A name can be reused after a rename or transfer. Check the GitHub ID and
        # canonical name against the selection immediately before deleting by name.
        try:
            current = json.loads(
                read_gh(env, "repo", "view", target, "--json", "id,nameWithOwner")
            )
        except RuntimeError as error:
            print(
                f"Skipping {name}. Could not verify the repository. {error}",
                file=sys.stderr,
            )
            continue
        if current["id"] != repo["id"] or current["nameWithOwner"] != name:
            print(
                f"Skipping {name}. The repository ID or name changed.",
                file=sys.stderr,
            )
            continue

        # The batch confirmation covers the selected repositories. Keep the
        # terminal attached so gh can ask separately about deleting private forks.
        print(f"Processing {name}…", flush=True)
        result = subprocess.run(["gh", "repo", "delete", target, "--yes"], env=env)
        if result.returncode == 0:
            deleted.add(repo["id"])
        else:
            print(
                f"Deletion of {name} was not confirmed (gh exited {result.returncode}).",
                file=sys.stderr,
            )
    return deleted


def main():
    """Run the interactive picker and return the command's exit status."""
    parser = argparse.ArgumentParser(
        description="Interactively batch-delete your GitHub repositories using gh."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview the selected repos."
    )
    parser.add_argument("--filter", default="", help="Filter repo names by substring.")
    parser.add_argument(
        "--limit", type=int, default=100, help="Maximum repos to fetch (default: 100)."
    )
    args = parser.parse_args()

    if args.limit < 1:
        parser.error("--limit must be positive.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("The repository picker requires an interactive terminal.")

    # gh gives environment tokens precedence over saved credentials. Strip those
    # overrides from the child environment and use the active GitHub.com account.
    env = os.environ.copy()
    env["GH_HOST"] = HOST
    env.pop("GH_TOKEN", None)
    env.pop("GITHUB_TOKEN", None)

    login = read_gh(env, "api", "user", "--jq", ".login").strip()
    print(f"GitHub account: {login} ({HOST})", flush=True)
    listed = json.loads(
        read_gh(
            env,
            "repo", "list", login, "-L", str(args.limit),
            "--json", "id,name,nameWithOwner,visibility,isFork,isArchived",
        )
    )
    if len(listed) == args.limit:
        print(
            f"Reached the listing limit of {args.limit}. "
            "Increase --limit to fetch more."
        )

    keyword = args.filter.casefold()
    repos = [repo for repo in listed if keyword in repo["name"].casefold()]
    repos.sort(key=lambda repo: repo["name"].casefold())

    selection_path = SELECTION_DIR / f"{login.casefold()}.json"
    saved_ids = load_selection(selection_path)
    pending_ids = saved_ids.copy()
    if len(listed) < args.limit:
        # A complete listing lets us retire IDs that are no longer owned by this account.
        pending_ids.intersection_update(repo["id"] for repo in listed)

    visible_ids = {repo["id"] for repo in repos}
    restored_count = len(visible_ids & pending_ids)
    hidden_count = len(pending_ids - visible_ids)
    if restored_count:
        print(f"Preselected {restored_count} saved repositories.")
    if hidden_count:
        print(
            f"{hidden_count} saved selections are outside this view. "
            "Check --filter and --limit."
        )
    if not repos:
        print("No matching repositories.")
        return 0

    selected = questionary.checkbox(
        "Select repositories",
        choices=[
            questionary.Choice(
                repo_label(repo), value=repo, checked=repo["id"] in pending_ids
            )
            for repo in repos
        ],
        instruction="(↑/↓ move, Space toggles, Enter reviews, Ctrl+C cancels)",
    ).unsafe_ask()

    # Reviewing a filtered list updates its visible choices. Keep the saved IDs
    # outside this view so they can be restored when the filters are removed.
    pending_ids.difference_update(visible_ids)
    pending_ids.update(repo["id"] for repo in selected)
    if pending_ids != saved_ids:
        save_selection(selection_path, pending_ids)
    if not selected:
        print("No repositories selected.")
        return 0

    count = len(selected)
    print(f"\nSelected repositories ({count})")
    for repo in selected:
        print(f"  {repo_label(repo)}")
    if args.dry_run:
        print("Dry run complete. Deleted 0 repositories.")
        return 0

    # Older gh releases can delete a private repo and its forks without a second
    # prompt. Require a version that provides the separate confirmation.
    delete_help = read_gh(env, "repo", "delete", "--help")
    if "--accept-cascading-deletion-of-private-forks" not in delete_help:
        raise RuntimeError("Update gh to a version with private fork confirmation.")

    confirmation = f"DELETE {count}"
    prompt = f"Type {confirmation} to proceed, or press Enter to cancel > "
    while True:
        answer = input(prompt).strip()
        if answer == confirmation:
            break
        if not answer:
            print("Cancelled.")
            return 0
        print(f"Confirmation did not match. Type the full phrase {confirmation}.")

    current_login = read_gh(env, "api", "user", "--jq", ".login").strip()
    if current_login.casefold() != login.casefold():
        raise RuntimeError(
            "The active GitHub account changed. Select your repositories again."
        )

    deleted_ids = delete_repos(env, selected)
    # Another session may have reviewed a different selection during this batch.
    # Only update the file if it still matches the set this session saved.
    if deleted_ids and load_selection(selection_path) == pending_ids:
        save_selection(selection_path, pending_ids - deleted_ids)
    print(f"\nDeleted {len(deleted_ids)} of {count} selected repositories.")
    return 0 if len(deleted_ids) == count else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError:
        print("GitHub CLI (gh) was not found on PATH.", file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, json.JSONDecodeError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    except EOFError:
        print("\nCancelled.")
        sys.exit(0)
    except KeyboardInterrupt:
        print(
            "\nInterrupted. Check GitHub if a deletion was in progress.",
            file=sys.stderr,
        )
        sys.exit(130)
