"""GP Base 渲染器 v5 —— 贴底图 + 只叠文字。
底图 480x800 提供所有框线、色块、PPSE 标志；这里只负责把字排进对应位置。
"""
import os
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

import paths

BASE = paths.APP_DIR
FONT_MAIN = paths.res('font.ttf')
PLATE = paths.res('plate.png')
LOGO = paths.res('ppse.png')

DW, DH = 480.0, 800.0

TXT     = (74, 196, 255)
TXT_DK  = (8, 40, 90)
BLK_T   = (198, 252, 255)
BLK_B   = (88, 196, 222)

# ---------- 底图上的文字锚点（480x800 设计单位） ----------
A = {
    'box1': (104, 452, 154, 207),     # x0, x1, y0, y1 —— BUILDER 名字
    'box2': (104, 452, 250, 302),     # FIGHTER 名字
    'rows': [                         # (x, y中心, 字高)
        ('scale', 176, 376.5, 20.0),
        ('cls',   176, 405.5, 19.0),
        ('model', 176, 435.5, 20.0),
    ],
    'big': (32, 450, 459, 600),       # 大 NAME 框
    'big_lines': [(489, 521), (525, 557)],
    'top_x': (10, 470), 'top_y': 18.0, 'top_n': 60,
    'bot_x': (10, 470), 'bot_y': 796.0, 'bot_n': 84,
}

_fc = {}


def F(px):
    px = max(4, int(px))
    if px not in _fc:
        _fc[px] = ImageFont.truetype(FONT_MAIN, px)
    return _fc[px]


def sprite(text, size, color, q, stroke=0.0, stroke_color=None, glow=0.0, tracking=0.0):
    fs = max(6, int(round(size*q)))
    sw = int(round(stroke*q))
    gp = glow*q
    tr = tracking*q
    f = F(fs)
    d0 = ImageDraw.Draw(Image.new('L', (4, 4)))
    adv = [f.getlength(ch) for ch in text]
    total = sum(adv) + tr*max(0, len(text)-1)
    bb = d0.textbbox((0, 0), text, font=f, stroke_width=sw)
    pad = int(round(gp*3 + sw + 3))
    w = int(round(total)) + pad*2 + int(fs*0.15) + 2
    h = (bb[3]-bb[1]) + pad*2
    top_off = bb[1]
    first = d0.textbbox((0, 0), text[0] if text else 'M', font=f, stroke_width=sw)[0]

    def draw_on(img, fill):
        dd = ImageDraw.Draw(img)
        cx = pad - first
        for i, ch in enumerate(text):
            dd.text((cx, pad - top_off), ch, font=f, fill=fill, stroke_width=sw, stroke_fill=fill)
            cx += (adv[i] if i < len(adv) else 0) + tr

    mask = Image.new('L', (w, h), 0)
    draw_on(mask, 255)
    out = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    if gp > 0:
        g = Image.new('RGBA', (w, h), (stroke_color or color) + (0,))
        g.putalpha(mask.filter(ImageFilter.GaussianBlur(gp)).point(lambda v: int(v*0.8)))
        out = Image.alpha_composite(out, g)
    if sw > 0 and stroke_color:
        sc = Image.new('RGBA', (w, h), stroke_color + (255,))
        sc.putalpha(mask)
        out = Image.alpha_composite(out, sc)
    fg = Image.new('RGBA', (w, h), color + (255,))
    bm = Image.new('L', (w, h), 0)
    draw_on(bm, 255)
    fg.putalpha(bm)
    out = Image.alpha_composite(out, fg)
    b2 = out.split()[-1].getbbox()
    if not b2:
        return out
    core = bm.getbbox() or b2
    out = out.crop(b2)
    out.core = (core[0]-b2[0], core[1]-b2[1], core[2]-b2[0], core[3]-b2[1])
    hb = d0.textbbox((0, 0), 'H', font=f, stroke_width=0)
    if any(ord(ch) > 0x2E80 for ch in text):
        out.cap = max(1, core[3]-core[1])
    else:
        out.cap = max(1, hb[3]-hb[1])
    return out


