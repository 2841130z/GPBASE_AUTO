"""GP Base 批量视频生成器 v2
- 片头：PPSE logo 淡入 → 停顿 → 切黑 → 卡片淡入（时长可配）
- 频谱：从 BGM 真实计算
用法: python batch.py [--limit N] [--csv entries.csv]
"""
import argparse
import csv
import json
import os
import shutil
import re
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import paths
import render as R


def find_ffmpeg():
    p = os.environ.get('FFMPEG')
    if p and os.path.exists(p):
        return p
    bundled = paths.res('ffmpeg.exe')
    if os.path.exists(bundled):
        return bundled
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    return 'ffmpeg'


FFMPEG = find_ffmpeg()


def _resolve(p, default_parts):
    """先找程序目录下的相对路径，再退回内置资源。"""
    if p:
        q = p if os.path.isabs(p) else os.path.join(paths.APP_DIR, p)
        if os.path.exists(q):
            return os.path.normpath(q)
    r = paths.res(*default_parts)
    return r if os.path.exists(r) else None


def load_config(path=None):
    path = path or os.path.join(paths.APP_DIR, 'config.json')
    if not os.path.exists(path):
        # 首次运行：从内置模板复制一份到程序目录，方便用户改
        tpl = paths.res('config.json')
        try:
            shutil.copyfile(tpl, path)
        except Exception:
            path = tpl
    cfg = json.load(open(path, encoding='utf-8-sig'))
    cfg['font'] = _resolve(cfg.get('font'), ('font.ttf',))
    cfg['plate'] = _resolve(cfg.get('plate'), ('plate.png',))
    cfg['logo'] = _resolve(cfg.get('logo'), ('ppse.png',))
    if cfg.get('bgm'):
        b = cfg['bgm'] if os.path.isabs(cfg['bgm']) else os.path.join(paths.APP_DIR, cfg['bgm'])
        cfg['bgm'] = os.path.normpath(b)
    od = cfg.get('out_dir') or 'out'
    cfg['out_dir'] = od if os.path.isabs(od) else os.path.join(paths.APP_DIR, od)
    if cfg.get('font') and os.path.exists(cfg['font']):
        R.FONT_MAIN = cfg['font']
    if cfg.get('plate') and os.path.exists(cfg['plate']):
        R.PLATE = cfg['plate']
    return cfg


def resolve_bgm(cfg, name=None):
    """返回 BGM 绝对路径：优先 bgm/ 目录，其次 config.bgm。"""
    if name:
        cand = os.path.join(paths.ext('bgm'), name)
        if os.path.exists(cand):
            return cand
    b = cfg.get('bgm')
    if b and os.path.exists(b):
        return b
    return None


def extract_audio(src, out_wav, start, dur):
    subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y',
                    '-ss', str(start), '-t', str(dur + 0.35), '-i', src,
                    '-vn', '-ac', '1', '-ar', '22050', out_wav], check=True)
    return out_wav


