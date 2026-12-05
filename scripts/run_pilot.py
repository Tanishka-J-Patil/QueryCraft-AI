import sys, json, os, datetime, pathlib
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.core.config import get_settings, Settings
from app.providers.groq_client import GroqClient
from app.storage.usage_ledger import UsageLedger
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
from app.services.schema_inspector import SchemaInspector
from pathlib import Path

def load_schema(spider_dir: str, db_id: str) -> any:
    inspector = SchemaInspector()
    # DB files are located under <spider_dir>/database/<db_id>/<db_id>.sqlite
    db_path = Path(spider_dir) / "database" / db_id / f"{db_id}.sqlite"
    return inspector.inspect(db_id, db_path)

def load_manifest():
    with open('benchmark/manifest_75.json', 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data['questions']

def select_questions(all_q, ids):
    return [q for q in all_q if q['question_id'] in ids]

def main():
    settings: Settings = get_settings()
    ledger = UsageLedger(settings.usage_ledger_path)
    client = GroqClient(settings, budget=type('DummyBudget', (), {'check':lambda self, m: None, 'acquire_slot':lambda self: True, 'release_slot':lambda self: None, 'record':lambda self, m, t: None})())
    # Load schema iterator for each db as needed
    questions = select_questions(load_manifest(), [51,54,135,146,393])
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    pilot_dir = pathlib.Path('benchmark') / f'pilot_{timestamp}'
    pilot_dir.mkdir(parents=True, exist_ok=True)
    a1_path = pilot_dir / 'pilot_A1_results.jsonl'
    a2_path = pilot_dir / 'pilot_A2_results.jsonl'
    with a1_path.open('w', encoding='utf-8') as a1_f, a2_path.open('w', encoding='utf-8') as a2_f:
        for q in questions:
            db_id = q['db_id']
            schema = load_schema(settings.spider_dir, db_id)
            # A1
            res_a1 = execute_pipeline_a1(q['question'], schema, settings=settings, groq_client=client, ledger=ledger)
            a1_record = {
                'question_id': q['question_id'],
                'question': q['question'],
                'db_id': db_id,
                'gold_sql': q['query'],
                'generated_sql': getattr(res_a1, 'sql', None),
                'model_used': getattr(res_a1, 'model_used', None),
                'plan': getattr(res_a1, 'plan', None),
                'fallback': getattr(res_a1, 'plan', None).get('is_fallback') if getattr(res_a1, 'plan', None) else False,
                'validation_warnings': getattr(res_a1, 'plan', None).get('validation_warnings') if getattr(res_a1, 'plan', None) else [],
                'status': res_a1.status,
                'is_correct': getattr(res_a1, 'is_correct', None),
                'latency_ms': getattr(res_a1, 'latency_ms', None),
                'tokens_used': getattr(res_a1, 'tokens_used', None),
            }
            a1_f.write(json.dumps(a1_record) + '\n')
            # A2
            res_a2 = execute_pipeline_a2(q['question'], schema, settings=settings, groq_client=client, ledger=ledger)
            a2_record = {
                'question_id': q['question_id'],
                'question': q['question'],
                'db_id': db_id,
                'gold_sql': q['query'],
                'generated_sql': getattr(res_a2, 'sql', None),
                'model_used': getattr(res_a2, 'model_used', None),
                'routing_reason': getattr(res_a2, 'routing_reason', None),
                'escalated': getattr(res_a2, 'escalated', False),
                'status': res_a2.status,
                'is_correct': getattr(res_a2, 'is_correct', None),
                'latency_ms': getattr(res_a2, 'latency_ms', None),
                'tokens_used': getattr(res_a2, 'tokens_used', None),
            }
            a2_f.write(json.dumps(a2_record) + '\n')
    print('Pilot completed. Results in', pilot_dir)

if __name__ == '__main__':
    main()

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.core.config import get_settings, Settings
from app.providers.groq_client import GroqClient
from app.storage.usage_ledger import UsageLedger
from app.services.pipeline_a1 import execute_pipeline_a1
from app.services.pipeline_a2 import execute_pipeline_a2
# # from app.services.schema_inspector import load_schema

def load_manifest():
    with open('benchmark/manifest_75.json', 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data['questions']

def select_questions(all_q, ids):
    return [q for q in all_q if q['question_id'] in ids]

def main():
    settings: Settings = get_settings()
    ledger = UsageLedger(settings.usage_ledger_path)
    client = GroqClient(settings, budget=type('DummyBudget', (), {'check':lambda self, m: None, 'acquire_slot':lambda self: True, 'release_slot':lambda self: None, 'record':lambda self, m, t: None})())
    # Load schema iterator for each db as needed
    questions = select_questions(load_manifest(), [51,54,135,146,393])
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    pilot_dir = pathlib.Path('benchmark') / f'pilot_{timestamp}'
    pilot_dir.mkdir(parents=True, exist_ok=True)
    a1_path = pilot_dir / 'pilot_A1_results.jsonl'
    a2_path = pilot_dir / 'pilot_A2_results.jsonl'
    with a1_path.open('w', encoding='utf-8') as a1_f, a2_path.open('w', encoding='utf-8') as a2_f:
        for q in questions:
            db_id = q['db_id']
            schema = load_schema(settings.spider_dir, db_id)
            # A1
            res_a1 = execute_pipeline_a1(q['question'], schema, settings=settings, groq_client=client, ledger=ledger)
            a1_record = {
                'question_id': q['question_id'],
                'question': q['question'],
                'db_id': db_id,
                'gold_sql': q['query'],
                'generated_sql': res_a1.sql,
                'model_used': res_a1.model_used,
                'plan': getattr(res_a1, 'plan', None),
                'fallback': getattr(res_a1, 'plan', None).get('is_fallback') if getattr(res_a1, 'plan', None) else False,
                'validation_warnings': getattr(res_a1, 'plan', None).get('validation_warnings') if getattr(res_a1, 'plan', None) else [],
                'status': res_a1.status,
                'is_correct': res_a1.is_correct if hasattr(res_a1, 'is_correct') else None,
                'latency_ms': res_a1.latency_ms,
                'tokens_used': res_a1.tokens_used,
            }
            a1_f.write(json.dumps(a1_record) + '\n')
            # A2
            res_a2 = execute_pipeline_a2(q['question'], schema, settings=settings, groq_client=client, ledger=ledger)
            a2_record = {
                'question_id': q['question_id'],
                'question': q['question'],
                'db_id': db_id,
                'gold_sql': q['query'],
                'generated_sql': res_a2.sql,
                'model_used': res_a2.model_used,
                'routing_reason': getattr(res_a2, 'routing_reason', None),
                'escalated': getattr(res_a2, 'escalated', False),
                'status': res_a2.status,
                'is_correct': res_a2.is_correct if hasattr(res_a2, 'is_correct') else None,
                'latency_ms': res_a2.latency_ms,
                'tokens_used': res_a2.tokens_used,
            }
            a2_f.write(json.dumps(a2_record) + '\n')
    print('Pilot completed. Results in', pilot_dir)

if __name__ == '__main__':
    main()
