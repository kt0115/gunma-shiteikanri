import json, os, sys, tempfile
from pathlib import Path
from urllib.parse import urlsplit
from pywebpush import webpush

def send(title, body):
    raw=os.environ.get('WEB_PUSH_CONFIG','')
    if not raw:
        print('Direct push is not configured; GitHub alerts remain enabled.')
        return False
    config=json.loads(raw)
    sub=config['subscription']
    endpoint=urlsplit(sub['endpoint'])
    if endpoint.scheme!='https' or not endpoint.hostname or not endpoint.hostname.endswith('.push.apple.com'):
        raise ValueError('Only Apple Web Push endpoints are supported')
    with tempfile.TemporaryDirectory() as folder:
        key=Path(folder)/'vapid.pem'
        key.write_text(config['private_key'])
        key.chmod(0o600)
        try:
            webpush(subscription_info=sub,data=json.dumps({'title':title,'body':body},ensure_ascii=False),vapid_private_key=str(key),vapid_claims={'sub':'https://github.com/kt0115'},ttl=86400,timeout=20)
        except Exception:
            print('Push delivery failed; check subscription and secret configuration.',file=sys.stderr)
            return False
    print('Push service accepted notification.')
    return True

if __name__=='__main__':
    if '--test' in sys.argv:
        sys.exit(0 if send('指定管理者情報','直接プッシュ通知の受信テストです。') else 1)
    path=Path('push-message.json')
    if path.exists():
        data=json.loads(path.read_text())
        send(data['title'],data['body'])
