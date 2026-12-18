"""Check if a GitHub issue number is specified in the pull request's title.

Also copy the labels of the linked issue to the pull request.
"""

import re
from typing import Any, Literal

import gidgethub
from aiohttp import ClientSession
from gidgethub import routing
from gidgethub.abc import GitHubAPI

from . import util

router = routing.Router()

IssueKind = Literal["gh", "bpo"]

ISSUE_RE = re.compile(r"(?P<kind>bpo|gh)-(?P<issue>\d+)", re.IGNORECASE)
SKIP_ISSUE_LABEL = util.skip_label("issue")
STATUS_CONTEXT = "bedevere/issue-number"
# Try to keep descriptions at or below 50 characters, else GitHub's CSS will truncate it.
SKIP_ISSUE_STATUS = util.create_status(
    STATUS_CONTEXT, util.StatusState.SUCCESS, description="Issue report skipped"
)
ISSUE_URL: dict[IssueKind, str] = {
    "gh": "https://github.com/python/cpython/issues/{issue_number}",
    "bpo": "https://bugs.python.org/issue?@action=redirect&bpo={issue_number}",
}
ISSUE_CHECK_URL: dict[IssueKind, str] = {
    "gh": "https://api.github.com/repos/python/cpython/issues/{issue_number}",
    "bpo": "https://bugs.python.org/issue{issue_number}",
}

# Issue labels that are added to the pull requests linked to the issue.
# See https://devguide.python.org/triage/labels/
SYNCED_LABEL_PREFIXES = ("topic-", "OS-")
# The issue's type labels replace the type labels of its pull requests.
TYPE_LABEL_PREFIX = "type-"
SECURITY_TYPE_LABEL = f"{TYPE_LABEL_PREFIX}security"
SECURITY_NEWS_DIR = f"{util.NEWS_NEXT_DIR}Security/"
SYNCED_LABELS = frozenset(
    {
        "build",
        "docs",
        "easy",
        "extension-modules",
        "infra",
        "interpreter-core",
        "performance",
        "stdlib",
        "tests",
    }
)
# PR numbers in the "Linked PRs" list that bedevere keeps in the issue body,
# and in the legacy "<!-- gh-pr-number: gh-NNN -->" tags.
LINKED_PR_RE = re.compile(r"gh-(\d+)")
LEGACY_LINKED_PR_RE = re.compile(r"<!-- gh-pr-number: gh-(\d+) -->")


@router.register("pull_request", action="opened")
@router.register("pull_request", action="synchronize")
@router.register("pull_request", action="reopened")
async def set_status(event, gh: GitHubAPI, *args, session: ClientSession, **kwargs):
    """Set the issue number status on the pull request."""
    pull_request = event.data["pull_request"]
    issue = await util.issue_for_PR(gh, pull_request)

    if util.skip("issue", issue):
        await util.post_status(gh, event, SKIP_ISSUE_STATUS)
        return

    issue_number_found = ISSUE_RE.search(pull_request["title"])

    if not issue_number_found:
        status = create_failure_status_no_issue()
    else:
        issue_number = int(issue_number_found.group("issue"))
        issue_kind = issue_number_found.group("kind").lower()
        issue_found = await _validate_issue_number(
            gh, issue_number, session=session, kind=issue_kind
        )
        if issue_found:
            status = create_success_status(issue_number, kind=issue_kind)
            if issue_kind == "gh":
                # Add the issue number to the pull request's body
                await util.patch_body(gh, util.PR, pull_request, issue_number)
                # Get GitHub Issue data
                issue_data = await gh.getitem(
                    ISSUE_CHECK_URL[issue_kind].format(issue_number=issue_number)
                )
                # Add the pull request number to the issue's body
                await util.patch_body(
                    gh, util.ISSUE, issue_data, pull_request["number"]
                )
                # Copy the topic, component and type labels from the issue
                # once, when the PR gets linked to it: maintainers may then
                # change the PR's labels without bedevere undoing that.
                # Closed (merged or rejected) PRs keep their labels.
                if pull_request.get("state", "open") == "open" and _newly_linked(
                    event.data, issue_number
                ):
                    replaced = await _previous_issue_types(gh, event.data)
                    await copy_labels(gh, issue, issue_data, replaced_types=replaced)
        else:
            status = create_failure_status_issue_not_present(
                issue_number, kind=issue_kind
            )
    await util.post_status(gh, event, status)


@router.register("pull_request", action="edited")
async def title_edited(event, gh, *args, session, **kwargs):
    """Set the status on a pull request that has changed its title."""
    if "title" not in event.data["changes"]:
        return
    await set_status(event, gh, session=session)


