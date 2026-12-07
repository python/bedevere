"""Automatically remove a backport label, and check backport PR validity."""

import functools
import re
import sys

import aiohttp
import cachetools
import gidgethub.routing

from . import util

create_status = functools.partial(util.create_status, "bedevere/maintenance-branch-pr")


router = gidgethub.routing.Router()

TITLE_RE = re.compile(
    r"\s*\[(?P<branch>\d+\.\d+)\].+\((?:GH-|#)(?P<pr>\d+)\)", re.IGNORECASE
)
MAINTENANCE_BRANCH_TITLE_RE = re.compile(r"\s*\[(?P<branch>\d+\.\d+)\].+")
MAINTENANCE_BRANCH_RE = re.compile(r"\s*(?P<branch>\d+\.\d+)")
BACKPORT_LABEL = "needs backport to {branch}"
MESSAGE_TEMPLATE = (
    "[GH-{pr}](https://github.com/python/cpython/pull/{pr}) is "
    "a backport of this pull request to the "
    "[{branch} branch](https://github.com/python/cpython/tree/{branch})."
)


BACKPORT_TITLE_DEVGUIDE_URL = (
    "https://devguide.python.org/getting-started/git-boot-camp/#backport-pr"
)

RELEASE_CYCLE_URL = "https://peps.python.org/api/release-cycle.json"
# Meta labels, and the release-cycle statuses of the branches they stand for.
META_BACKPORT_LABELS = {
    "needs backport to bugfix branches": frozenset({"bugfix", "prerelease"}),
    "needs backport to all branches": frozenset({"bugfix", "prerelease", "security"}),
}
UNRESOLVED_META_LABEL_MESSAGE = (
    "Could not look up which branches {labels} currently "
    f"means (from {RELEASE_CYCLE_URL}). "
    "Add the `needs backport to X.Y` labels by hand, "
    "or remove and re-add the label to try again."
)

_release_cycle_cache = cachetools.TTLCache(maxsize=1, ttl=600)
# The last successful lookup, used when a refresh fails.
_last_good_release_cycle = {}


async def _copy_over_labels(gh, original_issue, backport_issue):
    """Copy over relevant labels from the original PR to the backport PR."""
    label_prefixes = "skip", "type", "sprint", "topic"
    labels = list(
        filter(lambda x: x.startswith(label_prefixes), util.labels(original_issue))
    )
    if labels:
        await gh.post(backport_issue["labels_url"], data=labels)


async def _remove_backport_label(gh, original_issue, branch, backport_pr_number):
    """Remove the appropriate "backport to" label on the original PR.

    Also leave a comment on the original PR referencing the backport PR.
    """
    backport_label = BACKPORT_LABEL.format(branch=branch)
    message = MESSAGE_TEMPLATE.format(branch=branch, pr=backport_pr_number)
    await gh.post(original_issue["comments_url"], data={"body": message})
    if backport_label not in util.labels(original_issue):
        return
    await gh.delete(original_issue["labels_url"], {"name": backport_label})


@router.register("pull_request", action="opened")
@router.register("pull_request", action="edited")
async def manage_labels(event, gh, *args, **kwargs):
    if event.data["action"] == "edited" and "title" not in event.data["changes"]:
        return
    pull_request = event.data["pull_request"]
    title = util.normalize_title(pull_request["title"], pull_request["body"])
    title_match = TITLE_RE.match(title)
    if title_match is None:
        return
    branch = title_match.group("branch")
    original_pr_number = title_match.group("pr")

    original_issue = await gh.getitem(
        event.data["repository"]["issues_url"], {"number": original_pr_number}
    )
    await _remove_backport_label(gh, original_issue, branch, event.data["number"])

    backport_issue = await util.issue_for_PR(gh, pull_request)
    await _copy_over_labels(gh, original_issue, backport_issue)


async def _branches_by_status(session):
    """Return the release cycle as {status: [branch, ...]}, newest first.

    Return None if it cannot be fetched and no earlier copy is available.
    """
    try:
        return _release_cycle_cache["branches"]
    except KeyError:
        pass

    try:
        async with session.get(
            RELEASE_CYCLE_URL, timeout=aiohttp.ClientTimeout(total=10)
        ) as response:
            response.raise_for_status()
            release_cycle = await response.json()

        branches = {}
        for release in release_cycle.values():
            branches.setdefault(release["status"], []).append(release["branch"])
    except Exception as exc:
        print(f"Failed to read {RELEASE_CYCLE_URL}: {exc!r}", file=sys.stderr)
        return _last_good_release_cycle.get("branches")

    _release_cycle_cache["branches"] = branches
    _last_good_release_cycle["branches"] = branches
    return branches


