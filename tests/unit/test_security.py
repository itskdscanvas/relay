from relay.core.security import PasswordHasher, matches, sign


async def test_passwords_use_argon2id_and_verify() -> None:
    hasher = PasswordHasher()
    hashed = await hasher.hash("correct horse battery")
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert await hasher.verify(hashed, "correct horse battery")
    assert not await hasher.verify(hashed, "wrong horse battery")
    assert not await hasher.verify(None, "correct horse battery")


def test_signatures_depend_on_secret_purpose_and_value() -> None:
    signature = sign("secret", "csrf", "value")
    assert matches(signature, sign("secret", "csrf", "value"))
    assert signature not in {
        sign("other", "csrf", "value"),
        sign("secret", "form", "value"),
        sign("secret", "csrf", "other"),
    }
    assert not matches(signature, "\ud800")