def fit(sp, box_w, box_h, max_stretch=1.6):
    core = getattr(sp, 'core', (0, 0, sp.width, sp.height))
    cw = max(1, core[2]-core[0])
    ch = getattr(sp, 'cap', None) or max(1, core[3]-core[1])
    k = box_h / ch
    if cw*k > box_w:
        k = box_w / cw
        if ch*k*max_stretch < box_h:
            k = box_h / ch / max_stretch
    return sp.resize((max(1, int(sp.width*k)), max(1, int(sp.height*k))), Image.LANCZOS)


def fit_w(sp, box_w, box_h, x_stretch=1.35):
    core = getattr(sp, 'core', (0, 0, sp.width, sp.height))
    cw = max(1, core[2]-core[0])
    ch = getattr(sp, 'cap', None) or max(1, core[3]-core[1])
    k = box_h / ch
    if cw*k > box_w:
        return fit(sp, box_w, box_h, max_stretch=3.0)
    sx = min(box_w/(cw*k), x_stretch)
    return sp.resize((max(1, int(sp.width*k*sx)), max(1, int(sp.height*k))), Image.LANCZOS)


def wrap(name, max_chars=15):
    if len(name) <= max_chars:
        return [name]
    words = name.split()
    if len(words) == 1:
        half = (len(name)+1)//2
        return [name[:half].strip(), name[half:].strip()]
    lines, cur = [], ''
    for w in words:
        cand = (cur+' '+w).strip()
        if len(cand) <= max_chars or not cur:
            cur = cand
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    while len(lines) > 2:
        lines = [lines[0], ' '.join(lines[1:])]
    return lines


_plate_cache = {}


def plate_image(q, path=None):
    p = path or PLATE
    key = (p, round(q, 4))
    if key in _plate_cache:
        return _plate_cache[key]
    im = Image.open(p).convert('RGBA')
    w = int(round(DW*q))
    h = int(round(DH*q))
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    _plate_cache[key] = im
    return im


def build_elements(spec, q=1.0):
    """把所有"用户输入"的文字拆成独立图层，按出现顺序返回。"""
    els = []

    def add(img, x, y):
        core = getattr(img, 'core', (0, 0, img.width, img.height))
        els.append({'img': img, 'x': int(round(x)), 'y': int(round(y)), 'core': core})

    # BUILDER / FIGHTER
    for key, val in (('box1', spec['builder']), ('box2', spec['fighter'])):
        x0, x1, y0, y1 = A[key]
        body = fit_w(sprite(val, 52, TXT, q, stroke=1.1, stroke_color=TXT_DK, glow=1.4,
                            tracking=2.6),
                     (x1 - x0 - 4)*q, 40*q, x_stretch=1.30)
        add(body, x0*q, ((y0 + y1)/2)*q - body.height/2)

    # SCALE / CLASS / MODEL NO.
    for i, (key, x, cy, cap) in enumerate(A['rows']):
        val = [spec['scale'], spec['cls'], spec['model']][i]
        v = fit_w(sprite(val, 34, TXT, q, stroke=0.7, stroke_color=TXT_DK, glow=0.8,
                         tracking=0.0),
                  (452 - x)*q, cap*q, x_stretch=1.16)
        add(v, x*q, cy*q - v.height/2)

    # 机体名（大框，逐行）
    x0, x1, y0, y1 = A['big']
    for i, line in enumerate(wrap(spec['name'])[:2]):
        ly0, ly1 = A['big_lines'][i]
        body = fit_w(sprite(line, 50, TXT, q, stroke=1.5, stroke_color=TXT_DK, glow=2.2,
                            tracking=1.6),
                     (x1 - x0)*q, (ly1 - ly0)*q, x_stretch=1.28)
        add(body, (x0 + x1)/2*q - body.width/2, ((ly0 + ly1)/2 + 1)*q - body.height/2)

    return els


CURSOR = (206, 252, 255)


