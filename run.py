#!/usr/bin/env python3
"""
فشرده‌ساز ویدیو — هر چند دقیقه یک بار از GitHub Actions اجرا می‌شود.

۱) «کار بعدی» را از سایت می‌گیرد (اگر نبود، تمام).
۲) ویدیو را از هاست دانلود می‌گیرد، با ffmpeg به حجم هدف می‌رساند.
۳) نتیجه را روی همان هاست دانلود می‌گذارد و به سایت خبر می‌دهد.

این مخزن عمومی است: هیچ رمز، آدرس یا نام فایلی نباید در لاگ چاپ شود.
همه‌ی مقدارهای حساس قبل از هر کاری mask می‌شوند و فایل‌ها با نام ثابت (in.bin / out.mp4) کار می‌کنند.
"""
import os, sys, json, subprocess, time, urllib.request, urllib.parse, urllib.error

SITE = os.environ['SITE_URL'].rstrip('/')
TOKEN = os.environ['SITE_TOKEN']
MAX_FFMPEG_SECONDS = int(os.environ.get('MAX_FFMPEG_MIN', '40')) * 60
AUDIO_KBPS = 64


def mask(*vals):
    for v in vals:
        if v: print('::add-mask::' + str(v).replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A'))


def api(action, **data):
    body = urllib.parse.urlencode({'action': action, **data}).encode()
    req = urllib.request.Request(SITE + '/compress_api.php', data=body, headers={'X-Compress-Token': TOKEN})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception:
            time.sleep(5)
    return {'ok': False, 'msg': 'site unreachable'}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def probe(path):
    r = run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=height:format=duration',
             '-of', 'json', path])
    j = json.loads(r.stdout or '{}')
    dur = float(j.get('format', {}).get('duration', 0) or 0)
    h = int((j.get('streams') or [{}])[0].get('height', 0) or 0)
    return dur, h


def pick_height(vkbps):
    for kbps, h in ((1500, 720), (900, 540), (500, 480), (250, 360)):
        if vkbps >= kbps: return h
    return 240


def compress(src, dst, target_mb, max_seconds=MAX_FFMPEG_SECONDS):
    """ویدیو را به حدود target_mb می‌رساند (تا ۳ تلاش). حجم نهایی را برمی‌گرداند."""
    dur, src_h = probe(src)
    if dur <= 0: raise RuntimeError('cannot read duration')
    target = target_mb * 1024 * 1024
    vk = max(60, (target * 0.93 * 8 / dur) / 1000 - AUDIO_KBPS)   # kbps برای تصویر
    start = time.time()
    for attempt in range(3):
        h = min(pick_height(vk), src_h) if src_h else pick_height(vk)
        left = max_seconds - (time.time() - start)
        if left < 60: raise RuntimeError('time budget exhausted')
        cmd = ['ffmpeg', '-y', '-v', 'error', '-i', src, '-map', '0:v:0', '-map', '0:a:0?',
               '-vf', f'scale=-2:{h},format=yuv420p', '-c:v', 'libx264', '-preset', 'veryfast',
               '-b:v', f'{int(vk)}k', '-maxrate', f'{int(vk * 1.2)}k', '-bufsize', f'{int(vk * 2)}k',
               '-c:a', 'aac', '-b:a', f'{AUDIO_KBPS}k', '-ac', '2', '-movflags', '+faststart', dst]
        r = run(cmd, timeout=left)
        if r.returncode != 0: raise RuntimeError('ffmpeg failed')
        size = os.path.getsize(dst)
        if size <= target * 1.05: return size
        vk *= (target * 0.93) / size * 0.97                       # بزرگ‌تر شد: کمی کم‌حجم‌تر دوباره
    return os.path.getsize(dst)                                    # بهترین تلاش


def main():
    resp = api('next')
    if not resp.get('ok'):
        print('site error'); return 1
    job = resp.get('job')
    if not job:
        print('no job'); return 0
    ftp = job['ftp']
    mask(job['src'], ftp['host'], ftp['user'], ftp['pass'], job['remote_path'], os.path.basename(job['remote_path']),
         urllib.parse.quote(job['src'], safe=''), urllib.parse.unquote(job['src']))
    jid = job['id']
    try:
        print('downloading…')
        r = run(['curl', '-sS', '-L', '--fail', '--retry', '5', '--retry-delay', '5', '-o', 'in.bin', job['src']])
        if r.returncode != 0: raise RuntimeError('download failed')
        print('input %.1f MB' % (os.path.getsize('in.bin') / 1048576))
        print('compressing…')
        size = compress('in.bin', 'out.mp4', job['target_mb'])
        print('output %.1f MB' % (size / 1048576))
        os.remove('in.bin')
        rp = job['remote_path']
        url = 'ftp://%s:%d/%s' % (ftp['host'], ftp['port'], urllib.parse.quote(rp.lstrip('/')))
        print('uploading…')
        r = run(['curl', '-sS', '--fail', '--retry', '4', '--retry-delay', '5', '--ftp-create-dirs', '--ftp-pasv',
                 '-u', ftp['user'] + ':' + ftp['pass'], '-T', 'out.mp4', url])
        if r.returncode != 0: raise RuntimeError('upload failed')
        res = api('done', id=jid, size=size, remote_path=rp)
        if not res.get('ok'): raise RuntimeError('site rejected result')
        print('done')
        return 0
    except Exception as e:
        print('error:', type(e).__name__, str(e)[:80])
        api('fail', id=jid, msg=str(e)[:100])
        return 1


if __name__ == '__main__':
    sys.exit(main())
