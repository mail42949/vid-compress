#!/usr/bin/env python3
"""
ربات گروه تلگرام → آپلود روی سایت (هر ۵ دقیقه از GitHub Actions)
مخزن عمومی است: توکن/آدرس/نام فایل هرگز چاپ نمی‌شود.
"""
import os, sys, json, subprocess, urllib.request, urllib.parse, urllib.error, time
import run                                   # compress() و mask() از فشرده‌ساز

SITE = os.environ['SITE_URL'].rstrip('/')
TOKEN = os.environ['SITE_TOKEN']
BOT = os.environ['TG_BOT_TOKEN']
API_ID = os.environ.get('TG_API_ID', '')
API_HASH = os.environ.get('TG_API_HASH', '')
MAX_BYTES = 2000 * 1024 * 1024
VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.mpg', '.mpeg', '.wmv', '.flv', '.3gp', '.ts')
run.mask(BOT, API_HASH)


def site(action, **data):
    body = urllib.parse.urlencode({'action': action, **data}).encode()
    req = urllib.request.Request(SITE + '/tg_api.php', data=body, headers={'X-Compress-Token': TOKEN})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            if e.code == 403: return {'ok': False, 'msg': 'forbidden'}
            time.sleep(5)
        except Exception:
            time.sleep(5)
    return {'ok': False, 'msg': 'site unreachable'}


def bot(method, **params):
    data = urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in params.items()}).encode()
    try:
        with urllib.request.urlopen('https://api.telegram.org/bot%s/%s' % (BOT, method), data=data, timeout=60) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        try: return json.loads(e.read().decode('utf-8'))
        except Exception: return {'ok': False}
    except Exception:
        return {'ok': False}


def reply(chat, msg_id, text):
    bot('sendMessage', chat_id=chat, text=text, reply_to_message_id=msg_id, allow_sending_without_reply=True,
        disable_web_page_preview=True)


def media_of(m):
    """(file_id, file_name, size) اگر پیام ویدیو باشد"""
    for kind in ('video', 'animation', 'video_note'):
        if kind in m:
            v = m[kind]; return v['file_id'], v.get('file_name') or '', int(v.get('file_size') or 0)
    d = m.get('document')
    if d and ((d.get('mime_type') or '').startswith('video/') or (d.get('file_name') or '').lower().endswith(VIDEO_EXT)):
        return d['file_id'], d.get('file_name') or '', int(d.get('file_size') or 0)
    return None


def download(file_id, size, dst):
    if 0 < size <= 20 * 1024 * 1024:
        r = bot('getFile', file_id=file_id)
        if r.get('ok'):
            url = 'https://api.telegram.org/file/bot%s/%s' % (BOT, r['result']['file_path'])
            p = subprocess.run(['curl', '-sS', '-L', '--fail', '--retry', '3', '-o', dst, url], capture_output=True)
            if p.returncode == 0: return
    # فایل بزرگ: با API اصلی تلگرام (MTProto)
    if not API_ID or not API_HASH: raise RuntimeError('no api id')
    try:
        import telethon, pyrogram  # noqa
    except ImportError:
        p = subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', '--break-system-packages', 'telethon', 'cryptg', 'pyrogram'], capture_output=True, text=True)
        print('pip rc', p.returncode, (p.stderr or p.stdout)[-300:])
        import importlib, site; importlib.invalidate_caches()
        sys.path.extend(site.getsitepackages() + [site.getusersitepackages()])
    from telethon.sync import TelegramClient
    from telethon.sessions import StringSession
    from telethon import utils
    c = TelegramClient(StringSession(), int(API_ID), API_HASH)
    c.start(bot_token=BOT)
    try:
        from pyrogram.file_id import FileId
        from telethon import types
        fid = FileId.decode(file_id)
        print('fileid dc', fid.dc_id, 'type', str(fid.file_type), 'refl', len(fid.file_reference or b''))
        loc = types.InputDocumentFileLocation(id=fid.media_id, access_hash=fid.access_hash,
                                              file_reference=fid.file_reference or b'', thumb_size='')
        c.download_file(loc, file=dst, file_size=size or None, dc_id=fid.dc_id)
        print('downloaded', os.path.exists(dst) and os.path.getsize(dst))
    finally:
        c.disconnect()
    if not os.path.exists(dst) or os.path.getsize(dst) == 0: raise RuntimeError('download failed')