def compose(els, q, progresses, alpha=1.0, cursor=True, plate=None):
    """底图 + 按进度横向扫出的文字层。"""
    im = plate_image(q, plate).copy()
    d = ImageDraw.Draw(im)
    for el, p in zip(els, progresses):
        if p <= 0:
            continue
        img = el['img']
        if p >= 1:
            part = img
        else:
            wpx = max(1, int(round(img.width*p)))
            part = img.crop((0, 0, wpx, img.height))
        im.paste(part, (el['x'], el['y']), part)
        if cursor and 0 < p < 1:
            cx0, cy0, cx1, cy1 = el['core']
            x = el['x'] + int(round(img.width*p))
            d.line([(x, el['y'] + cy0), (x, el['y'] + cy1)],
                   fill=CURSOR + (170,), width=max(1, int(round(q*1.6))))
    if alpha < 1:
        im = ImageEnhance.Brightness(im).enhance(alpha)
    return im


def render_card(spec, q=1.0, plate=None):
    els = build_elements(spec, q)
    return compose(els, q, [1.0]*len(els), cursor=False, plate=plate)


def _black(q):
    return Image.new('RGB', (int(round(DW*q)), int(round(DH*q))), (0, 0, 0))


def _over(im, blocks):
    if blocks is None:
        return im.convert('RGB') if im.mode != 'RGB' else im
    return Image.alpha_composite(im.convert('RGBA'), blocks).convert('RGB')


def wipe_x(im, p):
    """整体从左到右露出：保留左侧 p 比例，其余纯黑。"""
    if p >= 1.0:
        return im
    wpx = max(1, int(round(im.width * max(0.0, p))))
    out = Image.new('RGB', im.size, (0, 0, 0))
    out.paste(im.crop((0, 0, wpx, im.height)), (0, 0))
    return out


def frame(els, q, t, cfg, blocks=None, logo_path=None, logo_img=None, plate=None):
    """按绝对时间 t 合成一帧 RGB。

    时间线（cfg['_timeline'] 由 batch 按片头素材实际时长算好）：
        黑 → 片头(logo 图片或视频) → 黑 → 底图整体从左到右扫入 → 文字逐条扫出
    """
    intro = cfg.get('intro') or {}
    if not intro.get('enabled'):
        im = compose(els, q, [1.0]*len(els), cursor=False, plate=plate)
        return _over(im, blocks)

    lw = intro.get('logo_w', 340)
    tl = cfg.get('_timeline')
    if tl is None:
        d = float(intro.get('delay', 0.0))
        lin = float(intro.get('logo_in', 0.0))
        hold = float(intro.get('logo_hold', 0.0))
        gap = float(intro.get('gap', 0.0))
        tl = {'delay': d, 'logo_dur': lin + hold, 'gap': gap,
              't_card': d + lin + hold + gap,
              'wipe': float(intro.get('card_in', 0.0)), 'fade_out': 0.0}

    d = float(tl['delay'])
    ldur = float(tl['logo_dur'])
    t_card = float(tl['t_card'])
    wipe_d = float(tl.get('wipe', 0.0))
    fade_out = float(tl.get('fade_out', 0.0))

    if t < d:
        return _black(q)

    if t < d + ldur:
        if logo_img is not None:
            im = logo_img
            if fade_out > 0 and t > d + ldur - fade_out:
                k = max(0.0, (d + ldur - t) / max(1e-6, fade_out))
                im = ImageEnhance.Brightness(im).enhance(k)
            return im.convert('RGB') if im.mode != 'RGB' else im
        a = min(1.0, (t - d) / max(1e-6, ldur)) if ldur > 0 else 1.0
        return render_intro_logo(q, a, logo_path, lw).convert('RGB')

    if t < t_card:
        return _black(q)

    tc = t - t_card
    wprog = 1.0 if wipe_d <= 0 else min(1.0, tc / wipe_d)
    tr = tc - wipe_d

    rv = cfg.get('reveal') or {}
    if rv.get('enabled', True):
        start = float(rv.get('start', 0.25))
        step = float(rv.get('step', 0.30))
        dur = max(1e-6, float(rv.get('dur', 0.30)))
        progs = []
        for i in range(len(els)):
            p = (tr - start - i * step) / dur
            progs.append(0.0 if p <= 0 else (1.0 if p >= 1 else p))
        cursor = bool(rv.get('cursor', True)) and tr > 0
    else:
        progs = [1.0] * len(els)
        cursor = False

    im = compose(els, q, progs, cursor=cursor, plate=plate)
    im = _over(im, blocks)
    return wipe_x(im, wprog)


