#!/usr/bin/env python3
"""
گرفتن فایل از لینک برای یک سایت خصوصی — هر ۵ دقیقه از GitHub Actions اجرا می‌شود.

poll : «کار بعدی» را از سایت می‌گیرد و در job.json می‌گذارد (اگر نبود، تمام).
run  : فایل را از لینک می‌گیرد، ویدیو را به حدود ۳۰ مگابایت می‌رساند (صوت را mp3 می‌کند)،
       روی سرور دانلود می‌گذارد و به سایت خبر می‌دهد.

این مخزن عمومی است: هیچ رمز، آدرس یا نام فایلی نباید در لاگ چاپ شود.
همه‌ی مقدارهای حساس قبل از هر کاری mask می‌شوند و فایل‌ها با نام ثابت کار می‌کنند.
"""
import os, sys, json, subprocess, time, re, urllib.request, urllib.parse, urllib.error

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
    if job.get('ai'):
        mask(job['ai']['account'], job['ai']['token'])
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
        import threading
        stop = {'v': False}

        def watch():
            while not stop['v']:
                time.sleep(9)
                if os.path.exists(dst):
                    report('دانلود از درایو: %s مگابایت' % fa(mb(os.path.getsize(dst))), 1)
        threading.Thread(target=watch, daemon=True).start()
        try:
            r = run(['timeout', '3000', 'gdown', '-q', '-O', dst, 'https://drive.google.com/uc?id=' + fid])
        finally:
            stop['v'] = True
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
    if 'aparat.com' in u:
        # آپارات: با yt-dlp، کیفیت مناسب (حداکثر ۷۲۰)؛ بعد مثل بقیه کم‌حجم می‌شود
        import glob
        for f in glob.glob('aparat_in.*'):
            os.remove(f)
        report('دانلود از آپارات…', 0)
        r = run(['timeout', '1800', 'yt-dlp', '-q', '--no-warnings', '--no-playlist', '-f', 'bv*[height<=720]+ba/b[height<=720]/b', '--merge-output-format', 'mp4', '-o', 'aparat_in.%(ext)s', u])
        got = [f for f in glob.glob('aparat_in.*') if not f.endswith(('.part', '.ytdl'))]
        if r.returncode == 0 and got:
            os.replace(got[0], dst)
            return True
        err = ((r.stderr or '').strip().splitlines() or [''])[-1][:110]
        raise DlError('دانلود از آپارات نشد (%s)' % (err or 'شاید آپارات دسترسی از خارج از ایران را بسته است'))
    if 'dropbox.com' in u:
        u = re.sub(r'([?&])dl=0', r'\1dl=1', u)
        if 'dl=1' not in u:
            u += ('&' if '?' in u else '?') + 'dl=1'
    host = re.match(r'(https?://[^/]+)/', u + '/')
    ref = (host.group(1) + '/') if host else ''
    variants = [u]
    if '?' not in u:
        variants.append(u + '?play')      # بعضی سایت‌ها (مثل uupload) نشانی پخش را با ?play می‌دهند
    last_code, status = 0, 0
    for v in variants:
        if have_aria():
            report('شروع دانلود با چند اتصال هم‌زمان…', 0)
            if aria_download(v, dst, ref) and not looks_html(dst):
                return True
            for f in (dst, dst + '.aria2'):
                if os.path.exists(f):
                    os.remove(f)
            report('دانلود چنداتصالی نشد؛ روش ساده امتحان می‌شود…', 0)
        r = curl_download(v, dst, ref)
        if r.returncode == 0 and os.path.exists(dst):
            if not looks_html(dst):
                return True
            raise DlError('به‌جای فایل یک صفحه‌ی وب آمد: ' + html_hint(dst))
        last_code = r.returncode
        h = run(['curl', '-sI', '-L', '-o', '/dev/null', '-w', '%{http_code}', '--connect-timeout', '20', '--max-time', '40', '-A', 'Mozilla/5.0', '-e', ref, v])
        try:
            status = int((h.stdout or '0').strip())
        except ValueError:
            status = 0
        if os.path.exists(dst):
            os.remove(dst)
    why = {404: 'فایل روی آن سایت پیدا نمی‌شود (پاک شده یا نشانی اشتباه است)', 403: 'آن سایت اجازه‌ی دانلود نمی‌دهد (لینک خصوصی یا منقضی)', 401: 'آن سایت رمز می‌خواهد'}.get(status, '')
    if not why and last_code in (7, 28, 35, 52, 56):
        why = 'احتمالاً آن سایت ورود از خارج ایران را بسته است'
    raise DlError('دریافت از لینک نشد (کد %d، پاسخ سایت %d%s)' % (last_code, status, '؛ ' + why if why else ''))
    if looks_html(dst):
        raise DlError('به‌جای فایل یک صفحه‌ی وب آمد: ' + html_hint(dst))
    return True


