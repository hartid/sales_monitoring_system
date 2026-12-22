import pytest

from scripts.review import check_refs


@pytest.mark.parametrize("target,sha", [("heads/main", "abc"), ("tags/v1", "abc"), ("heads/topic", "old")])
def test_prevent_unreviewed_push(target, sha):
    with pytest.raises(ValueError):
        check_refs([f"HEAD {sha} refs/{target} xyz"], "abc")


def test_reviewed_branch():
    check_refs(["HEAD abc refs/heads/topic xyz"], "abc")