@router.register("pull_request", action="labeled")
async def new_label(event, gh, *args, **kwargs):
    """Update the status if the "skip issue" label was added."""
    if util.label_name(event.data) == SKIP_ISSUE_LABEL:
        issue_number_found = ISSUE_RE.search(event.data["pull_request"]["title"])
        if issue_number_found:
            status = create_success_status(issue_number_found.group("issue"))
        else:
            status = SKIP_ISSUE_STATUS
        await util.post_status(gh, event, status)


@router.register("pull_request", action="unlabeled")
async def removed_label(event, gh, *args, session, **kwargs):
    """Re-check the status if the "skip issue" label is removed."""
    if util.no_labels(event.data):
        return
    elif util.label_name(event.data) == SKIP_ISSUE_LABEL:
        await set_status(event, gh, session=session)


def create_success_status(issue_number: int, *, kind: IssueKind = "gh"):
    """Create a success status for when an issue number was found in the title."""
    url = ISSUE_URL[kind].format(issue_number=issue_number)
    return util.create_status(
        STATUS_CONTEXT,
        util.StatusState.SUCCESS,
        description=f"Issue number {issue_number} found",
        target_url=url,
    )


def create_failure_status_issue_not_present(
    issue_number: int, *, kind: IssueKind = "gh"
):
    """Create a failure status for when an issue does not exist on the GitHub issue tracker."""
    url = ISSUE_URL[kind].format(issue_number=issue_number)
    description = f"{kind.upper()} Issue #{issue_number} is not valid."
    return util.create_status(
        STATUS_CONTEXT,
        util.StatusState.FAILURE,
        description=description,
        target_url=url,
    )


def create_failure_status_no_issue():
    """Create a failure status for when no issue number was found in the title."""
    description = 'No issue # in title or "skip issue" label found'
    url = (
        "https://devguide.python.org/getting-started/pull-request-lifecycle/#submitting"
    )
    return util.create_status(
        STATUS_CONTEXT,
        util.StatusState.FAILURE,
        description=description,
        target_url=url,
    )


def is_type_label(name: str) -> bool:
    """Return True for a type-* label, which the issue sets on its PRs."""
    return name.startswith(TYPE_LABEL_PREFIX)


def is_synced_label(name: str) -> bool:
    """Return True if the issue label is copied to the linked pull requests."""
    return (
        name in SYNCED_LABELS
        or name.startswith(SYNCED_LABEL_PREFIXES)
        or is_type_label(name)
    )


def linked_pr_numbers(issue_body: str | None) -> list[int]:
    """Return the numbers of the PRs listed in the issue body by bedevere."""
    body = issue_body or ""
    numbers = [int(n) for n in LEGACY_LINKED_PR_RE.findall(body)]
    if found := util.ISSUE_BODY_TASK_LIST_PATTERN.search(body):
        numbers += [int(n) for n in LINKED_PR_RE.findall(found.group("tasks"))]
    return list(dict.fromkeys(numbers))


def _gh_issue_number(title: str | None) -> int | None:
    """Return the gh-NNN issue number a PR title links to, if any."""
    found = ISSUE_RE.search(title or "")
    if found and found.group("kind").lower() == "gh":
        return int(found.group("issue"))
    return None


def _previous_issue_number(event_data) -> int | None:
    """Return the gh-NNN issue a retitled PR referenced before the edit."""
    if event_data["action"] != "edited":
        return None
    old_title = event_data["changes"]["title"]
    if not isinstance(old_title, dict):
        return None
    return _gh_issue_number(old_title.get("from"))


def _newly_linked(event_data, issue_number: int) -> bool:
    """Return True if the PR was just opened or retitled to link the issue."""
    action = event_data["action"]
    if action == "opened":
        return True
    if action != "edited":
        return False
    return _previous_issue_number(event_data) != issue_number


async def _previous_issue_types(gh: GitHubAPI, event_data) -> set[str]:
    """Return the type-* labels of the issue a relinked PR referenced before."""
    old_number = _previous_issue_number(event_data)
    if old_number is None:
        return set()
    try:
        old_issue = await gh.getitem(
            ISSUE_CHECK_URL["gh"].format(issue_number=old_number)
        )
    except gidgethub.BadRequest:
        return set()
    if "pull_request" in old_issue:
        return set()
    return {name for name in util.labels(old_issue) if is_type_label(name)}


async def copy_labels(
    gh: GitHubAPI,
    pr_issue: dict[str, Any],
    issue_data: dict[str, Any],
    *,
    replaced_types: set[str] = frozenset(),
) -> None:
    """Copy the issue's labels to a PR; labels are only added.

    replaced_types are the type-* labels of the issue the PR referenced
    before: if the new issue has a type, those it doesn't have are removed
    from the PR. Other type-* labels a maintainer set on the PR are kept.
    """
    issue_labels = util.labels(issue_data)
    pr_labels = util.labels(pr_issue)
    wanted = {name for name in issue_labels if is_synced_label(name)}
    to_add = sorted(wanted - pr_labels)
    if to_add:
        await gh.post(pr_issue["labels_url"], data=to_add)
    if any(is_type_label(name) for name in issue_labels):
        for name in sorted((replaced_types & pr_labels) - issue_labels):
            await gh.delete(pr_issue["labels_url"], {"name": name})


