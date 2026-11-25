"""小說 AI 工程增量的既有 Studio CLI 接線。"""
from pathlib import Path
import json

from runtime.studio.generation_preflight import read_object
from runtime.studio.studio_core import StudioCoreError, validate_external_project_root
from runtime.studio.task_lock import regular_project_path

COMMANDS = {'narrative-journal', 'narrative-plan', 'narrative-query', 'narrative-restore-plan', 'narrative-impact', 'revision-stage',
            'checkpoint-create', 'checkpoint-restore', 'study-prepare', 'study-report', 'measure-revision'}


def add_parsers(sub):
    for name in sorted(COMMANDS):
        parser = sub.add_parser(name, help='本機敘事候選、修訂、恢復與比較驗收；不呼叫模型')
        if name not in ('checkpoint-restore',):
            parser.add_argument('--project', type=Path, required=True)
        if name in ('narrative-plan', 'revision-stage', 'study-prepare', 'measure-revision'):
            parser.add_argument('--input', type=Path, required=True)
        if name in ('narrative-query', 'narrative-restore-plan'):
            parser.add_argument('--chapter', type=int, required=True)
        if name == 'narrative-query':
            parser.add_argument('--story-time', type=int, required=True)
            parser.add_argument('--actor')
        if name == 'narrative-restore-plan':
            parser.add_argument('--version', type=int, required=True)
            parser.add_argument('--reason', required=True)
        if name == 'narrative-impact':
            parser.add_argument('--changed-id', action='append', required=True)
        if name == 'narrative-journal':
            parser.add_argument('--journal', required=True, help='外部專案 .studio-work 內的私有候選路徑')
            parser.add_argument('--action', required=True, choices=('init', 'append', 'query', 'impact', 'restore'))
            parser.add_argument('--input', type=Path)
            parser.add_argument('--chapter', type=int)
            parser.add_argument('--story-time', type=int)
            parser.add_argument('--actor')
            parser.add_argument('--changed-id', action='append')
            parser.add_argument('--version', type=int)
            parser.add_argument('--base-version', type=int)
            parser.add_argument('--base-sha256')
            parser.add_argument('--reason')
        if name == 'revision-stage':
            parser.add_argument('--task', required=True)
            parser.add_argument('--task-revision', required=True)
        if name == 'checkpoint-create':
            parser.add_argument('--checkpoint-id', required=True)
        if name in ('checkpoint-create', 'checkpoint-restore'):
            parser.add_argument('--expected-project-id', help='可選的 projectId pin；只比對實際備份 config 身分，不構成供應端或驗收證據')
        if name == 'checkpoint-restore':
            parser.add_argument('--archive', type=Path, required=True)
            parser.add_argument('--destination', type=Path, required=True)
            parser.add_argument('--expected-sha256', help='可選的完整備份位元組 SHA256 pin；不構成供應端或驗收證據')
        if name == 'study-report':
            parser.add_argument('--prepared', type=Path, required=True)
            parser.add_argument('--votes', type=Path, required=True)
            parser.add_argument('--measurements', type=Path)


def read_json(path, *, limit=64 * 1024 * 1024):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise StudioCoreError('輸入不存在、為連結或超過容量', code='UPGRADE_INPUT_INVALID')
    try:
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise StudioCoreError('輸入在讀取期間超過容量', code='UPGRADE_INPUT_INVALID')
        return json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError) as exc:
        raise StudioCoreError('輸入 JSON 無效', code='UPGRADE_INPUT_INVALID') from exc


def dispatch(args):
    try:
        if args.command.startswith('checkpoint-'):
            from runtime.studio.project_checkpoint import create, restore
            return create(args.project, args.checkpoint_id, expected_project_id=getattr(args, 'expected_project_id', None)) if args.command == 'checkpoint-create' else restore(
                args.archive, args.destination, expected_sha256=getattr(args, 'expected_sha256', None),
                expected_project_id=getattr(args, 'expected_project_id', None))
        root = validate_external_project_root(args.project)
        if args.command == 'narrative-journal':
            from runtime.studio.narrative_journal import NarrativeJournal
            if args.action == 'init':
                config = read_object(root / 'novel.project.json')
                source = read_json(regular_project_path(root, config['paths']['stateLedger']))
                journal = NarrativeJournal.create(root, args.journal, source)
                return {'status': 'CANDIDATE_ONLY', 'version': journal.version, 'head_sha256': journal.head_sha256,
                        'journal': args.journal, 'formal_canon_modified': False}
            journal = NarrativeJournal(root, args.journal)
            if args.action == 'query':
                return journal.query(chapter=args.chapter, story_time=args.story_time, actor=args.actor)
            if args.action == 'impact':
                return journal.impact(args.changed_id)
            if args.action == 'restore':
                return journal.append(chapter=args.chapter, expected_version=args.base_version, base_sha256=args.base_sha256,
                                      rows=[], reason=args.reason, restore_version=args.version)
            data = read_object(args.input)
            if set(data) != {'schema_version', 'base_version', 'base_sha256', 'chapter', 'reason', 'upserts'} or type(data['schema_version']) is not int or data['schema_version'] != 1:
                raise StudioCoreError('候選 journal 交易欄位錯誤', code='NARRATIVE_STATE_CONFLICT')
            return journal.append(chapter=data['chapter'], expected_version=data['base_version'], base_sha256=data['base_sha256'],
                                  rows=data['upserts'], reason=data['reason'])
        if args.command.startswith('narrative-'):
            from runtime.studio.narrative_state import plan, query, restore_plan, impact
            config = read_object(root / 'novel.project.json')
            ledger = read_json(regular_project_path(root, config['paths']['stateLedger']))
            if args.command == 'narrative-plan':
                return plan(root, ledger, read_object(args.input))
            if args.command == 'narrative-query':
                return query(ledger, chapter=args.chapter, story_time=args.story_time, actor=args.actor)
            if args.command == 'narrative-impact':
                return impact(ledger, args.changed_id)
            return restore_plan(root, ledger, version=args.version, chapter=args.chapter, reason=args.reason)
        if args.command == 'revision-stage':
            from runtime.studio.revision_candidates import stage
            return stage(root, args.task, args.task_revision, read_object(args.input))
        from runtime.studio.comparative_eval import save, report, measured_revision
        if args.command == 'study-prepare':
            return save(root, read_object(args.input))
        if args.command == 'study-report':
            return report(root, read_json(args.prepared), read_json(args.votes), read_json(args.measurements) if args.measurements else None)
        data = read_object(args.input)
        before = regular_project_path(root, data.pop('before'))
        after = regular_project_path(root, data.pop('after'))
        if max(before.stat().st_size, after.stat().st_size) > 200000:
            raise StudioCoreError('精確字元差異量測限 200 KB，請按章分批', code='UPGRADE_INPUT_INVALID')
        return measured_revision(before.read_bytes(), after.read_bytes(), **data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise StudioCoreError('輸入格式或檔案錯誤，未核准正式狀態', code='UPGRADE_INPUT_INVALID') from exc
