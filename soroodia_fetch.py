#!/usr/bin/env python3
"""
گرفتن فایل از لینک برای یک سایت خصوصی — هر ۵ دقیقه از GitHub Actions اجرا می‌شود.

poll : «کار بعدی» را از سایت می‌گیرد و در job.json می‌گذارد (اگر نبود، تمام).
run  : فایل را از لینک می‌گیرد، ویدیو را به حدود ۳۰ مگابایت می‌رساند (صوت را mp3 می‌کند)،
       روی سرور دانلود می‌گذارد و به سایت خبر می‌دهد.

این مخزن عمومی است: هیچ رمز، آدرس یا نام فایلی نباید در لاگ چاپ شود.
همه‌ی مقدارهای حساس قبل از هر کاری mask می‌شوند و فایل‌ها با نام ثابت کار می‌کنند.
"""
import os, sys, json, subprocess, time, re, urllib.request, urllib.parse

SITE = os.environ.get('SOROODIA_URL', 'https://soroodia.com').rstrip('/')
TOKEN = os.environ.get('SOROODIA_FETCH_TOKEN', '')
AUDIO_KBPS = 64
MAX_FFMPEG_SECONDS = 50 * 60


def mask(*vals):
    for v in vals:
        if v:
            print('::add-mask::' + str(v).replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A'))


def api(action, **data):
    body = urllib.parse.urlencode({'action': action, **data}).encode()
    req = urllib.request.Request(SITE + '/api/v1/fetch-worker', data=body, headers={
        'X-Fetch-Token': TOKEN, 'X-Client': 'app', 'Accept': 'application/json', 'User-Agent': 'fetch-worker'})
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception:
            time.sleep(5)
    return {'ok': False}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def set_output(k, v):
    p = os.environ.get('GITHUB_OUTPUT')
    if p:
        with open(p, 'a') as f:
            f.write('%s=%s\n' % (k, v))


def poll():
    if not TOKEN:
        print('no token'); set_output('has_job', 'false'); return 0
    resp = api('next')
    job = (resp.get('data') or {}).get('job') if resp.get('ok') else None
    if not job:
        print('no job'); set_output('has_job', 'false'); return 0
    mask(job['src'], urllib.parse.quote(job['src'], safe=''), job['base'], job['ftp']['host'], job['ftp']['user'], job['ftp']['pass'], job['ftp']['dir'])
    with open('job.json', 'w') as f:
        json.dump(job, f)
    set_output('has_job', 'true')
    print('job found')
    return 0


def looks_html(path):
    try:
        with open(path, 'rb') as f:
            head = f.read(512).lstrip().lower()
        return head.startswith(b'<!doctype html') or head.startswith(b'<html')
    except Exception:
        return False


def html_hint(path):
    """عنوان صفحه‌ی وب که به‌جای فایل آمده (برای پیام خطا در پنل، نه در لاگ)"""
    try:
        txt = open(path, 'rb').read(60000).decode('utf-8', 'ignore')
        m = re.search(r'<title>(.*?)</title>', txt, re.S | re.I)
        t = re.sub(r'\s+', ' ', m.group(1)).strip() if m else ''
        if 'quota' in txt.lower() or 'too many users' in txt.lower():
            t = 'سهمیه‌ی دانلود درایو پر شده ' + t
        return t[:60]
    except Exception:
        return ''


class DlError(Exception):
    pass


def drive_id(u):
    m = re.search(r'/file/d/([A-Za-z0-9_-]{10,})', u) or re.search(r'[?&]id=([A-Za-z0-9_-]{10,})', u)
    return m.group(1) if m else None


def download(src, dst):
    u = src.strip()
    notes = []
    if 'drive.google.com' in u or 'docs.google.com' in u:
        fid = drive_id(u)
        if not fid:
            raise DlError('نشانی درایو را نفهمیدم')
        # ۱) gdown
        r = run(['timeout', '3000', 'gdown', '-q', '-O', dst, 'https://drive.google.com/uc?id=' + fid])
        if r.returncode == 0 and os.path.exists(dst) and not looks_html(dst):
            return True
        notes.append('gdown:' + (r.stderr or '').strip().splitlines()[-1][:70] if (r.stderr or '').strip() else 'gdown نشد')
        if os.path.exists(dst):
            os.remove(dst)
        # ۲) نشانی مستقیم با تأیید اسکن ویروس
        for url in ('https://drive.usercontent.google.com/download?id=%s&export=download&confirm=t' % fid,
                    'https://drive.google.com/uc?export=download&confirm=t&id=' + fid):
            r = run(['curl', '-sS', '-L', '--connect-timeout', '30', '--max-time', '3000', '--speed-limit', '2000', '--speed-time', '90', '--retry', '2', '--retry-delay', '5', '-A', 'Mozilla/5.0', '-o', dst, url])
            if r.returncode == 0 and os.path.exists(dst):
                if not looks_html(dst):
                    return True
                notes.append('وب:' + html_hint(dst))
                os.remove(dst)
        raise DlError('درایو فایل را نداد (' + ' | '.join(n for n in notes if n)[:120] + ')')
    if 'dropbox.com' in u:
        u = re.sub(r'([?&])dl=0', r'\1dl=1', u)
        if 'dl=1' not in u:
            u += ('&' if '?' in u else '?') + 'dl=1'
    r = run(['curl', '-sS', '-L', '--fail', '--connect-timeout', '30', '--max-time', '3000', '--speed-limit', '2000', '--speed-time', '90', '--retry', '2', '--retry-delay', '5', '-A', 'Mozilla/5.0', '-o', dst, u])
    if r.returncode != 0 or not os.path.exists(dst):
        raise DlError('دریافت از لینک نشد (کد %d%s)' % (r.returncode, '، احتمالاً آن سایت ورود از خارج ایران را بسته است' if r.returncode in (7, 28, 35, 52, 56) else ''))
    if looks_html(dst):
        raise DlError('به‌جای فایل یک صفحه‌ی وب آمد: ' + html_hint(dst))
    return True


def probe(path):
    r = run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,height:format=duration', '-of', 'json', path])
    try:
        j = json.loads(r.stdout or '{}')
    except Exception:
        return 0, 0, False
    streams = j.get('streams') or []
    has_v = any(s.get('codec_type') == 'video' for s in streams)
    h = max([int(s.get('height') or 0) for s in streams if s.get('codec_type') == 'video'] or [0])
    dur = float((j.get('format') or {}).get('duration', 0) or 0)
    return dur, h, has_v


def pick_height(vkbps):
    for kbps, h in ((1500, 720), (900, 540), (500, 480), (250, 360)):
        if vkbps >= kbps:
            return h
    return 240


def compress_video(src, dst, target_mb, dur, src_h):
    target = target_mb * 1024 * 1024
    vk = max(60, (target * 0.93 * 8 / dur) / 1000 - AUDIO_KBPS)
    start = time.time()
    for _ in range(3):
        h = min(pick_height(vk), src_h) if src_h else pick_height(vk)
        left = MAX_FFMPEG_SECONDS - (time.time() - start)
        if left < 60:
            raise RuntimeError('time budget exhausted')
        cmd = ['ffmpeg', '-y', '-v', 'error', '-i', src, '-map', '0:v:0', '-map', '0:a:0?',
               '-vf', 'scale=-2:%d,format=yuv420p' % h, '-c:v', 'libx264', '-preset', 'superfast',
               '-b:v', '%dk' % vk, '-maxrate', '%dk' % (vk * 1.2), '-bufsize', '%dk' % (vk * 2),
               '-c:a', 'aac', '-b:a', '%dk' % AUDIO_KBPS, '-ac', '2', '-movflags', '+faststart', dst]
        r = run(cmd, timeout=left)
        if r.returncode != 0:
            raise RuntimeError('ffmpeg failed')
        size = os.path.getsize(dst)
        if size <= target * 1.05:
            return size
        vk *= (target * 0.93) / size * 0.97
    return os.path.getsize(dst)


def upload(local, ftp, rel):
    """rel مثل video/نام.mp4 ؛ اول با مسیر کامل (/www/...) و اگر نشد با مسیر نسبی"""
    last = None
    for base in (ftp['dir'].strip('/'), ''):
        path = (base + '/' + rel).lstrip('/')
        url = 'ftp://%s:%d/%s' % (ftp['host'], ftp['port'], urllib.parse.quote(path))
        r = run(['curl', '-sS', '--fail', '--ssl', '-k', '--connect-timeout', '30', '--max-time', '1500', '--ftp-pasv',
                 '-u', ftp['user'] + ':' + ftp['pass'], '-T', local, url])
        if r.returncode == 0:
            return 0
        last = r.returncode
    return last or 1


def main_run():
    job = json.load(open('job.json'))
    jid = job['id']
    try:
        print('downloading…')
        download(job['src'], 'in.bin')
        size_in = os.path.getsize('in.bin')
        print('input %.1f MB' % (size_in / 1048576))
        api('progress', id=jid, msg='دریافت شد (%d مگابایت)؛ در حال کم‌حجم شدن' % (size_in // 1048576))
        dur, h, has_v = probe('in.bin')
        if dur <= 0:
            raise RuntimeError('فایل دریافت شد ولی صوت یا تصویر نیست')
        if has_v:
            kind, ext, out = 'video', 'mp4', 'out.mp4'
            size = 0
            if size_in <= job['target_mb'] * 1024 * 1024:
                # از قبل کم‌حجم است: فقط بسته‌بندی دوباره (بدون افت کیفیت)؛ اگر نشد، مثل بقیه فشرده می‌شود
                r = run(['ffmpeg', '-y', '-v', 'error', '-i', 'in.bin', '-c', 'copy', '-movflags', '+faststart', out], timeout=900)
                if r.returncode == 0 and os.path.exists(out):
                    size = os.path.getsize(out)
            if not size:
                print('compressing…')
                size = compress_video('in.bin', out, job['target_mb'], dur, h)
        else:
            kind, ext, out = 'audio', 'mp3', 'out.mp3'
            r = run(['ffmpeg', '-y', '-v', 'error', '-i', 'in.bin', '-vn', '-c:a', 'libmp3lame', '-b:a', '128k', out], timeout=1800)
            if r.returncode != 0:
                raise RuntimeError('تبدیل صوت نشد')
            size = os.path.getsize(out)
        print('output %.1f MB, %d s long' % (size / 1048576, dur))
        os.remove('in.bin')
        rel = '%s/%s.%s' % (kind, job['base'], ext)
        print('uploading…')
        api('progress', id=jid, msg='کم‌حجم شد (%d مگابایت)؛ در حال آپلود روی سرور دانلود' % (size // 1048576))
        code = upload(out, job['ftp'], rel)
        if code:
            raise RuntimeError('آپلود روی سرور دانلود نشد (کد %d)' % code)
        res = api('done', id=jid, remote=rel, size=size, duration=int(dur))
        if not res.get('ok'):
            raise RuntimeError('سایت نتیجه را نپذیرفت')
        print('done')
        return 0
    except Exception as e:
        msg = str(e)[:190]
        print('error:', type(e).__name__)
        api('fail', id=jid, msg=msg)
        return 1


if __name__ == '__main__':
    sys.exit(poll() if (len(sys.argv) > 1 and sys.argv[1] == 'poll') else main_run())
