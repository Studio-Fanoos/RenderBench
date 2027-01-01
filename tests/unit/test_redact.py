from renderbench.redact import REDACTED, is_sensitive_name, redact_env, redact_text

FAKE_MODAL_ID = "ak-" + "Z9" * 10
FAKE_MODAL_SECRET = "as-" + "Q7" * 12


def test_modal_tokens_are_redacted():
    text = f"token_id={FAKE_MODAL_ID} and then {FAKE_MODAL_SECRET}"
    out = redact_text(text)
    assert FAKE_MODAL_ID not in out
    assert FAKE_MODAL_SECRET not in out


def test_name_value_pairs_are_redacted():
    out = redact_text('MODAL_TOKEN_SECRET="s3cr3t value" API_KEY: abc123 normal=1')
    assert "s3cr3t" not in out and "abc123" not in out
    assert "normal=1" in out
    assert out.count(REDACTED) == 2


def test_authorization_header():
    out = redact_text("Authorization: Bearer eyJhbGciOi.abc.def")
    assert "eyJhbGciOi" not in out


def test_ordinary_blender_output_is_untouched():
    line = "Fra:37 Mem:412.5M (Peak 530.1M) | Time:00:04.41 | Sample 48/48"
    assert redact_text(line) == line


def test_env_values_redacted_by_name():
    env = {"MODAL_TOKEN_ID": "whatever", "HOME": "/Users/x", "MY_PASSWORD": "p", "PATH": "/bin"}
    out = redact_env(env)
    assert out["MODAL_TOKEN_ID"] == REDACTED and out["MY_PASSWORD"] == REDACTED
    assert out["HOME"] == "/Users/x" and out["PATH"] == "/bin"
    assert is_sensitive_name("github_auth") and not is_sensitive_name("SHELL")


def test_redactor_removes_home_user_and_work_dirs(tmp_path):
    from renderbench.redact import Redactor

    work = tmp_path / "rb-work"
    r = Redactor(work_dirs=[work], home="/Users/jdoe", user="jdoe")
    line = f"Read blend: {work}/input.blend; prefs /Users/jdoe/Library/x; owner jdoe; C:\\Users\\jdoe\\x"
    out = r(line)
    assert str(work) not in out and "/Users/jdoe" not in out and "jdoe" not in out
    assert "<work>/input.blend" in out and "~/Library/x" in out and "owner <user>" in out


def test_redactor_keeps_short_user_names_out_of_words():
    from renderbench.redact import Redactor

    assert Redactor(home="/home/al", user="al")("total render") == "total render"


def test_child_env_drops_secrets():
    from renderbench.redact import safe_child_env

    env = safe_child_env({"MODAL_TOKEN_ID": "x", "PATH": "/bin", "AWS_SECRET_ACCESS_KEY": "y"})
    assert env == {"PATH": "/bin"}