def spectrum_from_audio(a, sr, fps, bands=128):
    """从整段单声道音频算频谱包络，返回 (n_frames, bands) 的 0..1 数组。

    向量化实现：先算每帧的幅度谱，再用累计和按频段取均值。
    """
    win = 2048
    hop = max(1, int(sr / fps))
    if len(a) < win:
        a = np.pad(a, (0, win - len(a)))
    n_frames = max(1, (len(a) - win) // hop + 1)
    freqs = np.fft.rfftfreq(win, 1.0 / sr)
    edges = np.geomspace(45, min(16000, sr / 2 * 0.95), bands + 1)
    window = np.hanning(win).astype(np.float32)

    idx = np.searchsorted(freqs, edges)
    idx[0] = 0
    idx[-1] = len(freqs)

    mag = np.empty((n_frames, len(freqs)), dtype=np.float32)
    for i in range(n_frames):
        seg = a[i*hop:i*hop + win]
        mag[i] = np.abs(np.fft.rfft(seg * window))

    cum = np.cumsum(mag, axis=1)
    db = np.empty((n_frames, bands), dtype=np.float32)
    for b in range(bands):
        i0, i1 = idx[b], max(idx[b], idx[b + 1])
        if i1 <= i0:
            db[:, b] = -180.0
            continue
        total = cum[:, i1 - 1] - (cum[:, i0 - 1] if i0 > 0 else 0.0)
        db[:, b] = 20 * np.log10(total / (i1 - i0) + 1e-9)

    lo, hi = np.percentile(db, 12, axis=0), np.percentile(db, 99, axis=0)
    span = np.maximum(hi - lo, 3.0)
    norm = np.clip((db - lo) / span, 0, 1) ** 1.25

    res = np.zeros_like(norm)
    prev = np.zeros(bands, dtype=np.float32)
    for i in range(n_frames):
        v = norm[i]
        prev = np.where(v > prev, prev * 0.25 + v * 0.75, prev * 0.82 + v * 0.18)
        res[i] = prev
    k = np.array([0.22, 0.56, 0.22], dtype=np.float32)
    res = np.apply_along_axis(lambda r: np.convolve(r, k, mode='same'), 1, res)
    return np.clip(res, 0, 1)


def decode_mono(path, sr):
    raw = subprocess.run([FFMPEG, '-v', 'error', '-i', path, '-vn', '-ac', '1',
                          '-ar', str(sr), '-f', 's16le', '-'],
                         capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def spectrum(wav_path, n_frames, fps, bands=128):
    """兼容旧接口：按文件算，返回长度 n_frames 的数组。"""
    a = decode_mono(wav_path, 22050)
    sp = spectrum_from_audio(a, 22050, fps, bands)
    if len(sp) >= n_frames:
        return sp[:n_frames]
    pad = np.repeat(sp[-1:], n_frames - len(sp), axis=0) if len(sp) else \
        np.zeros((n_frames, bands), dtype=np.float32)
    return np.vstack([sp, pad])


def intro_alpha(t, intro):
    """返回 (模式, alpha)。模式: 'card' | 'logo' | 'black'"""
    d = intro['delay']
    if t < d:
        return 'black', 0.0
    t -= d
    if t < intro['logo_in']:
        return 'logo', t / max(1e-6, intro['logo_in'])
    t -= intro['logo_in']
    if t < intro['logo_hold']:
        return 'logo', 1.0
    t -= intro['logo_hold']
    if t < intro['gap']:
        return 'black', 0.0
    t -= intro['gap']
    a = min(1.0, t / max(1e-6, intro['card_in']))
    return 'card', a ** 0.85


def _silence(sec, sr=44100):
    return ['-f', 'lavfi', '-t', f'{max(0.001, sec):.4f}', '-i',
            f'anullsrc=r={sr}:cl=stereo']


def build_audio(logo_path, logo_dur, bgm_path, start, card_dur, delay, gap, t_card,
                logo_sound, bgm_from, out_wav):
    """拼最终音轨。

    模式 A（片头原声 + 底图时进 BGM）：
        静音(delay) + 片头原声 + 静音(gap) + BGM(card_dur)
    模式 B（BGM 从头铺）：
        BGM(t_card + card_dur)，片头原声按 delay 偏移叠在上面
    模式 C（只要 BGM）：
        静音(t_card) + BGM(card_dur)
    总时长两种模式都等于 t_card + card_dur。
    """
    sr = 44100
    total = float(t_card) + float(card_dur)
    use_logo = bool(logo_sound and logo_path and logo_dur > 0)

    if not bgm_path:
        bgm_path = None

    if bgm_from == 'card':
        inputs, labels = [], []
        if delay > 0.001:
            inputs += _silence(delay, sr)
            labels.append(f'[{len(labels)}:a]')
        if use_logo:
            inputs += ['-t', f'{logo_dur:.4f}', '-i', logo_path]
            labels.append(f'[{len(labels)}:a]')
        elif logo_dur > 0.001:
            inputs += _silence(logo_dur, sr)
            labels.append(f'[{len(labels)}:a]')
        if gap > 0.001:
            inputs += _silence(gap, sr)
            labels.append(f'[{len(labels)}:a]')
        if bgm_path:
            inputs += ['-ss', f'{float(start):.3f}', '-t', f'{float(card_dur):.4f}',
                       '-i', bgm_path]
        else:
            inputs += _silence(card_dur, sr)
        labels.append(f'[{len(labels)}:a]')
        fc = (f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1,"
              f"aformat=sample_rates={sr}:channel_layouts=stereo[a]")
        cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y'] + inputs + \
              ['-filter_complex', fc, '-map', '[a]', '-ac', '2', '-ar', str(sr), out_wav]
    else:
        if bgm_path:
            inputs = ['-ss', f'{float(start):.3f}', '-t', f'{total:.4f}', '-i', bgm_path]
        else:
            inputs = _silence(total, sr)
        if use_logo:
            inputs += ['-t', f'{logo_dur:.4f}', '-i', logo_path]
            ms = int(round(float(delay) * 1000))
            fc = (f"[1:a]adelay={ms}|{ms},aformat=sample_rates={sr}:channel_layouts=stereo[lg];"
                  f"[0:a][lg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                  f"aformat=sample_rates={sr}:channel_layouts=stereo[a]")
            cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y'] + inputs + \
                  ['-filter_complex', fc, '-map', '[a]', '-ac', '2', '-ar', str(sr), out_wav]
        else:
            cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y'] + inputs + \
                  ['-ac', '2', '-ar', str(sr), out_wav]

    subprocess.run(cmd, check=True)
    return out_wav


def has_audio(path):
    try:
        r = subprocess.run([FFMPEG, '-hide_banner', '-i', path],
                           capture_output=True, text=True, errors='ignore')
        return 'Audio:' in (r.stderr or '')
    except Exception:
        return False


VIDEO_EXT = ('.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v')


def probe_duration(path):
    """用 ffmpeg -i 的输出拿时长（不依赖 ffprobe）。"""
    try:
        r = subprocess.run([FFMPEG, '-hide_banner', '-i', path],
                           capture_output=True, text=True, errors='ignore')
        m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', r.stderr or '')
        if m:
            h, mi, sec = m.groups()
            return int(h) * 3600 + int(mi) * 60 + float(sec)
    except Exception:
        pass
    return 0.0


class FrameReader:
    """把片头视频按输出尺寸/帧率解成 rgb24 流，逐帧读。"""

    def __init__(self, path, w, h, fps):
        self.w, self.h = w, h
        self.sz = w * h * 3
        self.p = subprocess.Popen(
            [FFMPEG, '-v', 'error', '-i', path,
             '-vf', f'scale={w}:{h}:flags=lanczos,fps={fps}',
             '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=self.sz * 2)

    def next(self):
        buf = self.p.stdout.read(self.sz)
        if not buf or len(buf) < self.sz:
            return None
        return Image.frombytes('RGB', (self.w, self.h), buf)

    def close(self):
        try:
            self.p.kill()
        except Exception:
            pass


def default_logo():
    """默认片头：logo/ 里的 PPSE.avi，其次任意素材，最后内置图片。"""
    d = paths.ext('logo')
    p = os.path.join(d, 'PPSE.avi')
    if os.path.exists(p):
        return p
    try:
        for f in sorted(os.listdir(d)):
            if f.lower().endswith(VIDEO_EXT + ('.png', '.webp', '.jpg', '.jpeg')):
                return os.path.join(d, f)
    except OSError:
        pass
    return R.LOGO if os.path.exists(R.LOGO) else None


def output_ext(cfg):
    o = cfg.get('output') or {}
    c = (o.get('container') or 'avi').lower().lstrip('.')
    return '.' + c


def encode_args(cfg, out_path):
    """按 config.output 生成 ffmpeg 编码参数。

    vcodec 支持三种：
        mjpeg      帧内 JPEG，体积中等，兼容性好（默认）
        rawvideo   完全不压缩 bgr24，最接近 GPbase带音频.avi，体积巨大
        libx264    H.264，体积最小（配 mp4 容器）
    """
    o = dict(cfg.get('output') or {})
    container = (o.get('container') or
                 os.path.splitext(out_path)[1].lstrip('.') or 'avi').lower()
    vcodec = o.get('vcodec') or ('mjpeg' if container == 'avi' else 'libx264')
    acodec = o.get('acodec') or ('pcm_s16le' if container == 'avi' else 'aac')

    args = ['-c:v', vcodec]
    if o.get('vtag'):
        args += ['-vtag', str(o['vtag'])]
    if vcodec == 'msvideo1':
        # ffmpeg 的 msvideo1 只支持 rgb555le（pal8 会被忽略）
        args += ['-pix_fmt', o.get('pix_fmt', 'rgb555le')]
    elif vcodec == 'rawvideo':
        args += ['-pix_fmt', o.get('pix_fmt', 'bgr24')]
    elif vcodec == 'mjpeg':
        args += ['-q:v', str(o.get('qscale', 3)),
                 '-pix_fmt', o.get('pix_fmt', 'yuvj420p')]
    elif vcodec.startswith('libx'):
        args += ['-preset', str(o.get('preset', 'medium'))]
        if o.get('profile'):
            args += ['-profile:v', str(o['profile'])]
        if o.get('level'):
            args += ['-level', str(o['level'])]
        if o.get('bf') is not None:
            args += ['-bf', str(o['bf'])]
        if o.get('vbitrate'):
            br = str(o['vbitrate'])
            args += ['-b:v', br, '-maxrate', br,
                     '-bufsize', str(_double_rate(br))]
        else:
            args += ['-crf', str(o.get('crf', cfg.get('crf', 19)))]
        args += ['-pix_fmt', o.get('pix_fmt', 'yuv420p')]
    else:
        args += ['-pix_fmt', o.get('pix_fmt', 'yuv420p')]

    args += ['-c:a', acodec]
    if acodec.startswith('pcm') or 'mp3' in acodec:
        if 'audio_rate' in o or acodec.startswith('pcm') or 'mp3' in acodec:
            args += ['-ar', str(o.get('audio_rate', 48000))]
        args += ['-ac', str(o.get('audio_channels', 2)),
                 '-b:a', str(o.get('audio_bitrate', '128k'))]
    else:
        args += ['-b:a', str(o.get('audio_bitrate', '192k'))]

    if container == 'mp4':
        args += ['-movflags', '+faststart']
    return args


def _double_rate(br):
    """'1600k' -> '3200k'，用于 maxrate/bufsize。"""
    try:
        v = float(str(br).rstrip('kK'))
        return f'{int(v * 2)}k'
    except Exception:
        return '3200k'


PRESETS = {
    # 名称: (容器, 视频编码, 音频编码)
    'device': ('mp4', 'libx264', 'libmp3lame'),   # 对齐设备自带片：Baseline + MP3
    'mv1':    ('avi', 'msvideo1', 'pcm_s16le'),   # MS Video 1 / CRAM，对齐参考片
    'mjpeg':  ('avi', 'mjpeg', 'pcm_s16le'),
    'raw':    ('avi', 'rawvideo', 'pcm_s16le'),
    'mp4':    ('mp4', 'libx264', 'aac'),
}

# 每个预设的额外参数
PRESET_EXTRA = {
    'device': {'profile': 'baseline', 'level': '3.0', 'bf': 0, 'pix_fmt': 'yuv420p',
               'preset': 'fast', 'vbitrate': '1800k',
               'audio_bitrate': '128k', 'audio_rate': 44100, 'audio_channels': 2},
    'mv1': {'vtag': 'CRAM', 'pix_fmt': 'rgb555le'},
    'raw': {'vtag': None, 'pix_fmt': 'bgr24'},
}

# 换预设时必须清掉的键（避免上一个预设的参数串味）
_FORMAT_KEYS = ('vtag', 'pix_fmt', 'qscale', 'profile', 'level', 'bf',
                'vbitrate', 'crf', 'preset', 'audio_bitrate')


def apply_format(cfg, preset):
    """把前端选择的格式写进 cfg['output']。"""
    name = (preset or '').lower()
    p = PRESETS.get(name)
    if not p:
        return cfg
    out = dict(cfg.get('output') or {})
    for k in _FORMAT_KEYS:
        out.pop(k, None)
    out['container'], out['vcodec'], out['acodec'] = p
    for k, v in PRESET_EXTRA.get(name, {}).items():
        if v is not None:
            out[k] = v
    out.setdefault('audio_rate', 48000)
    out.setdefault('audio_channels', 2)
    cfg['output'] = out
    return cfg


def render_video(spec, sp, wav, out_mp4, cfg, progress=None, logo_name=None,
                 plate=None):
    w, h = int(cfg['width']), int(cfg['height'])
    fps = int(cfg['fps'])
    q = w / R.DW

    intro = cfg.get('intro') or {'enabled': False}
    logo_path = None
    if logo_name:
        cand = os.path.join(paths.ext('logo'), os.path.basename(logo_name))
        if os.path.exists(cand):
            logo_path = cand
    if not logo_path:
        logo_path = default_logo()

    is_video = bool(logo_path) and logo_path.lower().endswith(VIDEO_EXT)
    delay = float(intro.get('delay', 0.0))
    gap = float(intro.get('gap', 0.0))
    if is_video:
        logo_dur = probe_duration(logo_path)
        fade_out = float(intro.get('logo_fade_out', 0.2))
    else:
        logo_dur = float(intro.get('logo_in', 0.0)) + float(intro.get('logo_hold', 0.0))
        fade_out = 0.0

    t_card = delay + logo_dur + gap
    cfg2 = dict(cfg)
    cfg2['_timeline'] = {'delay': delay, 'logo_dur': logo_dur, 'gap': gap,
                         't_card': t_card,
                         'wipe': float(intro.get('card_in', 0.45)),
                         'fade_out': fade_out}

    if not plate:
        plate = cfg.get('plate')
    els = R.build_elements(spec, q=q)
    n = len(sp)
    spec_on = bool(cfg.get('spectrum', True))
    reader = FrameReader(logo_path, w, h, fps) if is_video else None

    err_path = out_mp4 + '.ffmpeg.log'
    errf = open(err_path, 'wb')
    p = subprocess.Popen(
        [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y',
         '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-r', str(fps), '-i', '-',
         '-i', wav] + encode_args(cfg, out_mp4) + ['-shortest', out_mp4],
        stdin=subprocess.PIPE, stderr=errf)

    try:
        for i in range(n):
            t = i / fps
            blk = R.render_blocks_only(q, sp[i]) if spec_on else None
            logo_img = None
            if reader is not None and delay <= t < delay + logo_dur:
                logo_img = reader.next()
            fr = R.frame(els, q, t, cfg2, blk, logo_path, logo_img, plate=plate)
            try:
                p.stdin.write(fr.tobytes())
            except (BrokenPipeError, OSError):
                break
            if progress and i % 10 == 0:
                progress(i / max(1, n))
    finally:
        if reader is not None:
            reader.close()
        try:
            p.stdin.close()
        except Exception:
            pass
        p.wait()
        errf.close()

    if p.returncode != 0:
        try:
            with open(err_path, 'r', encoding='utf-8', errors='replace') as f:
                detail = f.read().strip()
        except Exception:
            detail = ''
        raise RuntimeError(f'ffmpeg 编码失败 (code {p.returncode})：{detail[-600:] or "无输出"}')

    try:
        os.remove(err_path)
    except OSError:
        pass
    return p.returncode


def slug(s, i):
    keep = ''.join(c if (c.isalnum() or c in '-_') else '_' for c in s)
    keep = '_'.join(x for x in keep.split('_') if x)[:40]
    return f'{i:03d}_{keep or "item"}'


def make_wav(cfg, bgm_name, duration, tag='tmp', start=None):
    bgm = resolve_bgm(cfg, bgm_name)
    if not bgm:
        raise SystemExit('找不到 BGM，请把文件放进 bgm/ 目录')
    out = os.path.join(cfg['out_dir'], f'_bgm_{tag}.wav')
    os.makedirs(cfg['out_dir'], exist_ok=True)
    extract_audio(bgm, out, float(cfg.get('bgm_start_sec', 0) if start is None else start), duration)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=os.path.join(HERE, 'config.json'))
    ap.add_argument('--csv', default=os.path.join(HERE, 'entries.csv'))
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--bgm', default=None, help='bgm/ 下的文件名')
    args = ap.parse_args()

    cfg = load_config(args.config)
    os.makedirs(cfg['out_dir'], exist_ok=True)
    rows = list(csv.DictReader(open(args.csv, encoding='utf-8-sig')))
    if args.limit:
        rows = rows[:args.limit]
    print(f'共 {len(rows)} 条')

    fps = int(cfg['fps'])
    n = int(round(float(cfg['duration_sec']) * fps))
    wav = make_wav(cfg, args.bgm or cfg.get('bgm_name'), float(cfg['duration_sec']))
    sp = spectrum(wav, n, fps)
    print(f'频谱 {sp.shape}')

    for i, row in enumerate(rows, 1):
        spec = {k: (row.get(k) or '').strip() for k in
                ('builder', 'fighter', 'scale', 'cls', 'model', 'name')}
        out = os.path.join(cfg['out_dir'],
                           slug(spec['name'] or spec['model'], i) + output_ext(cfg))
        print(f'[{i}/{len(rows)}] {spec["name"]}', flush=True)
        render_video(spec, sp, wav, out, cfg,
                     progress=lambda f, k=i: print(f'   {k} {f*100:5.1f}%', flush=True)
                     if int(f * 100) % 25 == 0 else None)
    try:
        os.remove(wav)
    except OSError:
        pass
    print('完成:', cfg['out_dir'])


if __name__ == '__main__':
    main()


# ---------------- 主题（底图 + 片头） ----------------
PLATE_EXT = ('.png', '.jpg', '.jpeg', '.webp')
IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp')


def list_plates():
    """[(主题名, 底图路径)]；先看 exe 旁边的 plates/，再退回内置。"""
    found = {}
    for d in (paths.ext('plates'), paths.res('plates')):
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.lower().endswith(PLATE_EXT):
                continue
            name = os.path.splitext(f)[0]
            if name.lower() in ('plate',):
                name = 'PPSE'
            found.setdefault(name, os.path.join(d, f))
    return sorted(found.items(), key=lambda kv: kv[0].lower())


def list_intro_files():
    d = paths.ext('logo')
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d)
                  if f.lower().endswith(VIDEO_EXT + IMG_EXT))


def match_intro(name, files):
    """给主题名配片头：name_latest > name > 名字里含 name。"""
    low = name.lower()
    for want in (low + '_latest', low):
        for f in files:
            if os.path.splitext(f)[0].lower() == want:
                return f
    for f in files:
        if low in f.lower():
            return f
    return None


def list_themes():
    files = list_intro_files()
    out = []
    for name, plate in list_plates():
        out.append({'name': name, 'plate': plate,
                    'intro': match_intro(name, files)})
    return out


def resolve_theme(name=None):
    """返回 (plate_path, intro_filename, 主题名)。"""
    themes = list_themes()
    if not themes:
        return None, None, None
    pick = None
    if name:
        for t in themes:
            if t['name'].lower() == str(name).lower():
                pick = t
                break
    if pick is None:
        pick = themes[0]
    return pick['plate'], pick['intro'], pick['name']
