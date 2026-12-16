#!/usr/bin/env python3
"""Set up the Examination Security Officer (ESO): account + key file on a USB stick.

Run on the exam server's console BY THE ESO, so nobody else sees the passphrase:

    venv/bin/python scripts/create_eso.py --kit /media/usb/netra-eso.kit

Then copy the key file to a second USB stick kept somewhere else (decision D7). The
passphrase is never stored anywhere. See docs/security/STEP2_PLAN.md and KEY_LIFECYCLE.md.
"""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--kit', required=True, help='where to write the key file (on the USB stick)')
    ap.add_argument('--username')
    ap.add_argument('--email')
    ap.add_argument('--name', help='full name')
    ap.add_argument('--revoke-existing', action='store_true',
                    help='replace the active kit (exams protected with it stay locked)')
    args = ap.parse_args()

    if os.path.exists(args.kit):
        sys.exit(f'{args.kit} already exists; choose another file name.')
    username = args.username or input('ESO username: ').strip()
    email = args.email or input('ESO e-mail: ').strip()
    password = getpass.getpass('Sign-in password (8+ characters): ')
    if getpass.getpass('Sign-in password again: ') != password:
        sys.exit('The passwords do not match.')
    passphrase = getpass.getpass('Key passphrase (12+ characters, different from the password): ')
    if getpass.getpass('Key passphrase again: ') != passphrase:
        sys.exit('The passphrases do not match.')
    if passphrase == password:
        sys.exit('Use a passphrase that is different from the sign-in password.')

    # Open the file first, so an unwritable USB stick fails before anything is created
    try:
        fd = os.open(args.kit, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        sys.exit(f'Cannot write {args.kit}: {exc}')

    from app import create_app
    from backend.services import secure_exams
    app = create_app()
    with app.app_context():
        try:
            user, kit_bytes = secure_exams.create_eso(username, email, password, passphrase,
                                                      full_name=args.name,
                                                      revoke_existing=args.revoke_existing)
        except ValueError as exc:
            os.close(fd)
            os.unlink(args.kit)
            sys.exit(str(exc))
    with os.fdopen(fd, 'wb') as fh:
        fh.write(kit_bytes)
    print(f'ESO account "{user.username}" created. Key file written to {args.kit} (owner-only).')
    print('Copy the key file to a second USB stick and keep the two apart. '
          'Without the file AND the passphrase, protected papers cannot be opened.')


if __name__ == '__main__':
    main()
