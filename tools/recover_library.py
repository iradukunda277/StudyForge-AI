"""Offline, approval-gated Library recovery. Never imports or starts the web app."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studyforge import library_recovery as recovery


def write_private(path,value):
    path=Path(path).resolve()
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
        json.dump(value,stream,indent=2,ensure_ascii=False)
        stream.write('\n')
    return str(path)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Read-only inventory and exact-plan operator recovery. No automatic claims.')
    commands=parser.add_subparsers(dest='command',required=True)
    for name in ('inventory','plan','apply'):
        command=commands.add_parser(name)
        command.add_argument('--database',required=True,type=Path)
        command.add_argument('--uploads',required=True,type=Path)
        if name!='apply':command.add_argument('--out',type=Path)
        if name=='inventory':command.add_argument('--include-filenames',action='store_true',help='Include original filenames and course/chat identifiers in the private inventory file.')
        if name=='plan':
            command.add_argument('--source-owner',action='append',required=True)
            command.add_argument('--target-account',required=True)
            command.add_argument('--document-id',action='append',type=int,required=True)
            command.add_argument('--extra-chat-id',action='append',default=[])
            command.add_argument('--course-mode',choices=['rehome','preserve'],default='rehome',
                                 help='preserve creates target-owned course metadata, retaining original names and grouping without changing old course rows.')
        if name=='apply':
            command.add_argument('--plan',type=Path,required=True)
            command.add_argument('--approve-digest',required=True)
            command.add_argument('--confirm-source-owner',action='append',required=True)
            command.add_argument('--confirm-target-account',required=True)
            command.add_argument('--expected-database-sha256',help='Recheck the reviewed whole-database byte fingerprint under the transaction write lock (not supported for WAL mode).')
            command.add_argument('--owner-confirmed',action='store_true',help='Operator attests human ownership and exact mapping were verified and approved.')
    args=parser.parse_args(argv)
    try:
        if args.command=='inventory':
            result=recovery.inventory(args.database,args.uploads,include_filenames=args.include_filenames)
            report=write_private(args.out,result) if args.out else None
            print(json.dumps({'mode':'read-only','totals':result['totals'],'owners':result['owners'],
                              'ownership_verified':False,'real_ownership_changed':False,'report':report},indent=2))
        elif args.command=='plan':
            result=recovery.build_plan(args.database,args.uploads,source_owner_ids=args.source_owner,
                target_account_id=args.target_account,document_ids=args.document_id,extra_chat_ids=args.extra_chat_id,course_mode=args.course_mode)
            report=write_private(args.out,result) if args.out else None
            print(json.dumps({'mode':'dry-run','eligible':result['eligible'],'sources':result['spec']['source_owner_ids'],
                'destination':{'account_id':result['destination']['account_id'],'email_masked':result['destination']['email_masked']},
                'document_ids':result['spec']['document_ids'],'related_chat_ids':[row['id'] for row in result['chats']],
                'content_counts':{key:value['count'] for key,value in result['content_manifest'].items()},
                'course_changes':result['course_changes'],
                'blocked_reasons':result['blocked_reasons'],'plan_digest':result['plan_digest'],
                'ownership_verified':False,'approval_required':True,'real_ownership_changed':False,'report':report},indent=2))
        else:
            if not args.owner_confirmed:raise recovery.RecoveryError('Stop: verify the owner and approve the exact dry run before using --owner-confirmed.')
            result=recovery.apply_plan(args.database,args.uploads,json.loads(args.plan.read_text(encoding='utf-8')),
                approved_digest=args.approve_digest,confirmed_source_owners=args.confirm_source_owner,
                confirmed_target_account=args.confirm_target_account,owner_attestation='owner-confirmed-exact-mapping',
                expected_database_sha256=args.expected_database_sha256)
            print(json.dumps(result,indent=2))
    except (recovery.RecoveryError,OSError,sqlite3.Error,json.JSONDecodeError) as error:
        # Keep filenames, document content, passwords and tokens out of diagnostics.
        if isinstance(error,recovery.RecoveryError):print(str(error),file=sys.stderr)
        else:print('Recovery could not complete. Check paths, database availability and the plan format; no automatic retry was attempted.',file=sys.stderr)
        return 2
    return 0


if __name__=='__main__':raise SystemExit(main())
