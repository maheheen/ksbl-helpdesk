"""Last-resort password reset for an owner who lost both the password and the recovery codes. Also how an
owner CLAIMS an email that already had a student account before it was added to ADMIN_EMAILS (such an
account gets no owner rights by itself, because whoever registered it might not be the owner).

Run it ON THE SERVER (it needs direct access to the database file, which is the security check):
    python scripts/reset_owner_password.py owner@example.com

The new password is typed in hidden (not on the command line, so it is not saved in shell history).
All of the account's sessions, reset links and recovery codes are cancelled, and the change is written to the
audit log.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.api.auth import MIN_OWNER_PASSWORD, _new_hash  # noqa: E402
from app.core.config import OWNER_EMAILS  # noqa: E402
from app.core import db  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    email = sys.argv[1].strip().lower()
    row = db.get_user_by_email(email)
    if not row:
        sys.exit(f"No account for {email}. (Owners listed in ADMIN_EMAILS are created when the server starts.)")
    if email not in OWNER_EMAILS:
        sys.exit(f"{email} is not in ADMIN_EMAILS, so it cannot be an owner. Admins get a reset link from an "
                 "owner; students use 'Forgot password?'.")
    pw = getpass.getpass("New password (hidden): ")
    if len(pw) < MIN_OWNER_PASSWORD:
        sys.exit(f"Too short: owner passwords need at least {MIN_OWNER_PASSWORD} characters.")
    if getpass.getpass("Type it again: ") != pw:
        sys.exit("The two passwords do not match. Nothing was changed.")
    claimed = row[4] != "owner"
    db.claim_owner(row[0], *_new_hash(pw))
    db.audit("server-console", "owner_claimed" if claimed else "owner_password_reset", email,
             "scripts/reset_owner_password.py")
    print(f"Password changed for {email}{' and the account is now an owner' if claimed else ''}. "
          "All its sessions, reset links and recovery codes were cancelled.")


if __name__ == "__main__":
    main()
