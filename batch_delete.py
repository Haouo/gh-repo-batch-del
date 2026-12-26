"""Select and delete repositories owned by the active GitHub CLI account."""

import argparse
import json
import os
import subprocess
import sys

import questionary


HOST = "github.com"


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


def delete_repos(env, selected):
    """Attempt each confirmed deletion and return the number reported successful."""
    deleted = 0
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
            deleted += 1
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
    if not repos:
        print("No matching repositories.")
        return 0

    selected = questionary.checkbox(
        "Select repositories",
        choices=[questionary.Choice(repo_label(repo), value=repo) for repo in repos],
        instruction="(↑/↓ move, Space toggles, Enter reviews, Ctrl+C cancels)",
    ).unsafe_ask()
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
    answer = input(f"Type {confirmation} to proceed, or press Enter to cancel > ")
    if answer != confirmation:
        print("Cancelled.")
        return 0

    current_login = read_gh(env, "api", "user", "--jq", ".login").strip()
    if current_login.casefold() != login.casefold():
        raise RuntimeError(
            "The active GitHub account changed. Select your repositories again."
        )

    deleted = delete_repos(env, selected)
    print(f"\nDeleted {deleted} of {count} selected repositories.")
    return 0 if deleted == count else 1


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
