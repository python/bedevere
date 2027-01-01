"""Checks related to filepaths on a pull request."""

import gidgethub.routing

from . import gh_issue, news, prtype, util

router = gidgethub.routing.Router()


@router.register("pull_request", action="opened")
@router.register("pull_request", action="synchronize")
@router.register("pull_request", action="reopened")
async def check_file_paths(event, gh, *args, features=None, **kwargs):
    # Callers that don't pass features (such as tests) get the NEWS check.
    run_news = features is None or "news" in features
    pull_request = event.data["pull_request"]
    files = await util.files_for_PR(gh, pull_request)
    filenames = [file["file_name"] for file in files]
    if event.data["action"] == "opened":
        labels = await prtype.classify_by_filepaths(gh, pull_request, filenames)
        if prtype.Labels.type_security in labels and (
            features is None or "gh_issue" in features
        ):
            # A security fix makes its issue a security issue too.
            await gh_issue.escalate_to_security(gh, pull_request)
        if run_news and prtype.Labels.skip_news not in labels:
            await news.check_news(gh, pull_request, files)
    elif run_news:
        await news.check_news(gh, pull_request, files)
