"""GP Base 生成器 —— 本地网页前端
双击 GPBase启动器.exe，或 python app.py
日志：logs/app.log
"""
import glob
import io
import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote, parse_qs

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths
import render as R
import batch as B

APP_VERSION = '1.8'
PORT = 8777
HTTPD = None
CFG = None
JOBS = {}
LOCK = threading.Lock()
SPECTRUM_CACHE = {}
COMPUTE_LOCK = threading.Lock()
INFO_CACHE = {}
LOG_PATH = None

log = logging.getLogger('gpbase')


def setup_logging():
    global LOG_PATH
    d = paths.ext('logs')
    os.makedirs(d, exist_ok=True)
    LOG_PATH = os.path.join(d, 'app.log')
    fmt = logging.Formatter('%(asctime)s [%(levelname)-7s] %(threadName)-12s %(message)s',
                            '%Y-%m-%d %H:%M:%S')
    log.setLevel(logging.DEBUG)
    fh = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=5 * 1024 * 1024,
                                              backupCount=3, encoding='utf-8')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if sys.stdout is not None:
        try:
            ch = logging.StreamHandler(sys.stdout)
            ch.setLevel(logging.INFO)
            ch.setFormatter(fmt)
            log.addHandler(ch)
        except Exception:
            pass

    def hook(etype, value, tb):
        log.error('未捕获异常:\n' + ''.join(traceback.format_exception(etype, value, tb)))
        try:
            sys.__excepthook__(etype, value, tb)
        except Exception:
            pass
    sys.excepthook = hook


def say(msg):
    """无控制台（打包成 exe）时也能安全输出。"""
    try:
        if sys.stdout is not None:
            print(msg)
    except Exception:
        pass


def tail_log(n=300):
    if not LOG_PATH or not os.path.exists(LOG_PATH):
        return '（还没有日志）'
    with open(LOG_PATH, 'r', encoding='utf-8', errors='replace') as f:
        return ''.join(f.readlines()[-n:])


# ---------------- 资源 ----------------
BGM_EXT = ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.mp4')


def list_bgm():
    d = paths.ext('bgm')
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.lower().endswith(BGM_EXT))


LOGO_EXT = ('.png', '.webp', '.jpg', '.jpeg') + B.VIDEO_EXT


def list_logo():
    d = paths.ext('logo')
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.lower().endswith(LOGO_EXT))


def is_video(p):
    return bool(p) and p.lower().endswith(B.VIDEO_EXT)


