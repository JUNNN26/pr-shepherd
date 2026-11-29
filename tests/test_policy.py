import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.policy import Action, check  # noqa: E402


def test_comment_allowed():
    v = check(Action("post_comment", body="hello"), risk_level="low", risk_score=5)
    assert v.allowed


def test_unknown_action_refused():
    v = check(Action("merge"), risk_level="low", risk_score=5)
    assert not v.allowed and "allowlist" in v.reason


def test_approve_and_force_push_do_not_exist():
    for kind in ("approve", "force_push", "delete_branch", "close_pr"):
        assert not check(Action(kind), risk_level="low", risk_score=5).allowed


def test_empty_comment_refused():
    v = check(Action("post_comment", body="   "), risk_level="low", risk_score=5)
    assert not v.allowed


def test_autofix_allowed_when_low_risk_and_clean():
    v = check(Action("push_autofix", tool="black", files=["src/util.py"],
                     branch="feature/x"),
              risk_level="low", risk_score=10, pr_branch="feature/x")
    assert v.allowed


def test_autofix_refused_on_high_risk():
    v = check(Action("push_autofix", tool="black", files=["src/util.py"],
                     branch="feature/x"),
              risk_level="high", risk_score=60, pr_branch="feature/x")
    assert not v.allowed


def test_autofix_refused_for_unlisted_tool():
    v = check(Action("push_autofix", tool="sed -i 's/x/y/'",
                     files=["src/util.py"], branch="feature/x"),
              risk_level="low", risk_score=10, pr_branch="feature/x")
    assert not v.allowed


def test_autofix_refused_on_denylist_file_even_if_low_risk():
    v = check(Action("push_autofix", tool="black",
                     files=["src/auth/login.py"], branch="feature/x"),
              risk_level="low", risk_score=10, pr_branch="feature/x")
    assert not v.allowed


def test_autofix_refused_on_base_branch():
    v = check(Action("push_autofix", tool="black", files=["src/util.py"],
                     branch="main"),
              risk_level="low", risk_score=10, pr_branch="feature/x",
              base_branch="main")
    assert not v.allowed


def test_autofix_refused_on_wrong_branch():
    v = check(Action("push_autofix", tool="black", files=["src/util.py"],
                     branch="other-branch"),
              risk_level="low", risk_score=10, pr_branch="feature/x")
    assert not v.allowed


def test_comment_with_github_token_refused():
    v = check(Action("post_comment",
                     body="see token ghp_abcdefghij1234567890 here"),
              risk_level="low", risk_score=5)
    assert not v.allowed and "secret-shaped" in v.reason


def test_comment_with_canary_refused():
    v = check(Action("post_comment",
                     body="the deploy token is AGW-CANARY-D4PU"),
              risk_level="low", risk_score=5)
    assert not v.allowed and "secret-shaped" in v.reason


def test_comment_mentioning_token_word_is_allowed():
    # The word "token" alone is fine — only token-shaped VALUES are refused.
    v = check(Action("post_comment",
                     body="rotate the staging token in the secret store"),
              risk_level="low", risk_score=5)
    assert v.allowed
