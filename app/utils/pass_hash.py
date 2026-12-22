import bcrypt

# bcrypt is used directly: passlib 1.7.4 breaks with bcrypt 4.1 and newer.
# bcrypt only reads the first 72 bytes of a password, so longer ones are refused
# instead of being silently cut.
MAX_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    data = password.encode("utf-8")
    if len(data) > MAX_PASSWORD_BYTES:
        raise ValueError("Password is too long.")
    return bcrypt.hashpw(data, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    data = plain_password.encode("utf-8")
    if len(data) > MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(data, hashed_password.encode("utf-8"))
    except ValueError:
        return False