def _grab(path, w, h, at):
    r = B.subprocess.run(
        [B.FFMPEG, '-v', 'error', '-ss', str(at), '-i', path, '-frames:v', '1',
         '-vf', f'scale={w}:{h}:flags=lanczos', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        capture_output=True)
    data = r.stdout or b''
    if len(data) < w * h * 3:
        return None
    return Image.frombytes('RGB', (w, h), data[:w*h*3])


def video_frame(path, w, h):
    """取片头视频里最有代表性的一帧（自动避开开头的黑场），带缓存。"""
    key = ('vf', path, os.path.getmtime(path), w, h)
    with LOCK:
        if key in INFO_CACHE:
            return INFO_CACHE[key]
    dur = B.probe_duration(path) or 1.0
    best, best_score = None, -1.0
    for frac in (0.45, 0.6, 0.75, 0.3, 0.9):
        im = _grab(path, w, h, max(0.05, dur * frac))
        if im is None:
            continue
        g = im.convert('L').resize((60, 100))
        score = sum(g.getdata()) / (60 * 100)
        if score > best_score:
            best, best_score = im, score
        if best_score > 6:      # 够亮就不再看后面几个
            break
    with LOCK:
        INFO_CACHE[key] = best
    log.info('片头视频取帧 %s dur=%.2fs 亮度=%.1f', os.path.basename(path), dur, best_score)
    return best


def bgm_abspath(name):
    if not name:
        return None
    p = os.path.join(paths.ext('bgm'), os.path.basename(name))
    if os.path.exists(p):
        return p
    return None


def audio_info(path, buckets=720):
    """返回 {duration, peaks}，缓存。"""
    key = (path, os.path.getmtime(path), buckets)
    with LOCK:
        if key in INFO_CACHE:
            return INFO_CACHE[key]
    sr = 4000
    cmd = [B.FFMPEG, '-v', 'error', '-i', path, '-vn', '-ac', '1', '-ar', str(sr),
           '-f', 's16le', '-']
    t0 = time.time()
    raw = B.subprocess.run(cmd, capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    dur = len(a) / float(sr)
    idx = np.linspace(0, len(a), buckets + 1).astype(int)
    peaks = np.array([float(np.abs(a[idx[i]:max(idx[i] + 1, idx[i + 1])]).max())
                      for i in range(buckets)], dtype=np.float32)
    mx = float(peaks.max()) or 1.0
    info = {'duration': round(dur, 3),
            'peaks': [round(float(p / mx), 4) for p in peaks]}
    log.info('音频分析 %s 时长 %.1fs 用时 %.2fs', os.path.basename(path), dur,
             time.time() - t0)
    with LOCK:
        INFO_CACHE[key] = info
    return info


SETTINGS = os.path.join(paths.APP_DIR, 'settings.json')


def load_settings():
    try:
        return json.load(open(SETTINGS, encoding='utf-8-sig'))
    except Exception:
        return {}


def save_settings(d):
    try:
        with io.open(SETTINGS, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:
        log.warning('保存设置失败\n%s', traceback.format_exc())


FIELDS = ('builder', 'fighter', 'scale', 'cls', 'model', 'name')
DEFAULTS = {
    'builder': 'SEI IORI', 'fighter': 'SEI IORI', 'scale': '1/144',
    'cls': 'EG (+scraccn)', 'model': 'GAT-X105B/EG',
    'name': 'BUILD STRIKE EXCEED GALAXY',
}


def norm_spec(payload):
    return {k: (payload.get(k) or '').strip() or DEFAULTS[k] for k in FIELDS}


def resolve_assets(payload):
    """按 theme 决定用哪张底图、哪个片头。

    theme = 主题名  -> 底图和片头成套切换
    theme = custom  -> 底图沿用默认主题，片头用 payload['logo']
    """
    theme = (payload.get('theme') or '').strip()
    if theme and theme.lower() != 'custom':
        plate, intro, name = B.resolve_theme(theme)
        if plate:
            return plate, intro, name
    plate, _, _ = B.resolve_theme(CFG.get('default_theme'))
    logo = (payload.get('logo') or '').strip()
    return plate, (logo or None), 'custom'


def logo_path_for(name):
    if name:
        cand = os.path.join(paths.ext('logo'), os.path.basename(name))
        if os.path.exists(cand):
            return cand
    return B.default_logo() or R.LOGO


def clip_range(payload):
    """从 payload 解析 BGM 起止；返回 (start, duration)。"""
    bgm = payload.get('bgm')
    p = bgm_abspath(bgm)
    total = audio_info(p)['duration'] if p else float(CFG.get('duration_sec', 12))
    start = float(payload.get('start') or 0)
    end = payload.get('end')
    end = float(end) if end not in (None, '') else min(total, start + float(CFG['duration_sec']))
    start = max(0.0, min(start, total - 0.5))
    end = max(start + 0.5, min(end, total))
    return start, round(end - start, 3)


def full_spectrum(path):
    """整首 BGM 的频谱，算一次缓存住；任意选区直接切片。"""
    key = ('full', path, os.path.getmtime(path))
    with LOCK:
        if key in SPECTRUM_CACHE:
            return SPECTRUM_CACHE[key]
    with COMPUTE_LOCK:
        with LOCK:
            if key in SPECTRUM_CACHE:
                return SPECTRUM_CACHE[key]
        t0 = time.time()
        a = B.decode_mono(path, 22050)
        sp = B.spectrum_from_audio(a, 22050, int(CFG['fps']))
    log.info('整曲频谱 %s 时长 %.1fs 帧数 %d 用时 %.2fs', os.path.basename(path),
             len(a) / 22050.0, len(sp), time.time() - t0)
    with LOCK:
        SPECTRUM_CACHE[key] = sp
    return sp


def get_spectrum(bgm_name, start, duration, spectrum_on=True):
    if not spectrum_on:
        return None
    path = bgm_abspath(bgm_name)
    if not path:
        return None
    fps = int(CFG['fps'])
    sp = full_spectrum(path)
    i0 = max(0, int(round(start * fps)))
    n = int(round(duration * fps))
    seg = sp[i0:i0 + n]
    if len(seg) < n:
        pad = np.repeat(seg[-1:], n - len(seg), axis=0) if len(seg) else \
            np.zeros((n, sp.shape[1]), dtype=np.float32)
        seg = np.vstack([seg, pad])
    return seg


def render_preview(payload, w=760):
    spec = norm_spec(payload)
    q = w / R.DW
    mode = payload.get('mode') or 'card'
    plate, intro_name, _theme = resolve_assets(payload)
    lp = logo_path_for(intro_name)
    if mode == 'intro':
        w0, h0 = int(CFG['width']), int(CFG['height'])
        if is_video(lp):
            im = video_frame(lp, w0, h0)
            if im is not None:
                return im
        return R.render_intro_logo(q, 1.0, lp, CFG.get('intro', {}).get('logo_w', 340))
    im = R.render_card(spec, q=q, plate=plate)
    if (payload.get('spectrum') is False) or str(payload.get('spectrum')) == '0':
        return im.convert('RGB')
    start, dur = clip_range(payload)
    sp = None
    try:
        sp = get_spectrum(payload.get('bgm'), start, dur, True)
    except Exception:
        log.warning('预览频谱失败\n%s', traceback.format_exc())
    if sp is None:
        sp = np.full((1, 128), 0.45, dtype=np.float32)
    row = sp[0] if getattr(sp, 'ndim', 2) == 1 else sp[len(sp) // 3]
    blk = R.render_blocks_only(q, row)
    return Image.alpha_composite(im.convert('RGBA'), blk).convert('RGB')


def worker(job_id, payload):
    job = JOBS[job_id]
    t0 = time.time()
    try:
        spec = norm_spec(payload)
        start, dur = clip_range(payload)
        spectrum_on = not (payload.get('spectrum') is False or str(payload.get('spectrum')) == '0')
        fps = int(CFG['fps'])
        n = int(round(dur * fps))
        log.info('[%s] 生成 %r %.1fs→%.1fs (%s) spectrum=%s',
                 job_id, spec['name'], start, start + dur, payload.get('bgm'), spectrum_on)

        # --- 片头时长（视频取实际长度） ---
        intro = CFG.get('intro') or {}
        delay = float(intro.get('delay', 0.0))
        gap = float(intro.get('gap', 0.0))
        plate, intro_name, theme_name = resolve_assets(payload)
        lp = logo_path_for(intro_name)
        is_vid = is_video(lp)
        logo_dur = (B.probe_duration(lp) if is_vid else
                    float(intro.get('logo_in', 0.0)) + float(intro.get('logo_hold', 0.0)))
        logo_sound = str(payload.get('logo_sound', '1')) not in ('0', 'false', 'False', '')
        bgm_from = 'start' if str(payload.get('bgm_from')) == 'start' else 'card'
        if is_vid and not B.has_audio(lp):
            logo_sound = False
            log.info('[%s] 片头视频没有音轨，忽略原声', job_id)
        t_card = delay + logo_dur + gap
        total = t_card + dur
        log.info('[%s] 主题=%s 底图=%s 片头=%s', job_id, theme_name,
                 os.path.basename(plate or ''), intro_name or '（无）')

        job['stage'] = '计算频谱'
        if spectrum_on:
            if bgm_from == 'start':
                sp = get_spectrum(payload.get('bgm'), start, total, True)
                if sp is None:
                    sp = np.zeros((int(round(total * fps)), 128), np.float32)
            else:
                s2 = get_spectrum(payload.get('bgm'), start, dur, True)
                pad = np.zeros((int(round(t_card * fps)), 128), np.float32)
                if s2 is None:
                    s2 = np.zeros((int(round(dur * fps)), 128), np.float32)
                sp = np.vstack([pad, s2])
        else:
            sp = np.zeros((int(round(total * fps)), 128), np.float32)
        n = len(sp)

        job['stage'] = '合成音轨'
        wav = os.path.join(CFG['out_dir'], f'_aud_{job_id[:6]}.wav')
        B.build_audio(lp if is_vid else None, logo_dur, bgm_abspath(payload.get('bgm')),
                      start, dur, delay, gap, t_card, logo_sound, bgm_from, wav)
        log.info('[%s] 音轨 片头原声=%s BGM进场=%s t_card=%.2fs 总长=%.1fs',
                 job_id, logo_sound, bgm_from, t_card, total)

        cfg = dict(CFG)
        cfg['duration_sec'] = total
        cfg['spectrum'] = spectrum_on
        cfg['output'] = dict(CFG.get('output') or {})
        fmt = (payload.get('format') or '').lower()
        if fmt:
            B.apply_format(cfg, fmt)
            log.info('[%s] 输出格式 %s / %s / %s', job_id,
                     cfg['output'].get('container'), cfg['output'].get('vcodec'),
                     cfg['output'].get('acodec'))

        name = B.slug(spec['name'] or spec['model'], 1) + '_' + job_id[:4] + B.output_ext(cfg)
        out = os.path.join(CFG['out_dir'], name)
        job['stage'] = '渲染'

        B.render_video(spec, sp, wav, out, cfg,
                       progress=lambda f: job.update(progress=f),
                       logo_name=intro_name, plate=plate)
        try:
            os.remove(wav)
        except OSError:
            pass
        size = os.path.getsize(out) / 1048576 if os.path.exists(out) else 0
        job.update(file=name, state='done', progress=1.0)
        log.info('[%s] 完成 %s (%.2f MB, %.1fs)', job_id, name, size, time.time() - t0)
    except Exception as e:
        job['state'] = 'error'
        job['error'] = f'{e}'
        log.error('[%s] 失败: %s\n%s', job_id, e, traceback.format_exc())


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>GP Base 生成器</title>
<link rel="icon" href="data:,">
<style>
:root{--bg:#0b0d10;--panel:#14181d;--line:#232a33;--cyan:#7bf7ff;--blue:#4ac4ff;
      --dim:#8b98a6;--ok:#3ddc97}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:#dfe7ee;font:14px/1.6 "Microsoft YaHei",system-ui,sans-serif}
header{padding:14px 22px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:14px}
header h1{font-size:16px;margin:0;font-weight:600;letter-spacing:.5px}
header span{color:var(--dim);font-size:12px}
header .sp{flex:1}
.wrap{display:grid;grid-template-columns:430px 1fr;gap:20px;padding:20px;align-items:start}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px}
label{display:block;font-size:12px;color:var(--dim);margin:10px 0 4px}
input,select{width:100%;padding:8px 10px;background:#0e1216;border:1px solid var(--line);
  border-radius:7px;color:#e8f2f8;font:13px inherit}
input:focus,select:focus{outline:none;border-color:var(--blue)}
.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
button{padding:10px 14px;border-radius:8px;border:1px solid var(--line);background:#1b232c;
  color:#dfe7ee;font:13px inherit;cursor:pointer}
button:hover{border-color:var(--blue)}
button.primary{background:linear-gradient(180deg,#1f6f8b,#155a72);border-color:#2b8fb3;color:#eafcff}
button:disabled{opacity:.45;cursor:not-allowed}
button.small{padding:6px 10px;font-size:12px}
.btns{display:flex;gap:10px;margin-top:16px}
.preview{display:flex;justify-content:center;align-items:flex-start;min-height:520px;
  background:#05070a;border:1px solid var(--line);border-radius:10px;padding:14px}
.preview img{max-height:72vh;border-radius:4px;box-shadow:0 0 40px rgba(74,196,255,.12)}
.bar{height:6px;background:#0e1216;border-radius:3px;overflow:hidden;margin-top:10px}
.bar>i{display:block;height:100%;width:0;background:linear-gradient(90deg,#3ddc97,#7bf7ff);transition:width .2s}
.status{font-size:12px;color:var(--dim);margin-top:8px;min-height:18px}
.ok{color:var(--ok)} .err{color:#ff6b6b}
a{color:var(--cyan)}
.tabs{display:flex;gap:8px;margin-bottom:12px}
.tabs button.on{background:#12333f;border-color:var(--blue);color:#cdf5ff}
#logbox{display:none;margin:0 20px 20px;background:#07090c;border:1px solid var(--line);
  border-radius:10px;overflow:hidden}
#logbox.on{display:block}
#log{max-height:300px;overflow:auto;margin:0;padding:12px;font:12px/1.55 Consolas,monospace;
  color:#9fb4c4;white-space:pre-wrap}
/* 波形 */
.wavebox{margin-top:6px;background:#0a0e12;border:1px solid var(--line);border-radius:8px;padding:8px}
#wave{display:block;width:100%;height:62px;cursor:crosshair;touch-action:none}
.waveinfo{display:flex;justify-content:space-between;font-size:11px;color:var(--dim);margin-top:4px}
.waveinfo b{color:var(--cyan);font-weight:600}
.switch{display:flex;align-items:center;gap:8px;margin-top:12px;font-size:13px;color:#cfdae4}
.switch input{width:auto;margin:0}
.selrow{display:flex;align-items:center;gap:7px;margin-top:8px;font-size:12px;color:var(--dim)}
.selrow .tin{width:82px;padding:4px 8px;font:12px Consolas,monospace;text-align:center;
  background:#0e1216;border:1px solid var(--line);border-radius:6px;color:var(--cyan)}
.selrow .tin:focus{outline:none;border-color:var(--blue);box-shadow:0 0 0 2px rgba(74,196,255,.12)}
.selrow .len{margin-left:auto;color:var(--dim)}
.selrow .len b{color:var(--cyan)}
.waveinfo code{background:#0e1216;padding:1px 4px;border-radius:3px;color:#9fb4c4;font-size:11px}
.hint{display:flex;align-items:center;gap:8px;margin-top:5px;font-size:11px;color:#6b7b8c}
.hint span{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:rtl;text-align:left}
button.mini{padding:2px 8px;font-size:11px;border-radius:5px}
</style></head><body>
<header>
  <h1>GP BASE 生成器 <span id="ver" style="font-size:11px;color:#5c6b7a"></span></h1>
  <span>左侧改字 → 右侧实时预览 → 满意再出片</span>
  <div class="sp"></div>
  <button class="small" id="showlog">查看日志</button>
  <button class="small" id="quitBtn" title="关闭后台服务">退出</button>
</header>
<div class="wrap">
  <div class="panel">
    <div class="tabs">
      <button id="tabCard" class="on">卡片预览</button>
      <button id="tabIntro">片头预览</button>
    </div>
    <label>BUILDER（制作者）</label><input id="builder">
    <label>FIGHTER（操作者）</label><input id="fighter">
    <div class="row">
      <div><label>SCALE</label><input id="scale"></div>
      <div><label>CLASS</label><input id="cls"></div>
    </div>
    <label>MODEL NO.</label><input id="model">
    <label>机体名 NAME</label><input id="name">

    <label>BGM</label>
    <div class="row" style="grid-template-columns:1fr 96px">
      <select id="bgm"></select>
      <button class="small" id="play">▶ 试听</button>
    </div>
    <div class="hint"><span id="bgmDir"></span><button class="mini" id="reloadList">刷新列表</button></div>
    <div class="wavebox">
      <canvas id="wave"></canvas>
      <div class="selrow">
        <span>开始</span><input id="selStart" class="tin" value="0:00.0" spellcheck="false">
        <span>结束</span><input id="selEnd" class="tin" value="0:12.0" spellcheck="false">
        <span class="len">时长 <b id="lenTxt">12.0s</b></span>
      </div>
      <div class="waveinfo">
        <span>全曲 <b id="durTxt">0:00</b> · 可直接输入 <code>90.5</code> 或 <code>1:30.5</code>，↑↓ 微调 0.1s（Shift 为 1s）</span>
      </div>
    </div>
    <div class="row" style="margin-top:12px">
      <div>
        <label style="margin-top:0">BGM 进场</label>
        <select id="bgmFrom">
          <option value="card">底图出现时开始</option>
          <option value="start">从片子开头铺</option>
        </select>
      </div>
      <div>
        <label style="margin-top:0">片头原声</label>
        <select id="logoSound">
          <option value="1">使用</option>
          <option value="0">静音</option>
        </select>
      </div>
    </div>
    <div class="switch">
      <input type="checkbox" id="spec" checked>
      <label for="spec" style="margin:0;color:#cfdae4">显示音乐律动柱子（上下频谱）</label>
    </div>

    <label>主题（底图 + 片头）</label>
    <select id="theme"></select>
    <div id="logoRow" style="display:none">
      <label>自定义片头</label>
      <select id="logo"></select>
    </div>

    <label>输出格式</label>
    <select id="fmt">
      <option value="mjpeg">AVI · MJPEG + PCM（默认）</option>
      <option value="device">MP4 · 设备兼容（Baseline + MP3，最省电）</option>
      <option value="mv1">AVI · MS Video1 / CRAM</option>
      <option value="raw">AVI · 未压缩 rawvideo（体积最大）</option>
      <option value="mp4">MP4 · H.264 + AAC（体积最小）</option>
    </select>

    <label>输出目录</label>
    <div class="row" style="grid-template-columns:1fr 62px 62px">
      <input id="outDir" spellcheck="false" placeholder="默认在程序目录下的 out">
      <button class="small" id="applyOut">应用</button>
      <button class="small" id="openOut">打开</button>
    </div>
    <div class="btns">
      <button class="primary" id="gen">生成视频</button>
      <button id="refresh">刷新预览</button>
    </div>
    <div class="bar"><i id="prog"></i></div>
    <div class="status" id="status"></div>
  </div>
  <div class="panel"><div class="preview"><img id="shot" alt="预览"></div></div>
</div>
<div id="logbox"><div style="padding:8px 12px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:center">
  <b style="font-size:12px;color:var(--dim)">日志 logs/app.log</b>
  <button class="small" id="reloadlog">刷新</button>
</div><pre id="log"></pre></div>
<script>
const F = ['builder','fighter','scale','cls','model','name'];
let mode='card', timer=null, job=null, opts={};
let audio=new Audio(), info=null, sel={start:0,end:12}, dragging=null, W=0, H=62;

function fmt(t){ t=Math.max(0,t||0); const m=Math.floor(t/60), s=t-m*60;
  return m+':'+(s<10?'0':'')+s.toFixed(1); }

function fillLists(keepBgm, keepLogo){
  const bgm=document.getElementById('bgm'), lg=document.getElementById('logo');
  const cv=keepBgm!==undefined?keepBgm:bgm.value;
  const cl=keepLogo!==undefined?keepLogo:lg.value;
  bgm.innerHTML=opts.bgm.length?opts.bgm.map(f=>`<option>${f}</option>`).join('')
                              :'<option value="">（bgm 文件夹为空）</option>';
  if(cv && opts.bgm.indexOf(cv)>=0) bgm.value=cv;
  if(opts.cfg.bgm_name && opts.bgm.indexOf(opts.cfg.bgm_name)>=0) bgm.value=opts.cfg.bgm_name;
  lg.innerHTML=opts.logo.length?opts.logo.map(f=>`<option>${f}</option>`).join('')
                              :'<option value="">（logo 文件夹为空）</option>';
  if(cl && opts.logo.indexOf(cl)>=0) lg.value=cl;
  else if(opts.logo.indexOf('PPSE.avi')>=0) lg.value='PPSE.avi';
  const th=document.getElementById('theme');
  const names=(opts.themes||[]).map(t=>t.name);
  th.innerHTML=names.map(n=>`<option value="${n}">${n}</option>`).join('')+
               '<option value="custom">自定义（只换片头）</option>';
  if(opts.default_theme && names.indexOf(opts.default_theme)>=0) th.value=opts.default_theme;
  toggleLogoRow();
  document.getElementById('bgmDir').textContent = opts.dirs ? ('读取自 ' + opts.dirs.bgm) : '';
  document.getElementById('bgmDir').title = opts.dirs ? opts.dirs.bgm : '';
  if(opts.version) document.getElementById('ver').textContent = 'v' + opts.version;
  if(opts.output){
    const vc=opts.output.vcodec, fm=document.getElementById('fmt');
    if(vc==='rawvideo') fm.value='raw';
    else if(vc==='libx264') fm.value=(opts.output&&opts.output.profile==='baseline')?'device':'mp4';
    else if(vc==='msvideo1') fm.value='mv1';
    else fm.value='mjpeg';
  }
}

async function refreshLists(){
  const r=await fetch('/api/options'); const old=opts; opts=await r.json();
  fillLists();
  if(opts.bgm.length && (!old || old.bgm.join()!==opts.bgm.join())){
    await loadBgm(document.getElementById('bgm').value);
  }
}

document.getElementById('reloadList').addEventListener('click', refreshLists);
window.addEventListener('focus', ()=>{ refreshLists(); });

async function boot(){
  const r=await fetch('/api/options'); opts=await r.json();
  for(const k of F) document.getElementById(k).value=opts.defaults[k];
  fillLists();
  try{
    const rr=await fetch('/api/out'); const jo=await rr.json();
    document.getElementById('outDir').value=jo.path||'';
  }catch(e){}
  sizeCanvas();
  const sel=document.getElementById('bgm');
  if(sel.value) await loadBgm(sel.value);
  preview();
}

async function loadBgm(name){
  try{
    const r=await fetch('/api/bgm_info?name='+encodeURIComponent(name));
    if(!r.ok) throw new Error(await r.text());
    info=await r.json();
    audio.src='/api/audio/'+encodeURIComponent(name);
    sel.start=0; sel.end=Math.min(info.duration, 12);
    drawWave(); syncInputs(false); preview();
  }catch(e){ document.getElementById('status').textContent='读取 BGM 失败: '+e.message; }
}

function sizeCanvas(){
  const cv=document.getElementById('wave');
  const dpr=window.devicePixelRatio||1;
  W=cv.clientWidth||600; H=62;
  cv.width=W*dpr; cv.height=H*dpr;
  cv.getContext('2d').setTransform(dpr,0,0,dpr,0,0);
  drawWave();
}

function drawWave(){
  const cv=document.getElementById('wave'), ctx=cv.getContext('2d');
  ctx.clearRect(0,0,W,H);
  if(!info){ return; }
  const n=info.peaks.length, bw=W/n;
  const x0=sel.start/info.duration*W, x1=sel.end/info.duration*W;
  for(let i=0;i<n;i++){
    const x=i*bw, p=info.peaks[i], h=Math.max(1,p*(H-10));
    const inside = x>=x0 && x<=x1;
    ctx.fillStyle = inside ? 'rgba(123,247,255,0.95)' : 'rgba(90,120,140,0.45)';
    ctx.fillRect(x, (H-h)/2, Math.max(1,bw-0.6), h);
  }
  // 选区边框
  ctx.strokeStyle='rgba(74,196,255,0.9)'; ctx.lineWidth=1;
  ctx.strokeRect(x0+0.5, 0.5, Math.max(1,x1-x0-1), H-1);
  // 手柄
  ctx.fillStyle='#7bf7ff';
  ctx.fillRect(x0-1.5,0,3,H); ctx.fillRect(x1-1.5,0,3,H);
  // 播放头
  if(!audio.paused && audio.currentTime>=0 && audio.currentTime<=info.duration){
    const px=audio.currentTime/info.duration*W;
    ctx.fillStyle='#ffd166'; ctx.fillRect(px-0.5,0,1,H);
  }
}

const elStart=document.getElementById('selStart'), elEnd=document.getElementById('selEnd');

function fmtInput(t){ t=Math.max(0,t); const m=Math.floor(t/60), s=t-m*60;
  return m+':'+(s<10?'0':'')+s.toFixed(1); }

function parseTime(str){
  if(str===null||str===undefined) return NaN;
  let v=String(str).trim().replace('：',':').replace('，','.').replace('。','.');
  if(!v) return NaN;
  if(v.indexOf(':')>=0){
    const parts=v.split(':');
    if(parts.length>3) return NaN;
    let t=0;
    for(const p of parts){ const n=Number(p); if(isNaN(n)) return NaN; t=t*60+n; }
    return t;
  }
  const n=Number(v);
  return isNaN(n)?NaN:n;
}

function syncInputs(force){
  if(info){
    if(force || document.activeElement!==elStart) elStart.value=fmtInput(sel.start);
    if(force || document.activeElement!==elEnd)   elEnd.value=fmtInput(sel.end);
    document.getElementById('durTxt').textContent=fmt(info.duration);
  }
  document.getElementById('lenTxt').textContent=(sel.end-sel.start).toFixed(1)+'s';
}

function applyInputs(){
  if(!info) return;
  const a=parseTime(elStart.value), b=parseTime(elEnd.value);
  if(!isNaN(a)) sel.start=Math.min(Math.max(0,a), Math.max(0,info.duration-1));
  if(!isNaN(b)) sel.end=Math.min(Math.max(b,sel.start+1), info.duration);
  if(sel.end-sel.start<1) sel.end=Math.min(info.duration, sel.start+1);
  if(sel.start>sel.end-1) sel.start=Math.max(0, sel.end-1);
  syncInputs(true); drawWave(); schedule();
}

function nudge(el, delta){
  const v=parseTime(el.value);
  if(isNaN(v)) return;
  el.value=fmtInput(Math.max(0, v+delta));
  applyInputs();
}

if(elStart&&elEnd){
  [elStart, elEnd].forEach(el=>{
    el.addEventListener('change', applyInputs);
    el.addEventListener('blur', applyInputs);
    el.addEventListener('keydown', e=>{
      if(e.key==='Enter'){ el.blur(); return; }
      if(e.key!=='ArrowUp' && e.key!=='ArrowDown') return;
      e.preventDefault();
      nudge(el, (e.key==='ArrowUp'?1:-1)*(e.shiftKey?1:0.1));
    });
  });
}

function posToTime(e){
  const cv=document.getElementById('wave'), r=cv.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width;
  return Math.max(0, Math.min(1,x))*info.duration;
}

document.getElementById('wave').addEventListener('pointerdown', e=>{
  if(!info) return;
  const t=posToTime(e), cv=document.getElementById('wave'), r=cv.getBoundingClientRect();
  const px=(e.clientX-r.left)/r.width*W;
  const xs=sel.start/info.duration*W, xe=sel.end/info.duration*W;
  if(Math.abs(px-xs)<9) dragging='start';
  else if(Math.abs(px-xe)<9) dragging='end';
  else { dragging='new'; sel.start=t; sel.end=Math.min(info.duration,t+1); }
  cv.setPointerCapture(e.pointerId);
  drawWave(); syncInputs(false);
});

document.getElementById('wave').addEventListener('pointermove', e=>{
  if(!dragging||!info) return;
  const t=posToTime(e);
  if(dragging==='start') sel.start=Math.min(t, sel.end-1);
  else sel.end=Math.max(t, sel.start+1);
  sel.start=Math.max(0,sel.start); sel.end=Math.min(info.duration,sel.end);
  drawWave(); syncInputs(false);
});

document.getElementById('wave').addEventListener('pointerup', e=>{
  if(!dragging) return;
  dragging=null;
  if(sel.end-sel.start<1){ sel.end=Math.min(info.duration, sel.start+1); }
  drawWave(); syncInputs(false); schedule();
});

audio.addEventListener('timeupdate', ()=>{
  if(!audio.paused && info && audio.currentTime>=sel.end){ audio.pause(); setPlayLabel(); }
  drawWave();
});
audio.addEventListener('play', setPlayLabel);
audio.addEventListener('pause', setPlayLabel);
function setPlayLabel(){
  document.getElementById('play').textContent = audio.paused ? '▶ 试听' : '❚❚ 停止';
}
document.getElementById('play').addEventListener('click', ()=>{
  if(!info) return;
  if(!audio.paused){ audio.pause(); return; }
  audio.currentTime=sel.start;
  audio.play().catch(e=>{ document.getElementById('status').textContent='无法播放: '+e.message; });
});

document.getElementById('bgm').addEventListener('change', e=>{
  audio.pause(); loadBgm(e.target.value);
});
document.getElementById('spec').addEventListener('change', ()=>schedule());
['bgmFrom','logoSound'].forEach(id=>document.getElementById(id)
  .addEventListener('change', ()=>schedule()));
function toggleLogoRow(){
  const v=document.getElementById('theme').value;
  document.getElementById('logoRow').style.display=(v==='custom')?'block':'none';
}
document.getElementById('theme').addEventListener('change',()=>{ toggleLogoRow(); preview(); });
document.getElementById('logo').addEventListener('change', ()=>preview());
document.getElementById('refresh').addEventListener('click', ()=>preview());
document.querySelectorAll('input[type=text],#name,#model,#scale,#cls,#builder,#fighter')
  .forEach(el=>el.addEventListener('input', schedule));

function spec(){
  const o={mode};
  for(const k of F) o[k]=document.getElementById(k).value;
  o.bgm=document.getElementById('bgm').value;
  o.theme=document.getElementById('theme').value;
  o.logo=document.getElementById('logo').value;
  o.start=sel.start; o.end=sel.end;
  o.spectrum=document.getElementById('spec').checked;
  o.bgm_from=document.getElementById('bgmFrom').value;
  o.format=document.getElementById('fmt').value;
  o.logo_sound=document.getElementById('logoSound').value;
  return o;
}
function schedule(){ clearTimeout(timer); timer=setTimeout(preview, 380); }

async function preview(){
  const st=document.getElementById('status');
  st.textContent='预览生成中…'; st.className='status';
  try{
    const r=await fetch('/api/preview',{method:'POST',body:JSON.stringify(spec())});
    if(!r.ok) throw new Error(await r.text());
    const b=await r.blob();
    document.getElementById('shot').src=URL.createObjectURL(b);
    st.textContent='';
  }catch(e){ st.textContent='预览失败: '+e.message; st.className='status err'; }
}

document.getElementById('tabCard').addEventListener('click',()=>{mode='card';tab();});
document.getElementById('tabIntro').addEventListener('click',()=>{mode='intro';tab();});
function tab(){
  document.getElementById('tabCard').className=mode==='card'?'on':'';
  document.getElementById('tabIntro').className=mode==='intro'?'on':'';
  preview();
}

document.getElementById('applyOut').addEventListener('click', async ()=>{
  const p=document.getElementById('outDir').value.trim();
  const st=document.getElementById('status');
  const r=await fetch('/api/out',{method:'POST',body:JSON.stringify({path:p})});
  const j=await r.json().catch(()=>({}));
  if(!r.ok){ st.textContent='输出目录设置失败: '+(j.error||''); st.className='status err'; return; }
  document.getElementById('outDir').value=j.path;
  st.textContent='输出目录已改为 '+j.path; st.className='status';
});
document.getElementById('openOut').addEventListener('click', ()=>{
  fetch('/api/open_out',{method:'POST',body:'{}'});
});
document.getElementById('quitBtn').addEventListener('click', async ()=>{
  if(!confirm('关闭程序？正在渲染的任务会中断。')) return;
  try{ await fetch('/api/quit'); }catch(e){}
  document.body.innerHTML='<div style="padding:60px;text-align:center;color:#8b98a6;font:16px Microsoft YaHei">'+
    '程序已关闭，可以关掉这个页面了。</div>';
});
document.getElementById('showlog').addEventListener('click',async()=>{
  const box=document.getElementById('logbox'); box.classList.toggle('on');
  if(box.classList.contains('on')) await loadLog();
});
document.getElementById('reloadlog').addEventListener('click',loadLog);
async function loadLog(){
  try{ const r=await fetch('/api/log'); const el=document.getElementById('log');
    el.textContent=await r.text(); el.scrollTop=el.scrollHeight; }catch(e){}
}

document.getElementById('gen').addEventListener('click',async()=>{
  const btn=document.getElementById('gen'), st=document.getElementById('status');
  btn.disabled=true; st.textContent='排队中…'; st.className='status';
  document.getElementById('prog').style.width='0%';
  const r=await fetch('/api/render',{method:'POST',body:JSON.stringify(spec())});
  const j=await r.json(); job=j.id; poll();
});

async function poll(){
  const st=document.getElementById('status'), pr=document.getElementById('prog');
  const r=await fetch('/api/job?id='+job); const j=await r.json();
  if(j.state==='done'){
    st.innerHTML=`<span class="ok">完成</span> · <a href="/files/${encodeURIComponent(j.file)}" target="_blank">打开视频</a>`;
    st.className='status'; pr.style.width='100%';
    document.getElementById('gen').disabled=false; return;
  }
  if(j.state==='error'){
    st.innerHTML='失败: '+j.error+' · <a href="#" onclick="document.getElementById(\'showlog\').click();return false">看日志</a>';
    st.className='status err'; document.getElementById('gen').disabled=false; return;
  }
  pr.style.width=Math.round((j.progress||0)*100)+'%';
  st.textContent=j.stage+' '+Math.round((j.progress||0)*100)+'%';
  setTimeout(poll,400);
}
window.addEventListener('resize', sizeCanvas);
boot();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_audio(self, path):
        size = os.path.getsize(path)
        rng = self.headers.get('Range')
        ctype = 'audio/mp4' if path.lower().endswith('.mp4') else 'audio/mpeg'
        if rng and rng.startswith('bytes='):
            try:
                s, e = rng[6:].split('-')
                start = int(s) if s else 0
                end = int(e) if e else size - 1
            except Exception:
                start, end = 0, size - 1
            end = min(end, size - 1)
            length = max(0, end - start + 1)
            with open(path, 'rb') as f:
                f.seek(start)
                data = f.read(length)
            self.send_response(206)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Accept-Ranges', 'bytes')
            self.end_headers()
            self.wfile.write(data)
            return
        with open(path, 'rb') as f:
            data = f.read()
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Accept-Ranges', 'bytes')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        qs = parse_qs(u.query)
        t0 = time.time()
        if p in ('/', '/index.html'):
            return self._send(200, PAGE, 'text/html; charset=utf-8')
        if p == '/api/options':
            themes = []
            for t in B.list_themes():
                themes.append({'name': t['name'], 'intro': t['intro']})
            return self._send(200, {'bgm': list_bgm(), 'logo': list_logo(),
                                    'themes': themes,
                                    'default_theme': CFG.get('default_theme') or
                                    (themes[0]['name'] if themes else ''),
                                    'version': APP_VERSION,
                                    'output': CFG.get('output', {}),
                                    'dirs': {'bgm': paths.ext('bgm'),
                                             'logo': paths.ext('logo'),
                                             'out': CFG['out_dir']},
                                    'defaults': DEFAULTS,
                                    'cfg': {'duration_sec': CFG['duration_sec'],
                                            'bgm_name': CFG.get('bgm_name', ''),
                                            'bgm_start_sec': CFG.get('bgm_start_sec', 0)}})
        if p == '/api/bgm_info':
            name = qs.get('name', [''])[0]
            path = bgm_abspath(name)
            if not path:
                return self._send(404, {'error': 'no such bgm'})
            try:
                return self._send(200, audio_info(path))
            except Exception as e:
                log.error('音频分析失败 %s', e)
                return self._send(500, {'error': str(e)})
        if p.startswith('/api/audio/'):
            name = unquote(p[len('/api/audio/'):])
            path = bgm_abspath(name)
            if not path:
                return self._send(404, 'not found', 'text/plain')
            return self._serve_audio(path)
        if p == '/api/job':
            qid = qs.get('id', [''])[0]
            j = JOBS.get(qid)
            if not j:
                return self._send(404, {'error': 'no job'})
            return self._send(200, {k: j.get(k) for k in
                                    ('state', 'stage', 'progress', 'file', 'error')})
        if p == '/api/quit':
            log.info('用户点了退出，服务关闭')
            self._send(200, {'ok': True})

            def _bye():
                time.sleep(0.3)
                try:
                    HTTPD.shutdown()
                except Exception:
                    pass
                time.sleep(0.2)
                os._exit(0)
            threading.Thread(target=_bye, daemon=True).start()
            return
        if p == '/api/out':
            return self._send(200, {'path': CFG['out_dir']})
        if p == '/api/log':
            return self._send(200, tail_log(), 'text/plain; charset=utf-8',
                              {'Cache-Control': 'no-store'})
        if p.startswith('/files/'):
            name = os.path.basename(unquote(p[len('/files/'):]))
            fp = os.path.join(CFG['out_dir'], name)
            if os.path.exists(fp):
                with open(fp, 'rb') as f:
                    data = f.read()
                log.info('下载 %s (%.2f MB)', name, len(data) / 1048576)
                ct = 'video/x-msvideo' if name.lower().endswith('.avi') else 'video/mp4'
                return self._send(200, data, ct)
            return self._send(404, 'not found', 'text/plain')
        if p == '/favicon.ico':
            return self._send(204, b'', 'image/x-icon')
        self._send(404, 'not found', 'text/plain')
        log.debug('GET %s -> 404 (%.0fms)', p, (time.time() - t0) * 1000)

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b'{}'
        try:
            payload = json.loads(raw or b'{}')
        except Exception:
            log.warning('请求体不是 JSON: %r', raw[:200])
            payload = {}
        if u.path == '/api/preview':
            t0 = time.time()
            try:
                im = render_preview(payload)
                buf = io.BytesIO()
                im.save(buf, 'PNG')
                self._send(200, buf.getvalue(), 'image/png', {'Cache-Control': 'no-store'})
                log.debug('预览 %dx%d %.0fms', im.width, im.height,
                          (time.time() - t0) * 1000)
            except Exception as e:
                log.error('预览失败: %s\n%s', e, traceback.format_exc())
                self._send(500, f'{e}', 'text/plain; charset=utf-8')
            return
        if u.path == '/api/out':
            raw = (payload.get('path') or '').strip().strip('"')
            if not raw:
                return self._send(400, {'error': '路径为空'})
            newp = os.path.normpath(os.path.expandvars(os.path.expanduser(raw)))
            try:
                os.makedirs(newp, exist_ok=True)
            except Exception as e:
                log.warning('输出目录不可用: %s (%s)', newp, e)
                return self._send(400, {'error': f'无法创建目录: {e}'})
            CFG['out_dir'] = newp
            st = load_settings()
            st['out_dir'] = newp
            save_settings(st)
            log.info('输出目录改为 %s', newp)
            return self._send(200, {'path': newp})
        if u.path == '/api/open_out':
            ok = paths.open_folder(CFG['out_dir'])
            log.info('打开输出目录 %s -> %s', CFG['out_dir'], ok)
            return self._send(200, {'ok': ok, 'path': CFG['out_dir']})
        if u.path == '/api/render':
            jid = uuid.uuid4().hex[:12]
            JOBS[jid] = {'state': 'running', 'stage': '准备', 'progress': 0.0, 't': time.time()}
            threading.Thread(target=worker, args=(jid, payload), daemon=True,
                             name=f'job-{jid[:6]}').start()
            log.info('收到生成请求 job=%s', jid)
            self._send(200, {'id': jid})
            return
        self._send(404, 'not found', 'text/plain')


def open_browser():
    if os.environ.get('GPBASE_NO_BROWSER') == '1':
        return
    try:
        import webbrowser
        webbrowser.open(f'http://127.0.0.1:{PORT}')
    except Exception:
        log.warning('打开浏览器失败')


def is_our_server(port, timeout=2.0):
    """端口上跑的是不是我们自己。"""
    try:
        import urllib.request
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/options',
                                    timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8'))
            return 'defaults' in data
    except Exception:
        return False


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('127.0.0.1', port)) != 0


def main():
    global CFG, PORT
    setup_logging()
    paths.ensure_dirs()
    paths.seed_assets()
    CFG = B.load_config()
    try:
        PORT = int(CFG.get('port') or PORT)
    except Exception:
        pass
    st = load_settings()
    if st.get('out_dir'):
        try:
            os.makedirs(st['out_dir'], exist_ok=True)
            CFG['out_dir'] = st['out_dir']
        except Exception:
            log.warning('保存的输出目录不可用，回退: %s', st.get('out_dir'))
    os.makedirs(CFG['out_dir'], exist_ok=True)
    # 清理上次中断留下的临时音频
    for pat in ('_aud_*.wav', '_bgm_*.wav'):
        for f in glob.glob(os.path.join(CFG['out_dir'], pat)):
            try:
                os.remove(f)
            except OSError:
                pass

    log.info('=' * 60)
    log.info('GP Base 生成器启动')
    log.info('目录      : %s', HERE)
    log.info('Python    : %s', sys.version.split()[0])
    log.info('ffmpeg    : %s', B.FFMPEG)
    log.info('字体      : %s', R.FONT_MAIN)
    log.info('底图      : %s', R.PLATE)
    log.info('输出      : %d x %d @ %sfps', CFG['width'], CFG['height'], CFG['fps'])
    log.info('版本      : v%s', APP_VERSION)
    log.info('bgm 目录  : %s  -> %s', paths.ext('bgm'), list_bgm() or '（空）')
    log.info('logo 目录 : %s  -> %s', paths.ext('logo'), list_logo() or '（空）')
    log.info('输出目录  : %s', CFG['out_dir'])

    if not port_free(PORT):
        if is_our_server(PORT):
            log.warning('程序已经在运行（端口 %d），直接打开浏览器', PORT)
            say(f'已经在运行： http://127.0.0.1:{PORT}')
            open_browser()
            return 0
        msg = (f'端口 {PORT} 被其他程序占用了，本程序起不来。\n\n'
               f'两个办法：\n'
               f'1) 关掉占用该端口的程序\n'
               f'2) 打开 config.json，把 "port" 改成别的数字（比如 8778），再双击 GPBase.exe')
        log.error('端口 %d 被其他程序占用', PORT)
        if getattr(sys, 'frozen', False):
            paths.message_box(msg)
        else:
            say(msg)
        return 3

    global HTTPD
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    srv.daemon_threads = True
    HTTPD = srv
    log.info('监听 http://127.0.0.1:%d', PORT)
    say(f'GP Base 生成器已启动: http://127.0.0.1:{PORT}')
    say(f'日志: {LOG_PATH}')
    threading.Timer(0.6, open_browser).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log.info('收到 Ctrl+C')
    finally:
        srv.server_close()
        log.info('服务已关闭')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        err = traceback.format_exc()
        try:
            setup_logging()
            log.error('启动失败:\n%s', err)
        except Exception:
            pass
        if getattr(sys, 'frozen', False):
            paths.message_box('启动失败，详情见日志：\n' + str(LOG_PATH) + '\n\n' + err[-500:])
        else:
            print(err)
        sys.exit(1)
