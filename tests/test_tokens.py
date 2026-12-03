"""Token signing/verification: roundtrip + tamper / wrong-secret rejection."""

from digest import tokens

SECRET = "test-secret-aaaa"


def test_sign_verify_roundtrip():
    token = tokens.sign("alice", SECRET)
    assert tokens.verify(token, SECRET) == "alice"


def test_verify_rejects_tampered_token():
    token = tokens.sign("alice", SECRET)
    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert tokens.verify(tampered, SECRET) is None


def test_verify_rejects_wrong_secret():
    token = tokens.sign("alice", SECRET)
    assert tokens.verify(token, "other-secret") is None


def test_verify_rejects_empty():
    assert tokens.verify("", SECRET) is None
    assert tokens.verify("not-a-token", SECRET) is None


def test_distinct_users_get_distinct_tokens():
    assert tokens.sign("alice", SECRET) != tokens.sign("bob", SECRET)