async def _expand_meta_labels(gh, session, pull_request, meta_labels):
    """Swap meta backport labels for the "needs backport to X.Y" labels."""
    issue = await util.issue_for_PR(gh, pull_request)
    labels = util.labels(issue)
    meta_labels = sorted(labels.intersection(meta_labels))
    if not meta_labels:
        return

    branches_by_status = await _branches_by_status(session)
    if branches_by_status is None:
        message = UNRESOLVED_META_LABEL_MESSAGE.format(
            labels=" and ".join(f"`{label}`" for label in meta_labels)
        )
        await gh.post(issue["comments_url"], data={"body": message})
        return

    base_branch = pull_request["base"]["ref"]
    statuses = frozenset().union(*(META_BACKPORT_LABELS[m] for m in meta_labels))
    backport_labels = []
    for status, branches in branches_by_status.items():
        if status not in statuses:
            continue

        for branch in branches:
            backport_label = BACKPORT_LABEL.format(branch=branch)
            if (
                is_maintenance_branch(branch)
                and branch != base_branch
                and backport_label not in labels
            ):
                backport_labels.append(backport_label)

    # Add before removing, so a failure in between leaves the meta label on.
    if backport_labels:
        await gh.post(issue["labels_url"], data=backport_labels)
    for meta_label in meta_labels:
        await gh.delete(issue["labels_url"], {"name": meta_label})


@router.register("pull_request", action="closed")
async def expand_meta_labels_on_merge(event, gh, *args, session=None, **kwargs):
    """Expand the meta backport labels when a PR is merged."""
    pull_request = event.data["pull_request"]
    if not pull_request["merged"]:
        return

    meta_labels = util.labels(pull_request).intersection(META_BACKPORT_LABELS)
    if meta_labels:
        await _expand_meta_labels(gh, session, pull_request, meta_labels)


@router.register("pull_request", action="labeled")
async def expand_meta_label_after_merge(event, gh, *args, session=None, **kwargs):
    """Expand a meta backport label added to an already merged PR.

    On an open PR the label is left alone until the PR is merged.
    """
    pull_request = event.data["pull_request"]
    label = util.label_name(event.data)
    if label in META_BACKPORT_LABELS and pull_request["merged"]:
        await _expand_meta_labels(gh, session, pull_request, {label})


def is_maintenance_branch(ref):
    """
    Return True if the ref refers to a maintenance branch.

    >>> is_maintenance_branch("3.11")
    True
    >>> is_maintenance_branch("main")
    False
    >>> is_maintenance_branch("gh-1234/something-completely-different")
    False
    """
    maintenance_branch_pattern = r"\d+\.\d+"
    return bool(re.fullmatch(maintenance_branch_pattern, ref))


@router.register("pull_request", action="opened")
@router.register("pull_request", action="reopened")
@router.register("pull_request", action="edited")
@router.register("pull_request", action="synchronize")
async def validate_maintenance_branch_pr(event, gh, *args, **kwargs):
    """Check the PR title for maintenance branch pull requests.

    If the PR was made against maintenance branch, and the title does not
    match the maintenance branch PR pattern, then post a failure status.

    The maintenance branch PR has to start with `[X.Y]`
    """
    if event.data["action"] == "edited" and "title" not in event.data["changes"]:
        return
    pull_request = event.data["pull_request"]
    base_branch = pull_request["base"]["ref"]

    if not is_maintenance_branch(base_branch):
        return

    title = util.normalize_title(pull_request["title"], pull_request["body"])
    title_match = MAINTENANCE_BRANCH_TITLE_RE.match(title)

    if title_match is None:
        status = create_status(
            util.StatusState.FAILURE,
            description="Not a valid maintenance branch PR title.",
            target_url=BACKPORT_TITLE_DEVGUIDE_URL,
        )
    else:
        status = create_status(
            util.StatusState.SUCCESS, description="Valid maintenance branch PR title."
        )
    await util.post_status(gh, event, status)


@router.register("create", ref_type="branch")
async def maintenance_branch_created(event, gh, *args, **kwargs):
    """Create the `needs backport label` when the maintenance branch is created.

    If a maintenance branch was created (e.g.: 3.9, or 4.0),
    automatically create the `needs backport to ` label.

    The maintenance branch PR has to start with `[X.Y]`
    """
    branch_name = event.data["ref"]

    if MAINTENANCE_BRANCH_RE.match(branch_name):
        await gh.post(
            "/repos/python/cpython/labels",
            data={
                "name": f"needs backport to {branch_name}",
                "color": "c2e0c6",
                "description": "bug and security fixes",
            },
        )