async def escalate_to_security(gh: GitHubAPI, pull_request: dict[str, Any]) -> None:
    """Make the issue linked to a security fix PR a type-security issue.

    type-security replaces the issue's other type-* labels, and bedevere
    comments on the issue to explain the change. The issue's labels are then
    copied to its PRs by issue_labels_changed().
    """
    issue_number = _gh_issue_number(pull_request.get("title"))
    if issue_number is None:
        return
    try:
        issue = await gh.getitem(
            ISSUE_CHECK_URL["gh"].format(issue_number=issue_number)
        )
    except gidgethub.BadRequest:
        return
    if "pull_request" in issue:
        return
    labels = util.labels(issue)
    if SECURITY_TYPE_LABEL in labels:
        old_types = []
    else:
        # Add the new type first so the issue always keeps a type.
        await gh.post(issue["labels_url"], data=[SECURITY_TYPE_LABEL])
        old_types = sorted(name for name in labels if is_type_label(name))
        await gh.post(
            issue["comments_url"],
            data={"body": _security_comment(pull_request["number"], old_types)},
        )
    for name in sorted(labels):
        if is_type_label(name) and name != SECURITY_TYPE_LABEL:
            await gh.delete(issue["labels_url"], {"name": name})


def _security_comment(pr_number: int, old_types: list[str]) -> str:
    """Explain why bedevere made the issue a security issue."""
    if old_types:
        change = "changed the type of this issue from {} to `{}`".format(
            ", ".join(f"`{name}`" for name in old_types), SECURITY_TYPE_LABEL
        )
    else:
        change = f"labeled this issue `{SECURITY_TYPE_LABEL}`"
    return (
        f"Bedevere {change} because the linked PR gh-{pr_number} has a NEWS "
        f"entry in `{SECURITY_NEWS_DIR}`.\n\n"
        "If this is not a security issue, please change the type of this issue "
        "back and move the NEWS entry out of the `Security` section."
    )


@router.register("issues", action="labeled")
@router.register("issues", action="unlabeled")
async def issue_labels_changed(event, gh: GitHubAPI, *args, **kwargs) -> None:
    """Copy a label change of an issue to its linked open PRs.

    An added label is copied on its own, so labels a maintainer removed from
    a PR stay removed. A removed type-* label is removed from the PRs only
    when the issue got another type instead: the type was changed, and the
    PRs follow. Other removed labels stay on the PRs.
    """
    if util.no_labels(event.data):
        return
    label = util.label_name(event.data)
    added = event.data["action"] == "labeled"
    if not (is_synced_label(label) if added else is_type_label(label)):
        return
    issue = event.data["issue"]
    if "pull_request" in issue:
        return
    # Labels may change again before this event is delivered: use the latest.
    issue = await gh.getitem(issue["url"])
    issue_labels = util.labels(issue)
    if added != (label in issue_labels):
        return
    if not added and not any(is_type_label(name) for name in issue_labels):
        # The issue's type was removed, not changed.
        return
    for pr_number in linked_pr_numbers(issue.get("body")):
        try:
            pr_issue = await gh.getitem(f"{issue['repository_url']}/issues/{pr_number}")
        except gidgethub.BadRequest:
            continue
        if (
            "pull_request" not in pr_issue
            or pr_issue["state"] != "open"
            or _gh_issue_number(pr_issue["title"]) != issue["number"]
        ):
            # Not a PR, closed, or linked to another issue since.
            continue
        pr_labels = util.labels(pr_issue)
        if added and label not in pr_labels:
            await gh.post(pr_issue["labels_url"], data=[label])
        elif not added and label in pr_labels:
            await gh.delete(pr_issue["labels_url"], {"name": label})


async def _validate_issue_number(
    gh: GitHubAPI, issue_number: int, *, session: ClientSession, kind: IssueKind = "gh"
) -> bool:
    """Ensure the GitHub Issue number is valid."""
    if kind == "bpo":
        url = ISSUE_CHECK_URL[kind].format(issue_number=issue_number)
        async with session.head(url) as res:
            return res.status != 404

    if kind != "gh":
        raise ValueError(f"Unknown issue kind {kind}")

    url = ISSUE_CHECK_URL[kind].format(issue_number=issue_number)
    try:
        response = await gh.getitem(url)
    except gidgethub.BadRequest:
        return False
    # It is an issue if the response does not have the `pull_request` key.
    return "pull_request" not in response
