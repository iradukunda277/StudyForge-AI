"""Apply or verify one explicitly approved semantic embedding plan.

This command is inert on import and refuses an apply without all approval flags.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studyforge import embedding_migration, providers


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _write_private(path, value):
    path = Path(path).resolve()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    return str(path)


def _safe_report_path(path, database, uploads):
    if path is None:
        return
    output = Path(path).resolve()
    protected = (Path(database).resolve().parent, Path(uploads).resolve())
    if any(output.is_relative_to(root) for root in protected):
        raise embedding_migration.EmbeddingMigrationError(
            'Execution and verification reports must remain outside private runtime data.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('inspect', 'apply', 'verify'))
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--uploads', type=Path, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--approve-digest', required=True)
    parser.add_argument('--confirm-owner', required=True)
    parser.add_argument('--expected-historical-rows', type=int, default=521)
    parser.add_argument('--execution-record', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--confirm-model')
    parser.add_argument('--confirm-dimensions', type=int)
    parser.add_argument('--authorized-production-content', action='store_true')
    args = parser.parse_args(argv)
    try:
        _safe_report_path(args.out, args.database, args.uploads)
        plan = _read(args.plan)
        common = dict(approved_digest=args.approve_digest, confirmed_owner=args.confirm_owner,
                      expected_historical_rows=args.expected_historical_rows)
        if args.command == 'inspect':
            result = embedding_migration.inspect_plan(args.database, args.uploads, plan, **common)
            result = {
                'status': 'ready' if result['target_status'] == 'absent' else result['target_status'],
                'read_only': True, 'source_chunks': len(result['source']['rows']),
                'historical_vectors': result['historical_manifest']['count'],
                'target_vectors': result['target_manifest']['count'],
                'historical_manifest': result['historical_manifest'],
                'target_manifest': result['target_manifest'],
                'source_manifest': result['source']['source_manifest'],
                'integrity_check': result['integrity_check'],
                'foreign_key_violations': result['foreign_key_violations'],
            }
        elif args.command == 'apply':
            if not args.out:
                raise embedding_migration.EmbeddingMigrationError('Apply requires a private --out execution record.')
            os.environ['STUDYFORGE_EMBEDDING_MODEL'] = args.confirm_model or ''
            os.environ['STUDYFORGE_EMBEDDING_DIMENSIONS'] = str(args.confirm_dimensions or '')
            if providers.embedding_namespace() != plan.get('target_profile', {}).get('namespace'):
                raise embedding_migration.EmbeddingMigrationError('The active provider endpoint does not match the approved namespace.')
            result = embedding_migration.apply_approved_plan(
                args.database, args.uploads, plan, confirmed_model=args.confirm_model,
                confirmed_dimensions=args.confirm_dimensions,
                production_content_authorized=args.authorized_production_content,
                embedder=providers.embeddings, **common,
            )
        else:
            if not args.execution_record:
                raise embedding_migration.EmbeddingMigrationError('Verify requires --execution-record.')
            result = embedding_migration.verify_migration(
                args.database, args.uploads, plan, _read(args.execution_record), **common,
            )
        report = _write_private(args.out, result) if args.out else None
        public = {
            'status': result['status'], 'report': report,
            'inserted': result.get('inserted', 0),
            'target_vectors': result.get('target_vectors', result.get('verification', {}).get('target_vectors', 0)),
            'historical_vectors': result.get('historical_vectors', result.get('verification', {}).get('historical_vectors', 0)),
            'integrity_check': result.get('integrity_check', result.get('verification', {}).get('integrity_check')),
            'foreign_key_violations': result.get('foreign_key_violations', result.get('verification', {}).get('foreign_key_violations')),
        }
        print(json.dumps(public, indent=2))
        return 0
    except (embedding_migration.EmbeddingMigrationError, OSError, sqlite3.Error,
            json.JSONDecodeError, providers.ServiceError) as error:
        if isinstance(error, embedding_migration.EmbeddingMigrationError):
            print(str(error), file=sys.stderr)
        elif isinstance(error, providers.ServiceError):
            print(f'Embedding provider failed safely ({error.code}); no database commit was made.', file=sys.stderr)
        else:
            print('Embedding migration could not complete; no automatic retry was attempted.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