def reveal_end(cfg, n_items, wipe=None):
    """整段入场结束需要多久（给时长计算用）。"""
    intro = cfg.get('intro') or {}
    if not intro.get('enabled'):
        return 0.0
    d = float(intro.get('delay', 0.0)) + float(intro.get('logo_in', 0.0)) + \
        float(intro.get('logo_hold', 0.0)) + float(intro.get('gap', 0.0)) + \
        float(intro.get('card_in', 0.0))
    rv = cfg.get('reveal') or {}
    if rv.get('enabled', True):
        d += float(rv.get('start', 0.25)) + (n_items - 1)*float(rv.get('step', 0.30)) + \
            float(rv.get('dur', 0.30))
    return d


CURSOR_C = (206, 252, 255)


def _blocks(draw, q, x0, x1, y_base, n, heights, gap=0.85, downward=False):
    """bar 从 y_base 长出：downward=False 向上伸展，True 向下悬垂。

    亮面永远在「顶端」——也就是律动的前沿那一侧。
    """
    bw = (x1 - x0)/n
    for i in range(n):
        h = max(1.0, heights[i])
        bx = x0 + i*bw + gap*0.5
        if downward:
            top, bot = y_base, y_base + h
            draw.rectangle([bx*q, top*q, (bx + bw - gap)*q, bot*q], fill=BLK_B + (255,))
            draw.rectangle([bx*q, (bot - 0.8)*q, (bx + bw - gap)*q, bot*q],
                           fill=BLK_T + (255,))
        else:
            top, bot = y_base - h, y_base
            draw.rectangle([bx*q, top*q, (bx + bw - gap)*q, bot*q], fill=BLK_B + (255,))
            draw.rectangle([bx*q, top*q, (bx + bw - gap)*q, (top + 0.8)*q],
                           fill=BLK_T + (255,))


def render_blocks_only(q, spectrum):
    """透明底频谱层（顶条向下悬垂，底条向上伸展）。"""
    im = Image.new('RGBA', (int(round(DW*q)), int(round(DH*q))), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    n = A['top_n']
    hs = [1.2 + 9.0*spectrum[(i*len(spectrum))//n % len(spectrum)] for i in range(n)]
    _blocks(d, q, A['top_x'][0], A['top_x'][1], A['top_y'], n, hs, downward=True)
    n2 = A['bot_n']
    hs2 = [1.6 + 17.0*spectrum[(i*len(spectrum))//n2 % len(spectrum)] for i in range(n2)]
    _blocks(d, q, A['bot_x'][0], A['bot_x'][1], A['bot_y'], n2, hs2, downward=False)
    return im


def render_intro_logo(q, alpha=1.0, logo_path=None, width=330):
    """黑底 + PPSE 标志（可带透明度）。"""
    im = Image.new('RGB', (int(round(DW*q)), int(round(DH*q))), (0, 0, 0))
    p = logo_path or LOGO
    if not os.path.exists(p):
        return im
    lg = Image.open(p).convert('RGBA')
    bb = lg.split()[-1].getbbox()
    if bb:
        lg = lg.crop(bb)
    k = (width*q)/lg.width
    lg = lg.resize((max(1, int(width*q)), max(1, int(lg.height*k))), Image.LANCZOS)
    if alpha < 1:
        lg.putalpha(lg.split()[-1].point(lambda v: int(v*alpha)))
    im.paste(lg, (int(round(DW/2*q - lg.width/2)), int(round(392*q - lg.height/2))), lg)
    return im