def publish(path, name, suffix, title, sender):
    """فایل را روی هاست دانلود می‌گذارد و در سایت ثبت می‌کند → لینک"""
    p = site('prep', name=name, suffix=suffix)
    if not p.get('ok'): raise RuntimeError(p.get('msg', 'prep failed'))
    ftp, rp = p['ftp'], p['remote_path']
    run.mask(ftp['host'], ftp['user'], ftp['pass'], rp, os.path.basename(rp))
    url = 'ftp://%s:%d/%s' % (ftp['host'], ftp['port'], urllib.parse.quote(rp.lstrip('/')))
    r = subprocess.run(['curl', '-sS', '--fail', '--retry', '4', '--retry-delay', '5', '--ftp-create-dirs', '--ftp-pasv',
                        '-u', ftp['user'] + ':' + ftp['pass'], '-T', path, url], capture_output=True)
    if r.returncode != 0: raise RuntimeError('upload failed')
    d = site('done', remote_path=rp, size=os.path.getsize(path), title=title, sender=sender)
    if not d.get('ok'): raise RuntimeError(d.get('msg', 'register failed'))
    run.mask(d['url'])
    return d['url']


def ensure_ffmpeg():
    import shutil
    if not shutil.which('ffprobe'):
        subprocess.run('sudo apt-get update -qq && sudo apt-get install -y -qq ffmpeg', shell=True, check=True, capture_output=True)


def mb(n): return '%.1f' % (n / 1048576)


def handle(m, cfg):
    chat, mid = m['chat']['id'], m['message_id']
    fid, fname, size = media_of(m)
    frm = m.get('from') or {}
    sender = frm.get('username') or frm.get('first_name') or ''
    if cfg['admins_only'] and not m.get('sender_chat'):
        st = (bot('getChatMember', chat_id=chat, user_id=frm.get('id', 0)).get('result') or {}).get('status')
        if st not in ('creator', 'administrator'): return
    if size > MAX_BYTES:
        reply(chat, mid, '❌ حجم فایل بیشتر از ۲ گیگابایت است و تلگرام اجازه‌ی دریافتش را نمی‌دهد.'); return
    name = fname or ('video_%d.mp4' % mid)
    if not name.lower().endswith(VIDEO_EXT): name += '.mp4'
    base = os.path.splitext(name)[0]
    reply(chat, mid, '⏳ ویدیو دریافت شد و در حال پردازش است. بسته به حجم چند دقیقه تا نیم ساعت طول می‌کشد؛ لطفاً دوباره نفرستید، لینک همین‌جا می‌آید.')
    try:
        download(fid, size, 'in.bin')
        mode, lines = cfg['mode'], []
        insize = os.path.getsize('in.bin')
        if mode in ('off', 'both'):
            lines.append('🎬 فایل اصلی (%s MB):\n%s' % (mb(insize), publish('in.bin', name, '', name, sender)))
        tgt = int(cfg['target_mb']) * 1048576
        if mode == 'only' and insize <= tgt * 1.2:
            lines.append('🎬 فایل از قبل کم‌حجم است (%s MB):\n%s' % (mb(insize), publish('in.bin', name, '', name, sender)))
        elif mode in ('only', 'both') and insize > tgt * 1.2:
            ensure_ffmpeg()
            small = run.compress('in.bin', 'out.mp4', int(cfg['target_mb']))
            lines.append('📉 نسخه‌ی کم‌حجم (%s MB):\n%s' % (mb(small), publish('out.mp4', base + '.mp4', 'small', base + ' (کم‌حجم).mp4', sender)))
        if cfg.get('folder_rel'):
            lines.append('📁 پوشه‌ی «%s»:\n%s/index.php?view=%s' % (cfg.get('folder_label', ''), SITE, urllib.parse.quote(cfg['folder_rel'])))
        reply(chat, mid, '✅ آپلود شد\n\n' + '\n\n'.join(lines))
    except Exception as e:
        print('error:', type(e).__name__, str(e)[:80])
        reply(chat, mid, '❌ خطا در پردازش این فایل: ' + str(e)[:80])
    finally:
        for f in ('in.bin', 'out.mp4'):
            if os.path.exists(f): os.remove(f)


def main():
    c = site('cfg')
    if not c.get('ok'): print('site error'); return 1
    cfg = c['cfg']
    r = bot('getUpdates', offset=int(cfg['offset']), limit=30, timeout=0, allowed_updates=['message'])
    if not r.get('ok'): print('telegram error'); return 1
    for u in r['result']:
        site('ack', offset=u['update_id'] + 1)                     # اول تأیید؛ هر پیام فقط یک بار پردازش می‌شود
        m = u.get('message')
        if not m or m['chat']['type'] not in ('group', 'supergroup'): continue
        site('seen', chat_id=m['chat']['id'], title=m['chat'].get('title', ''))
        if not cfg['enabled'] or str(m['chat']['id']) != str(cfg['group_id']) or not media_of(m): continue
        handle(m, cfg)
    print('checked', len(r['result']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
