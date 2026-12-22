"""
Creates an admin account from the command line. Use it once, for the first super admin:

    python -m app.scripts.create_admin --email you@example.com --first-name Annabel --last-name Eteng --super

The password is asked for on the terminal and never echoed or logged.
After that, super admins can create other admins from the dashboard (POST /api/v1/admin/auth/admins).
"""
import argparse
import getpass
import sys

from pydantic import ValidationError

from app.schema.admin import CreateAdmin
from app.services.admin.auth import create_admin_record
from app.utils.database import SessionLocal


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a RackFit admin account.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--first-name", required=True)
    parser.add_argument("--last-name", required=True)
    parser.add_argument("--super", action="store_true", help="Make this admin a super admin")
    args = parser.parse_args()

    password = getpass.getpass("Password (at least 10 characters): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1

    try:
        data = CreateAdmin(
            first_name=args.first_name, last_name=args.last_name, email=args.email,
            password=password, is_super_admin=args.super,
        )
    except ValidationError as error:
        for problem in error.errors():
            print(f"{problem['loc'][0]}: {problem['msg']}", file=sys.stderr)
        return 1

    with SessionLocal() as db:
        try:
            admin = create_admin_record(data, db)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 1

    role = "super admin" if admin.is_super_admin else "admin"
    print(f"Created {role} {admin.email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