JID = {'id': 0, 'last': 0.0, 'msg': ''}


def report(msg, every=9):
    """پیام پیشرفت را (حداکثر هر چند ثانیه یک‌بار) به سایت می‌فرستد"""
    now = time.time()
    if not JID['id'] or msg == JID['msg'] or now - JID['last'] < every:
        return
    JID['last'], JID['msg'] = now, msg
    api('progress', id=JID['id'], msg=msg[:180])


def mb(n):
    return '%.0f' % (n / 1048576.0)


def fa(n):
    return str(n).translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))


def run_watch(cmd, timeout, on_chunk):
    """فرمان را اجرا می‌کند و خروجی (stdout+stderr) را تکه‌تکه به on_chunk می‌دهد؛ (کد برگشتی، آخرین متن)"""
    import select
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    start, tail = time.time(), ''
    while True:
        if time.time() - start > timeout:
            p.kill()
            p.wait()
            raise subprocess.TimeoutExpired(cmd, timeout)
        r, _, _ = select.select([p.stdout], [], [], 2)
        if r:
            data = os.read(p.stdout.fileno(), 65536)
            if not data:
                break
            txt = data.decode('utf-8', 'replace')
            tail = (tail + txt)[-3000:]
            try:
                on_chunk(tail)
            except Exception:
                pass
        elif p.poll() is not None:
            break
    p.wait()
    return p.returncode, tail


def content_length(u):
    r = run(['curl', '-sIL', '--connect-timeout', '20', '--max-time', '40', '-A', 'Mozilla/5.0', u])
    n = 0
    for m in re.finditer(r'(?im)^content-length:\s*(\d+)', r.stdout or ''):
        n = int(m.group(1))
    return n


def have_aria():
    return subprocess.run(['which', 'aria2c'], capture_output=True).returncode == 0


def aria_download(u, dst, ref=''):
    """دانلود با ۱۶ اتصال هم‌زمان؛ درصد و سرعت زنده گزارش می‌شود. True اگر شد"""
    def on_chunk(t):
        m = None
        for m in re.finditer(r'([\d.]+)((?:[KMG]i)?B)/([\d.]+)((?:[KMG]i)?B)\((\d+)%\).*?DL:([\d.]+)((?:[KMG]i)?B)', t):
            pass
        if m:
            report('دانلود %s٪ (%s %s در هر ثانیه)' % (fa(m.group(5)), fa(m.group(6)), {'KiB': 'کیلوبایت', 'MiB': 'مگابایت', 'GiB': 'گیگابایت'}.get(m.group(7), m.group(7))))
    cmd = ['aria2c', '-x16', '-s16', '-k1M', '--file-allocation=none', '--max-tries=3', '--retry-wait=5', '--connect-timeout=30', '--timeout=60',
           '--lowest-speed-limit=2K', '--summary-interval=5', '--console-log-level=error', '--download-result=hide', '--allow-overwrite=true',
           '--auto-file-renaming=false', '-U', 'Mozilla/5.0'] + (['--referer=' + ref] if ref else []) + ['-d', '.', '-o', dst, u]
    try:
        code, _ = run_watch(cmd, 3000, on_chunk)
    except subprocess.TimeoutExpired:
        code = 1
    return code == 0 and os.path.exists(dst) and not os.path.exists(dst + '.aria2')


