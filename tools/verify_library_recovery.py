"""Verify a committed recovery with read-only SQLite; never applies migrations."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studyforge import library_recovery, recovery_verification
from tools.recover_library import write_private


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('database', 'uploads', 'plan', 'execution-record'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--review', type=Path, help='Original all-PDF byte fingerprints.')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.out:
            output = args.out.resolve()
            if output.is_relative_to(args.database.resolve().parent) or output.is_relative_to(args.uploads.resolve()):
                raise recovery_verification.VerificationError('Verification reports must be outside the private database/upload directories.')
        load = lambda path: json.loads(path.read_text(encoding='utf-8'))
        result = recovery_verification.verify_recovery(args.database, args.uploads,
            load(args.plan), load(args.execution_record), review=load(args.review) if args.review else None)
        report = write_private(args.out, result) if args.out else None
        print(json.dumps({key: result[key] for key in ('status', 'matches_approved_transformation', 'read_only',
            'plan_digest', 'counts', 'integrity_check', 'foreign_key_violations')} | {'report': report}, indent=2))
        return 0
    except (recovery_verification.VerificationError, library_recovery.RecoveryError) as error:
        print(str(error), file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        print('Read-only verification could not complete; no migration or repair was attempted.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