def curl_download(u, dst, ref=''):
    total = content_length(u)
    stop = {'v': False}

    def watch():
        last, t0 = 0, time.time()
        while not stop['v']:
            time.sleep(9)
            if os.path.exists(dst):
                cur = os.path.getsize(dst)
                sp = (cur - last) / 9.0
                last = cur
                if total:
                    report('دانلود %s٪ (%s مگابایت از %s)' % (fa(int(cur * 100 / total)), fa(mb(cur)), fa(mb(total))), 1)
                else:
                    report('دانلود شد: %s مگابایت' % fa(mb(cur)), 1)
    import threading
    th = threading.Thread(target=watch, daemon=True)
    th.start()
    try:
        r = run(['curl', '-sS', '-L', '--fail', '--connect-timeout', '30', '--max-time', '3000', '--speed-limit', '2000', '--speed-time', '90',
                 '--retry', '2', '--retry-delay', '5', '-A', 'Mozilla/5.0'] + (['-e', ref] if ref else []) + ['-o', dst, u])
    finally:
        stop['v'] = True
    return r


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
        cmd[4:4] = ['-progress', 'pipe:1', '-nostats']

        def on_chunk(t):
            ms = re.findall(r'out_time_(?:us|ms)=(\d+)', t)
            if ms and dur:
                done = int(ms[-1]) / 1e6
                report('کم‌حجم کردن %s٪' % fa(min(99, int(done * 100 / dur))))
        code, _ = run_watch(cmd, left, on_chunk)
        if code != 0:
            raise RuntimeError('ffmpeg failed')
        size = os.path.getsize(dst)
        if size <= target * 1.05:
            return size
        vk *= (target * 0.93) / size * 0.97
    return os.path.getsize(dst)


def upload(local, ftp, rel, label=False):
    """rel مثل video/نام.mp4 ؛ اول با مسیر کامل (/www/...) و اگر نشد با مسیر نسبی"""
    last = None
    for base in (ftp['dir'].strip('/'), ''):
        path = (base + '/' + rel).lstrip('/')
        url = 'ftp://%s:%d/%s' % (ftp['host'], ftp['port'], urllib.parse.quote(path))
        def on_chunk(t):
            m = re.findall(r'(\d+(?:\.\d+)?)%', t)
            if m and label:
                report('آپلود روی سرور دانلود %s٪' % fa(int(float(m[-1]))))
        try:
            code, _ = run_watch(['curl', '-#', '--fail', '--ssl', '-k', '--connect-timeout', '30', '--max-time', '1500', '--ftp-pasv',
                                 '-u', ftp['user'] + ':' + ftp['pass'], '-T', local, url], 1600, on_chunk)
        except subprocess.TimeoutExpired:
            code = 28
        class _R:
            returncode = code
        r = _R()
        if r.returncode == 0:
            return 0
        last = r.returncode
    return last or 1


CF_MODELS = ['@cf/meta/llama-4-scout-17b-16e-instruct', '@cf/meta/llama-3.2-11b-vision-instruct']
CF_PROMPT = ('این تصویر یک فریم از یک نماهنگ سرود فارسی است. فقط اگر روی تصویر اسم افراد همراه با عنوان نقش‌شان '
             '(مثلاً «شاعر: علی رضایی» یا «تدوین: حسن احمدی») واقعاً نوشته شده، آن‌ها را بخوان. '
             'خروجی فقط یک JSON به این شکل باشد: {"people":[{"role":"...","name":"..."}]}. '
             'اگر چند نفر کنار هم یا زیر هم نوشته شده‌اند (حتی با فاصله‌ی کم، خط‌تیره یا «و»)، هر نفر را در یک ورودی جدا بنویس؛ اسم هر نفر معمولاً دو یا سه کلمه است و هرگز دو نفر را در یک «name» نگذار. فقط چیزی را بنویس که روی تصویر نوشته شده است؛ حدس نزن و فهرست نقش‌ها را از خودت نساز. '
             'اگر اسم و نقشی نوشته نشده فقط بنویس: {"people":[]}')
ROLE_WORDS = ['شاعر', 'آهنگساز', 'آهنگسازی', 'تنظیم', 'تنظیمگر', 'خواننده', 'تدوین', 'تدوینگر', 'تصویربردار', 'تصویربرداری', 'فیلمبردار',
              'فیلمبرداری', 'کارگردان', 'کارگردانی', 'تهیهکننده', 'تهیه', 'نویسنده', 'فیلمنامه', 'سناریو', 'مدیر', 'سرپرست', 'طراح', 'طراحی',
              'میکس', 'مسترینگ', 'صدابردار', 'صداگذار', 'صدابرداری', 'صداگذاری', 'گریم', 'عکاس', 'دستیار', 'گوینده', 'بازیگر', 'تولید',
              'انیمیشن', 'جلوههای', 'گرافیک', 'موشنگرافی', 'نریشن', 'هماهنگی', 'مجری', 'ساخت']


def norm(t):
    return re.sub(r'[\s\u200c\-_]+', '', t or '')


def is_role(t):
    n = norm(t)
    return bool(n) and any(w in n for w in ROLE_WORDS)


def frame_times(dur):
    ts = [2, 5, 8] + [dur - x for x in (28, 22, 16, 10, 5, 2)]
    out = []
    for t in ts:
        t = max(0.5, min(t, dur - 0.5))
        if all(abs(t - o) > 1.5 for o in out):
            out.append(t)
    return out


def extract_frames(src, dur):
    files = []
    for i, t in enumerate(frame_times(dur)):
        f = 'frame%d.jpg' % i
        r = run(['ffmpeg', '-y', '-v', 'error', '-ss', '%.1f' % t, '-i', src, '-frames:v', '1', '-vf', 'scale=1280:-2', '-q:v', '3', f], timeout=120)
        if r.returncode == 0 and os.path.exists(f):
            files.append(f)
    return files


def cf_call(ai, model, payload):
    req = urllib.request.Request(
        'https://api.cloudflare.com/client/v4/accounts/%s/ai/run/%s' % (ai['account'], model),
        data=json.dumps(payload).encode(), headers={'Authorization': 'Bearer ' + ai['token'], 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode('utf-8')), None
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode('utf-8'))
            err = '; '.join(str(x.get('message', '')) for x in body.get('errors', []))[:120]
        except Exception:
            err = ''
        return None, 'HTTP %d %s' % (e.code, err)
    except Exception as e:
        return None, type(e).__name__


_model = {'name': None}


def read_frame(ai, path):
    import base64
    b64 = base64.b64encode(open(path, 'rb').read()).decode()
    url = 'data:image/jpeg;base64,' + b64
    payload = {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': CF_PROMPT}, {'type': 'image_url', 'image_url': {'url': url}}]}], 'max_tokens': 700}
    models = [_model['name']] if _model['name'] else CF_MODELS
    last = 'no model'
    for m in models:
        res, err = cf_call(ai, m, payload)
        if err and 'agree' in err.lower():
            cf_call(ai, m, {'prompt': 'agree'})
            res, err = cf_call(ai, m, payload)
        if err:
            res2, err2 = cf_call(ai, m, {'messages': [{'role': 'user', 'content': CF_PROMPT}], 'image': url, 'max_tokens': 700})
            if not err2:
                res, err = res2, None
        if err:
            last = err
            continue
        _model['name'] = m
        r = (res or {}).get('result') or {}
        resp = r.get('response')
        if isinstance(resp, (dict, list)):
            resp = json.dumps(resp, ensure_ascii=False)
        return str(resp or ''), None
    return None, last


def parse_people(txt):
    """از پاسخ مدل جفت‌های (نقش، نام) را درمی‌آورد؛ اول JSON، بعد خط‌های «نام:/نقش:»"""
    out = []
    m = re.search(r'\{.*\}|\[.*\]', txt or '', re.S)
    if m:
        try:
            j = json.loads(m.group(0))
            lst = j.get('people', []) if isinstance(j, dict) else j
            for p in lst or []:
                if isinstance(p, dict):
                    out.append((str(p.get('role', '')).strip(), str(p.get('name', '')).strip()))
        except Exception:
            pass
    if not out:
        name = role = ''
        for l in (txt or '').splitlines():
            l = l.replace('*', '').strip()
            mm = re.match(r'^(نام|نقش)\s*[:：]\s*(.+)$', l)
            if not mm:
                continue
            if mm.group(1) == 'نام':
                name = mm.group(2).strip()
            else:
                role = mm.group(2).strip()
            if name and role:
                out.append((role, name)); name = role = ''
    return out


def expand_roles(txt, pairs):
    """اگر مدل یک ورودی با دو نقش و دو نام داد (مثلاً «سرپرست و مدیر تولید» با «الف و ب») نقش‌ها را به ترتیب جفت می‌کنیم"""
    out = []
    groups = {}
    for role, name in pairs:
        groups.setdefault(role, []).append(name)
    for role, names in groups.items():
        roles = [r.strip() for r in re.split(r'\s+و\s+', role) if r.strip()]
        if len(roles) > 1 and len(roles) == len(names):
            out += list(zip(roles, names))
        else:
            out += [(role, n) for n in names]
    return out


def good_pair(role, name):
    if not role or not name or len(name) < 3 or len(name) > 40 or len(role) > 40:
        return False
    if not is_role(role) or is_role(name) or ',' in name or '،' in name or ':' in name:
        return False
    if name in ('هیچ', 'نامشخص', 'نام') or len(name.split()) > 5:
        return False
    return True


def read_credits(ai, src, dur):
    """خط‌های «نقش: نام» از چند فریم؛ (متن، یادداشت برای پنل)"""
    frames = extract_frames(src, dur)
    if not frames:
        return '', 'فریمی از ویدیو گرفته نشد'
    by_name, order, errs, last = {}, [], 0, ''
    for f in frames:
        txt, err = read_frame(ai, f)
        os.remove(f)
        if err:
            errs += 1
            last = err
            if errs >= 2 and not by_name:
                return '', 'هوش مصنوعی خطا داد: ' + last
            continue
        pairs = []
        for role, name in parse_people(txt):
            for one in re.split(r'\s+و\s+|\s+[-–—]\s+|[،,/]\s*', name or ''):
                pairs.append((role, one.strip()))
        # «سرپرست و مدیر تولید: الف و ب» → دو نقش و دو نفر: به ترتیب جفت می‌شوند
        for role, name in expand_roles(txt, pairs):
            if not good_pair(role, name):
                continue
            k = norm(name)
            if k not in by_name:
                by_name[k] = [name, []]
                order.append(k)
            if norm(role) not in [norm(x) for x in by_name[k][1]]:
                by_name[k][1].append(role)
    if not by_name:
        return '', 'اسمی با نقش روی تصویرها پیدا نشد'
    lines = ['%s: %s' % (' و '.join(by_name[k][1]), by_name[k][0]) for k in order]
    return '\n'.join(lines[:40]), ''


IMG_PROMPT = ('این تصویر یک فریم از یک نماهنگ سرود است. برای تصویر شاخص (کاور) چقدر مناسب است؟ '
              'تصویر باید واضح، زیبا، بدون تاری و بدون حرکت ناگهانی باشد و ترجیحاً آدم‌ها یا صحنه‌ی اصلی نماهنگ دیده شود. '
              'تصویری که نوشته‌ی بزرگ (اسم عوامل، عنوان، لوگو) یا صفحه‌ی سیاه/سفید دارد مناسب نیست. '
              'فقط یک JSON بده: {"score": عددی از ۰ تا ۱۰, "text": true یا false (آیا نوشته‌ی بزرگ روی تصویر هست)}')


def image_frames(src, dur):
    """۱۲ فریم از میانه‌ی ویدیو (دور از شروع و پایان که معمولاً اسم عوامل دارند)"""
    lo, hi = max(8.0, dur * 0.10), max(12.0, dur - 35.0)
    if hi <= lo:
        lo, hi = dur * 0.2, dur * 0.8
    files = []
    for i in range(12):
        t = lo + (hi - lo) * i / 11.0
        f = 'img%d.jpg' % i
        r = run(['ffmpeg', '-y', '-v', 'error', '-ss', '%.1f' % t, '-i', src, '-frames:v', '1', '-vf', 'scale=1280:-2', '-q:v', '2', f], timeout=120)
        if r.returncode == 0 and os.path.exists(f):
            files.append(f)
    return files


def score_frame(ai, path):
    import base64
    url = 'data:image/jpeg;base64,' + base64.b64encode(open(path, 'rb').read()).decode()
    payload = {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': IMG_PROMPT}, {'type': 'image_url', 'image_url': {'url': url}}]}], 'max_tokens': 60}
    models = [_model['name']] if _model['name'] else CF_MODELS
    for m in models:
        res, err = cf_call(ai, m, payload)
        if err:
            continue
        _model['name'] = m
        resp = ((res or {}).get('result') or {}).get('response')
        if isinstance(resp, dict):
            resp = json.dumps(resp)
        mm = re.search(r'"?score"?\s*[:=]\s*(\d+(?:\.\d+)?)', str(resp or ''))
        if not mm:
            return None
        sc = float(mm.group(1))
        if re.search(r'"?text"?\s*[:=]\s*"?true', str(resp), re.I):
            sc -= 4
        return sc
    return None


def pick_images(ai, src, dur, job):
    """بهترین فریم را برمی‌گزیند؛ (پوستر افقی ۱۲۸۰×۷۲۰، کاور مربع ۸۰۰×۸۰۰) یا (None, None)"""
    frames = image_frames(src, dur)
    best, best_sc = None, None
    for f in frames:
        sc = score_frame(ai, f)
        if sc is not None and (best_sc is None or sc > best_sc):
            best, best_sc = f, sc
    if not best or best_sc < 4:
        for f in frames:
            os.remove(f)
        return None, None
    poster, cover = 'poster_pick.jpg', 'cover_pick.jpg'
    r1 = run(['ffmpeg', '-y', '-v', 'error', '-i', best, '-vf', 'scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720', '-q:v', '2', poster], timeout=60)
    r2 = run(['ffmpeg', '-y', '-v', 'error', '-i', best, '-vf', "crop='min(iw,ih)':'min(iw,ih)',scale=800:800", '-q:v', '2', cover], timeout=60)
    for f in frames:
        if os.path.exists(f):
            os.remove(f)
    if r1.returncode or r2.returncode:
        return None, None
    prel = 'poster/%s-p.jpg' % job['base']
    crel = 'image/%s.jpg' % job['base']
    if upload(poster, job['ftp'], prel) or upload(cover, job['ftp'], crel):
        return None, None
    return crel, prel


def main_run():
    job = json.load(open('job.json'))
    jid = job['id']
    JID['id'] = jid
    try:
        print('downloading…')
        if job.get('mode') == 'images':
            api('progress', id=jid, msg='در حال گرفتن فایل از سرور دانلود')
        download(job['src'], 'in.bin')
        if job.get('mode') == 'images':
            api('progress', id=jid, msg='در حال خواندن فریم‌ها با هوش مصنوعی')
            # فقط برگزیدن کاور و پوستر از ویدیویی که از قبل روی سرور دانلود است
            dur, h, has_v = probe('in.bin')
            cover_rel = poster_rel = credits = ''
            if has_v and dur > 0 and job.get('ai'):
                try:
                    credits, _note = read_credits(job['ai'], 'in.bin', dur)
                except Exception as e:
                    print('credits failed', type(e).__name__)
                try:
                    c, p_ = pick_images(job['ai'], 'in.bin', dur, job)
                    cover_rel, poster_rel = c or '', p_ or ''
                except Exception as e:
                    print('image pick failed', type(e).__name__)
            res = api('images', id=jid, cover=cover_rel, poster=poster_rel, credits=credits)
            d = res.get('data') or {}
            if not res.get('ok') or not d.get('saved'):
                raise RuntimeError('سایت نتیجه را نپذیرفت')
            print('images done')
            return 0
        size_in = os.path.getsize('in.bin')
        print('input %.1f MB' % (size_in / 1048576))
        api('progress', id=jid, msg='دریافت شد (%d مگابایت)؛ در حال کم‌حجم شدن' % (size_in // 1048576))
        dur, h, has_v = probe('in.bin')
        if dur <= 0:
            raise RuntimeError('فایل دریافت شد ولی صوت یا تصویر نیست')
        credits, ai_note = '', ''
        if has_v and job.get('ai'):
            try:
                credits, ai_note = read_credits(job['ai'], 'in.bin', dur)
            except Exception as e:
                ai_note = 'خواندن عوامل نشد (%s)' % type(e).__name__
        cover_rel = poster_rel = ''
        if has_v and job.get('ai'):
            try:
                c, p_ = pick_images(job['ai'], 'in.bin', dur, job)
                cover_rel, poster_rel = c or '', p_ or ''
            except Exception as e:
                print('image pick failed', type(e).__name__)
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
        code = upload(out, job['ftp'], rel, True)
        if code:
            raise RuntimeError('آپلود روی سرور دانلود نشد (کد %d)' % code)
        res = api('done', id=jid, remote=rel, size=size, duration=int(dur), credits=credits, ai_note=ai_note, cover=cover_rel, poster=poster_rel)
        d = res.get('data') or {}
        if not res.get('ok') or not d.get('saved'):
            raise RuntimeError('سایت نتیجه را نپذیرفت: ' + str(d.get('err') or 'بی‌پاسخ')[:100])
        print('done')
        return 0
    except Exception as e:
        msg = str(e)[:190]
        print('error:', type(e).__name__, msg)
        api('fail', id=jid, msg=msg)
        return 1


if __name__ == '__main__':
    sys.exit(poll() if (len(sys.argv) > 1 and sys.argv[1] == 'poll') else main_run())
