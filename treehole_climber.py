#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""北大树洞指定洞号爬取脚本.

用法:
    python treehole_climber.py 12345 [23456 ...] [选项]

输出 (保存到 --output 目录):
    <洞号>.md   可读 Markdown
    <洞号>.json 接口原始字段
    <洞号>.png  结果长图 (默认生成, 需要 Pillow; --no-long-image 可关闭)
    images/     含图树洞的图片 (默认下载并嵌入长图; --no-images 可关闭)

凭证(优先级从高到低: 命令行参数 > 环境变量 > config.json):
    --token  / PKU_TOKEN   浏览器 Cookie 中的 pku_token 值
    --uuid   / PKU_UUID    浏览器 localStorage 中的 pku-uuid 值
    --cookie / PKU_COOKIE  完整 Cookie 字符串(可选, 需要携带 XSRF-TOKEN 时使用)

除长图功能需要 Pillow 外, 仅使用 Python 标准库, 无其他第三方依赖.

Made by Ryokuri
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib import error, parse, request

# Windows 下管道/重定向时 Python 默认按本地编码(如 gbk)输出, 统一切到 UTF-8 避免中文乱码
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

API_BASE = "https://treehole.pku.edu.cn/api"
WEB_REFERER = "https://treehole.pku.edu.cn/web/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
UUID_PREFIX = "Web_PKUHOLE_2.0.0_WEB_UUID_"
COMMENT_PAGE_SIZE = 15
COMMENT_MAX_PAGES = 200

# 树洞接口返回这些 code 时, 表示账号需要在浏览器中完成人工验证
VERIFY_CODES = {
    40002: "需要完成人机验证",
    40099: "需要完成滑块验证",
    40088: "需要完成账号验证",
    40008: "需要完成账号验证",
    40009: "需要完成滑块验证",
    40010: "需要同意服务协议",
    40077: "需要完成短信验证",
}

AUTH_HINT = (
    "请用浏览器打开 https://treehole.pku.edu.cn/web/ 登录后重新获取凭证:\n"
    "  1) 开发者工具 -> Application(应用) -> Cookies -> https://treehole.pku.edu.cn\n"
    "     复制 pku_token 的值, 填到 --token 或 config.json 的 token\n"
    "  2) 开发者工具 -> Application -> Local Storage -> https://treehole.pku.edu.cn\n"
    "     复制 pku-uuid 的完整值(形如 Web_PKUHOLE_2.0.0_WEB_UUID_xxxx), 填到 --uuid\n"
    "提示: pku_token 有效期约 2 天, 过期后重登再复制即可."
)


class AuthError(Exception):
    """登录凭证缺失、无效或已过期."""


class ApiError(Exception):
    """接口返回错误或请求失败."""


def fmt_time(ts) -> str:
    if not ts:
        return "未知时间"
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return str(ts)


def parse_pid(value: str) -> int:
    """从 '123', '#123' 或洞链接中提取洞号."""
    s = str(value).strip()
    m = re.search(r"hole[/#=]+(\d+)", s) or re.search(r"(\d+)\s*$", s)
    if m:
        return int(m.group(1))
    raise ValueError(f"无法识别洞号: {value!r}")


def token_from_cookie(cookie: str) -> str | None:
    if not cookie:
        return None
    m = re.search(r"(?:^|;\s*)pku_token=([^;]+)", cookie)
    return parse.unquote(m.group(1)) if m else None


def xsrf_from_cookie(cookie: str) -> str | None:
    if not cookie:
        return None
    m = re.search(r"(?:^|;\s*)XSRF-TOKEN=([^;]+)", cookie)
    return parse.unquote(m.group(1)) if m else None


class TreeholeClient:
    def __init__(self, token: str, uuid_value: str, cookie: str | None = None,
                 timeout: float = 20.0, delay: float = 1.0, retries: int = 3):
        self.timeout = timeout
        self.delay = delay
        self.retries = retries

        if not cookie:
            cookie = f"pku_token={token}"
        elif "pku_token=" not in cookie:
            cookie = f"{cookie}; pku_token={token}"

        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Authorization": f"Bearer {token}",
            "Uuid": uuid_value,
            "Cookie": cookie,
            "Origin": "https://treehole.pku.edu.cn",
            "Referer": WEB_REFERER,
            "User-Agent": USER_AGENT,
        }
        xsrf = xsrf_from_cookie(cookie)
        if xsrf:
            self.headers["X-XSRF-TOKEN"] = xsrf

    def _sleep(self):
        if self.delay > 0:
            time.sleep(self.delay)

    def _open(self, url: str):
        req = request.Request(url, headers=self.headers, method="GET")
        try:
            return request.urlopen(req, timeout=self.timeout)
        except error.HTTPError as e:
            if e.code == 401:
                raise AuthError(f"登录凭证无效或已过期 (HTTP 401).\n{AUTH_HINT}") from None
            raise

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        url = f"{API_BASE}{path}"
        if params:
            url += "?" + parse.urlencode(params)

        last_err: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                with self._open(url) as resp:
                    body = resp.read()
                break
            except AuthError:
                raise
            except error.HTTPError as e:
                detail = e.reason or ""
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    last_err = ApiError(f"HTTP {e.code} {detail}")
                    time.sleep(min(2 ** attempt, 10))
                    continue
                if e.code == 403:
                    raise ApiError(
                        "HTTP 403 请求被拒绝, 可能触发风控或需要人工验证.\n"
                        "请先在浏览器打开树洞完成验证, 并确认 Uuid 与浏览器一致."
                    ) from None
                raise ApiError(f"请求失败: HTTP {e.code} {detail} ({url})") from None
            except (error.URLError, TimeoutError, OSError) as e:
                last_err = e
                if attempt < self.retries:
                    time.sleep(min(2 ** attempt, 10))
                    continue
                raise ApiError(
                    f"网络请求失败: {e}\n"
                    "请确认本机可访问 treehole.pku.edu.cn (需要校园网或北大 VPN)."
                ) from None
            finally:
                self._sleep()

        if last_err is not None:
            raise ApiError(f"请求失败, 已重试 {self.retries} 次: {last_err}")

        text = body.decode("utf-8", errors="replace")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            if "Unauthorized" in text or "login" in text.lower():
                raise AuthError(f"登录凭证无效或已过期.\n{AUTH_HINT}") from None
            snippet = " ".join(text.split())[:120]
            raise ApiError(f"接口返回了非 JSON 内容: {snippet!r} ({url})") from None

        if not isinstance(data, dict):
            raise ApiError(f"接口返回格式异常 ({url}): {text[:120]!r}")

        code = data.get("code")
        try:
            code_int = int(code) if code is not None else None
        except (TypeError, ValueError):
            code_int = None

        if code_int in VERIFY_CODES:
            raise ApiError(
                f"接口要求人工验证: {VERIFY_CODES[code_int]} (code={code_int}).\n"
                "请先在浏览器打开 https://treehole.pku.edu.cn/web/ 完成验证, "
                "并确保 --uuid 与浏览器 localStorage 的 pku-uuid 一致, 然后重试."
            )

        if data.get("success") is False:
            msg = data.get("message") or data.get("msg") or data.get("error") or ""
            raise ApiError(f"接口返回失败: code={code} {msg}".strip())

        return data

    def get_hole(self, pid: int) -> dict | None:
        """获取单个树洞详情; 不存在/已删除时返回 None."""
        data = self._get_json("/pku_hole", {"pid": pid})
        items = (data.get("data") or {}).get("data") or []
        if items:
            return items[0]

        # 回退: 另一条单洞接口
        try:
            data2 = self._get_json(f"/pku/{pid}")
        except ApiError:
            return None
        hole = data2.get("data")
        if isinstance(hole, list):
            hole = hole[0] if hole else None
        return hole or None

    def get_comments(self, pid: int) -> list[dict]:
        """翻页获取某个树洞的全部评论, 按时间升序排列."""
        comments: list[dict] = []
        seen: set = set()
        page = 1
        while page <= COMMENT_MAX_PAGES:
            data = self._get_json(
                f"/pku_comment_v3/{pid}",
                {"page": page, "limit": COMMENT_PAGE_SIZE, "sort": "asc"},
            )
            payload = data.get("data") or {}
            items = payload.get("data") or []
            if not items:
                break
            for c in items:
                cid = c.get("cid")
                if cid in seen:
                    continue
                seen.add(cid)
                comments.append(c)

            try:
                last_page = int(payload.get("last_page") or 1)
            except (TypeError, ValueError):
                last_page = 1
            if page >= last_page:
                break
            page += 1

        comments.sort(key=lambda c: (c.get("timestamp") or 0, c.get("cid") or 0))
        return comments

    def save_image(self, pid: int, images_dir: Path) -> tuple[Path | None, str | None]:
        """下载树洞图片; 返回 (保存路径, 失败说明)."""
        url = f"{API_BASE}/pku_image/{pid}"
        try:
            with self._open(url) as resp:
                ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                body = resp.read()
        except error.HTTPError as e:
            return None, f"HTTP {e.code}"
        finally:
            self._sleep()

        if not body or len(body) <= 128 or not ctype.startswith("image/"):
            return None, "图片不存在或已被删除"
        ext = {
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/png": ".png",
            "image/gif": ".gif",
            "image/webp": ".webp",
        }.get(ctype, ".jpg")
        images_dir.mkdir(parents=True, exist_ok=True)
        path = images_dir / f"{pid}{ext}"
        path.write_bytes(body)
        return path, None


def render_markdown(hole: dict, comments: list[dict], include_comments: bool = True) -> str:
    pid = hole.get("pid")
    lines: list[str] = [f"# 树洞 #{pid}", ""]
    lines.append(f"- 发布时间：{fmt_time(hole.get('timestamp'))}")
    lines.append(f"- 关注：{hole.get('likenum', 0)} ｜ 回复：{hole.get('reply', 0)}")
    label_name = (hole.get("label_info") or {}).get("tag_name") or hole.get("tag")
    if label_name:
        lines.append(f"- 标签：{label_name}")
    if hole.get("type") == "image":
        lines.append("- 类型：图片")
    lines += ["", "---", ""]

    text = (hole.get("text") or "").strip()
    lines.append(text if text else "（无正文）")
    if hole.get("type") == "image":
        lines += [
            "",
            f"> [含图片，默认下载到 images/ 并嵌入长图；也可直接访问 {API_BASE}/pku_image/{pid}]",
        ]

    if include_comments:
        lines += ["", f"## 评论（{len(comments)}）", ""]
        if not comments:
            lines.append("（暂无评论）")
        for i, c in enumerate(comments, 1):
            who = c.get("name") or "匿名"
            lz = "（洞主）" if c.get("islz") else ""
            lines.append(
                f"### {i}. {who}{lz} · {fmt_time(c.get('timestamp'))} · cid={c.get('cid')}"
            )
            quote = c.get("quote") or {}
            if quote:
                qname = quote.get("name_tag") or quote.get("name") or "某人"
                qtext = (quote.get("text") or "").strip()
                if qtext:
                    lines.append(f"> 回复 {qname}：{qtext}")
                else:
                    lines.append(f"> 回复 {qname}")
            ctext = (c.get("text") or "").strip()
            lines.append(ctext if ctext else "（空）")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------- 长图渲染 ----------

LONG_IMAGE_WIDTH = 750
LONG_IMAGE_MAX_HEIGHT = 30000
LONG_IMAGE_MAX_COMMENTS = 200
LONG_IMAGE_IMAGE_MAX_HEIGHT = 6000


def _is_emoji_base(ch: str) -> bool:
    o = ord(ch)
    return (
        0x1F000 <= o <= 0x1FAFF
        or 0x2600 <= o <= 0x27BF
        or 0x2B00 <= o <= 0x2BFF
        or 0x2300 <= o <= 0x23FF
    )


def _split_emoji_clusters(text: str) -> list[tuple[str, str]]:
    """按 emoji(含 ZWJ 组合) 与普通字符切分, 返回 [(kind, chunk), ...]."""
    clusters: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        o = ord(ch)
        if o in (0xFE0F, 0x200D):
            i += 1
            continue
        if _is_emoji_base(ch):
            j = i + 1
            while j < n:
                cj = ord(text[j])
                if cj in (0xFE0F, 0x20E3):
                    j += 1
                elif cj == 0x200D and j + 1 < n:
                    j += 2
                else:
                    break
            clusters.append(("emoji", text[i:j]))
            i = j
        else:
            clusters.append(("text", ch))
            i += 1
    return clusters


def _find_system_fonts() -> tuple[str, str, str | None] | None:
    """查找 (常规, 粗体, emoji) 字体文件, 找不到返回 None."""
    win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    groups = [
        (win / "msyh.ttc", win / "msyhbd.ttc", win / "seguiemj.ttf"),
        (win / "Deng.ttf", win / "Dengb.ttf", win / "seguiemj.ttf"),
        (win / "simhei.ttf", win / "simhei.ttf", win / "seguiemj.ttf"),
        (win / "simsun.ttc", win / "simsun.ttc", win / "seguiemj.ttf"),
        (
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/System/Library/Fonts/PingFang.ttc"),
            Path("/System/Library/Fonts/Apple Color Emoji.ttc"),
        ),
        (
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            None,
        ),
        (
            Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc"),
            Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"),
        ),
        (
            Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
            Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
            None,
        ),
    ]
    for regular, bold, emoji in groups:
        if Path(regular).is_file():
            bold_path = str(bold) if Path(bold).is_file() else str(regular)
            emoji_path = str(emoji) if emoji and Path(emoji).is_file() else None
            return str(regular), bold_path, emoji_path
    return None


class _LongImageEngine:
    """长图文字排版: 逐块测量宽度、自动换行、emoji 字体回退."""

    def __init__(self, fonts: tuple[str, str, str | None]):
        from PIL import ImageFont

        self._ImageFont = ImageFont
        self._paths = fonts
        self._fonts: dict[tuple[int, bool], object] = {}
        self._emoji_fonts: dict[int, object | None] = {}
        self._clusters_cache: dict[str, list[tuple[str, str]]] = {}

    def font(self, size: int, bold: bool = False):
        key = (int(size), bool(bold))
        f = self._fonts.get(key)
        if f is None:
            path = self._paths[1] if bold else self._paths[0]
            f = self._ImageFont.truetype(path, key[0])
            self._fonts[key] = f
        return f

    def emoji_font(self, size: int):
        path = self._paths[2]
        if not path:
            return None
        key = int(size)
        if key not in self._emoji_fonts:
            try:
                self._emoji_fonts[key] = self._ImageFont.truetype(path, key)
            except OSError:
                self._emoji_fonts[key] = None
        return self._emoji_fonts[key]

    def line_height(self, size: int, bold: bool = False) -> int:
        ascent, descent = self.font(size, bold).getmetrics()
        return int(round((ascent + descent) * 1.32))

    def wrap(self, text: str, size: int, bold: bool, max_width: float):
        """返回行列表, 每行是 [(kind, chunk, width), ...]."""
        font = self.font(size, bold)
        ef = self.emoji_font(size)
        lines: list[list[tuple[str, str, float]]] = []
        for para in str(text or "").replace("\r", "").split("\n"):
            if not para.strip():
                lines.append([])
                continue
            cur: list[tuple[str, str, float]] = []
            cur_w = 0.0
            for kind, chunk in self._clusters(para):
                if kind == "emoji" and ef is not None:
                    w = ef.getlength(chunk)
                else:
                    w = font.getlength(chunk)
                if cur and cur_w + w > max_width:
                    lines.append(cur)
                    cur, cur_w = [], 0.0
                    if not chunk.strip():
                        continue
                cur.append((kind, chunk, w))
                cur_w += w
            lines.append(cur)
        return lines

    def draw_line(self, draw, x: float, baseline_y: float, line, size: int, bold: bool, fill) -> None:
        font = self.font(size, bold)
        ef = self.emoji_font(size)
        cx = x
        buf = ""
        buf_x = x
        for kind, chunk, w in line:
            if kind == "emoji" and ef is not None:
                if buf:
                    draw.text((buf_x, baseline_y), buf, font=font, fill=fill, anchor="ls")
                    buf = ""
                draw.text((cx, baseline_y), chunk, font=ef, embedded_color=True, anchor="ls")
            else:
                if not buf:
                    buf_x = cx
                buf += chunk
            cx += w
        if buf:
            draw.text((buf_x, baseline_y), buf, font=font, fill=fill, anchor="ls")

    def _clusters(self, text: str) -> list[tuple[str, str]]:
        res = self._clusters_cache.get(text)
        if res is None:
            res = _split_emoji_clusters(text)
            self._clusters_cache[text] = res
        return res


def _hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    h = h % 360
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    if h < 60:
        r, g, b = c, x, 0.0
    elif h < 120:
        r, g, b = x, c, 0.0
    elif h < 180:
        r, g, b = 0.0, c, x
    elif h < 240:
        r, g, b = 0.0, x, c
    elif h < 300:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    return tuple(int(round((v + m) * 255)) for v in (r, g, b))  # type: ignore[return-value]


def _commenter_colors(index: int) -> dict[str, tuple[int, int, int]]:
    """按回复者首次出现顺序生成固定配色; 黄金角步进使相邻回复者色相差异明显."""
    hue = (index * 137.508 + 205) % 360
    return {
        "name": _hsl_to_rgb(hue, 0.62, 0.34),
        "border": _hsl_to_rgb(hue, 0.52, 0.64),
        "fill": _hsl_to_rgb(hue, 0.72, 0.955),
        "quote": _hsl_to_rgb(hue, 0.50, 0.90),
    }


def _load_embed_image(path):
    """读取待嵌入长图的图片, 统一转为白底 RGB."""
    from PIL import Image

    with Image.open(path) as im:
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.getchannel("A"))
            return bg
        return im.convert("RGB")


def render_long_image(hole: dict, comments: list[dict], out_path: Path,
                      include_comments: bool = True,
                      image_path: Path | None = None,
                      image_note: str | None = None) -> Path:
    """把树洞正文与评论渲染为一张竖版长图 PNG (需要 Pillow).

    评论内容按回复者用不同颜色的圆角方框框出; image_path 存在时把图片嵌入正文下方.
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError as e:
        raise RuntimeError("未安装 Pillow, 无法生成结果长图 (pip install pillow)") from e

    fonts = _find_system_fonts()
    if not fonts:
        raise RuntimeError("未找到可用的中文字体, 无法生成结果长图 (macOS/Linux 可安装 Noto Sans CJK)")
    engine = _LongImageEngine(fonts)

    W = LONG_IMAGE_WIDTH
    MARGIN = 24
    PAD = 30
    CARD_X0, CARD_X1 = MARGIN, W - MARGIN
    INNER_X = CARD_X0 + PAD
    INNER_W = CARD_X1 - CARD_X0 - 2 * PAD

    PAGE_BG = (243, 244, 246)
    CARD_BG = (255, 255, 255)
    BORDER = (229, 230, 235)
    TEXT = (31, 35, 41)
    MUTED = (134, 144, 156)
    ACCENT = (47, 107, 255)
    ACCENT_BG = (232, 240, 255)
    LZ_FG = (22, 163, 74)
    LZ_BG = (231, 247, 237)
    DIVIDER = (238, 239, 242)

    ops: list = []
    pastes: list = []

    def add_rect(x0, y0, x1, y1, radius=0, fill=None, outline=None, width=1):
        if radius:
            ops.append(lambda d: d.rounded_rectangle(
                [x0, y0, x1, y1], radius=radius, fill=fill, outline=outline, width=width))
        else:
            ops.append(lambda d: d.rectangle([x0, y0, x1, y1], fill=fill, outline=outline))

    def add_lines(lines, x, y_top, size, bold, fill, lh=None, width_box=None, align="left"):
        lh = lh or engine.line_height(size, bold)
        ascent, _ = engine.font(size, bold).getmetrics()
        box = width_box or INNER_W
        for line in lines:
            lw = sum(w for _, _, w in line)
            if align == "center":
                lx = x + (box - lw) / 2
            elif align == "right":
                lx = x + box - lw
            else:
                lx = x
            lx = round(lx)
            by = round(y_top + ascent)
            ops.append(lambda d, lx=lx, by=by, line=line, size=size, bold=bold, fill=fill:
                       engine.draw_line(d, lx, by, line, size, bold, fill))
            y_top += lh
        return y_top

    def add_pill(x, y, text, size, fg, bg, padx=10, pady=4, radius=8, bold=True):
        font = engine.font(size, bold)
        ascent, descent = font.getmetrics()
        w = round(font.getlength(text) + 2 * padx)
        h = round(size * 1.25 + 2 * pady)
        add_rect(x, y, x + w, y + h, radius=radius, fill=bg)
        baseline = y + (h + ascent - descent) / 2
        ops.append(lambda d, x=x, baseline=baseline, text=text, size=size, bold=bold, fg=fg, padx=padx:
                   d.text((x + padx, baseline), text, font=engine.font(size, bold), fill=fg, anchor="ls"))
        return x + w, h

    y = MARGIN + PAD

    # 标题行: 左侧洞号, 右侧品牌
    tsize = 40
    t_lines = engine.wrap(f"#{hole.get('pid')}", tsize, True, INNER_W - 220)
    t_lh = engine.line_height(tsize, True)
    t_baseline = round(y + engine.font(tsize, True).getmetrics()[0])
    ops.append(lambda d: engine.draw_line(d, INNER_X, t_baseline, t_lines[0], tsize, True, TEXT))

    bsize = 19
    b_line = engine.wrap("北大树洞 · treehole.pku.edu.cn", bsize, False, INNER_W)[0]
    b_w = sum(w for _, _, w in b_line)
    ops.append(lambda d: engine.draw_line(
        d, round(INNER_X + INNER_W - b_w), t_baseline, b_line, bsize, False, MUTED))
    y += t_lh + 2

    # 元信息
    meta = (
        f"{fmt_time(hole.get('timestamp'))} ｜ 关注 {hole.get('likenum', 0)}"
        f" ｜ 回复 {hole.get('reply', 0)}"
    )
    y = add_lines(engine.wrap(meta, 21, False, INNER_W), INNER_X, y, 21, False, MUTED)
    y += 8

    label_name = (hole.get("label_info") or {}).get("tag_name") or hole.get("tag")
    if label_name:
        _, ph = add_pill(INNER_X, y, str(label_name), 19, ACCENT, ACCENT_BG, padx=12, pady=5)
        y += ph + 12

    add_rect(INNER_X, y, INNER_X + INNER_W, y + 1, fill=BORDER)
    y += 1 + 20

    # 正文
    body = (hole.get("text") or "").strip() or "（无正文）"
    y = add_lines(engine.wrap(body, 28, False, INNER_W), INNER_X, y, 28, False, TEXT)

    # 图片: 有本地文件则嵌入, 否则显示说明
    embed_err = None
    if image_path is not None:
        try:
            src = _load_embed_image(image_path)
        except Exception as e:
            embed_err = f"（含图片，但嵌入长图失败：{e}）"
        else:
            iw, ih = src.size
            scale = min(INNER_W / iw, LONG_IMAGE_IMAGE_MAX_HEIGHT / ih, 2.0)
            nw, nh = max(1, round(iw * scale)), max(1, round(ih * scale))
            emb = src.resize((nw, nh), Image.LANCZOS) if (nw, nh) != (iw, ih) else src
            mask = Image.new("L", (nw, nh), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, nw - 1, nh - 1], radius=14, fill=255)
            pastes.append((round(INNER_X + (INNER_W - nw) / 2), round(y + 8), emb, mask))
            y += nh + 14
    if hole.get("type") == "image" and embed_err:
        y += 6
        y = add_lines(engine.wrap(embed_err, 21, False, INNER_W), INNER_X, y, 21, False, MUTED)
    elif hole.get("type") == "image" and image_path is None:
        y += 6
        note = image_note or "（含图片，未下载到本地，未嵌入长图）"
        y = add_lines(engine.wrap(note, 21, False, INNER_W), INNER_X, y, 21, False, MUTED)
    y += 16
    add_rect(INNER_X, y, INNER_X + INNER_W, y + 1, fill=DIVIDER)
    y += 22

    # 评论
    if include_comments:
        hsize = 25
        h_lh = engine.line_height(hsize, True)
        h_baseline = round(y + engine.font(hsize, True).getmetrics()[0])
        h_line = engine.wrap(f"评论 {len(comments)}", hsize, True, INNER_W)[0]
        ops.append(lambda d: engine.draw_line(d, INNER_X, h_baseline, h_line, hsize, True, TEXT))
        y += h_lh + 10

        if not comments:
            y = add_lines(engine.wrap("（暂无评论）", 24, False, INNER_W), INNER_X, y, 24, False, MUTED)
            y += 8

        commenter_colors: dict[str, dict[str, tuple[int, int, int]]] = {}

        def colors_for(name: str):
            key = name.strip() or "匿名"
            cs = commenter_colors.get(key)
            if cs is None:
                cs = _commenter_colors(len(commenter_colors))
                commenter_colors[key] = cs
            return cs

        shown = 0
        for idx, c in enumerate(comments[:LONG_IMAGE_MAX_COMMENTS], 1):
            if y > LONG_IMAGE_MAX_HEIGHT - 600:
                break
            shown = idx

            cname = (c.get("name") or "匿名").strip() or "匿名"
            colors = colors_for(cname)

            nsize = 24
            n_line = engine.wrap(cname, nsize, True, INNER_W - 240)[0]
            n_w = sum(w for _, _, w in n_line)
            n_baseline = round(y + engine.font(nsize, True).getmetrics()[0])
            n_lh = engine.line_height(nsize, True)
            ops.append(lambda d, line=n_line, by=n_baseline, fill=colors["name"]:
                       engine.draw_line(d, INNER_X, by, line, nsize, True, fill))

            if c.get("islz"):
                add_pill(INNER_X + n_w + 8, y - 1, "洞主", 17, LZ_FG, LZ_BG, padx=8, pady=3, radius=7)

            cmeta = f"{fmt_time(c.get('timestamp'))} · cid={c.get('cid')}"
            cmsize = 18
            cm_line = engine.wrap(cmeta, cmsize, False, INNER_W)[0]
            cm_w = sum(w for _, _, w in cm_line)
            ops.append(lambda d, line=cm_line, by=n_baseline:
                       engine.draw_line(d, round(INNER_X + INNER_W - cm_w), by, line, cmsize, False, MUTED))
            y += n_lh + 6

            # 回复内容: 用该回复者的专属颜色画圆角方框
            BOX_PAD_Y = 12
            inner_x = INNER_X + 14
            inner_w = INNER_W - 28

            csize = 25
            ctext = (c.get("text") or "").strip() or "（空）"
            t_lines = engine.wrap(ctext, csize, False, inner_w)
            t_lh = engine.line_height(csize, False)

            quote = c.get("quote") or {}
            q_lines = None
            if quote:
                qname = quote.get("name_tag") or quote.get("name") or "某人"
                qtext = (quote.get("text") or "").strip()
                qstr = f"回复 {qname}：{qtext}" if qtext else f"回复 {qname}"
                qsize = 21
                q_lines = engine.wrap(qstr, qsize, False, inner_w - 24)
                q_lh = engine.line_height(qsize, False)
                q_box_h = len(q_lines) * q_lh + 16

            inner_h = (q_box_h + 10 if q_lines else 0) + len(t_lines) * t_lh
            box_top = y
            box_h = BOX_PAD_Y * 2 + inner_h
            add_rect(INNER_X, box_top, INNER_X + INNER_W, box_top + box_h, radius=14,
                     fill=colors["fill"], outline=colors["border"], width=2)
            cy = box_top + BOX_PAD_Y
            if q_lines:
                add_rect(inner_x, cy, inner_x + inner_w, cy + q_box_h, radius=10, fill=colors["quote"])
                add_lines(q_lines, inner_x + 12, cy + 8, qsize, False, MUTED, lh=q_lh,
                          width_box=inner_w - 24)
                cy += q_box_h + 10
            add_lines(t_lines, inner_x, cy, csize, False, TEXT, lh=t_lh, width_box=inner_w)
            y = box_top + box_h + 14

            if idx < len(comments):
                add_rect(INNER_X, y, INNER_X + INNER_W, y + 1, fill=DIVIDER)
                y += 16

        if shown < len(comments):
            note = f"（评论较多，长图仅展示前 {shown} 条，完整内容见同名 .md / .json 文件）"
            y += 4
            y = add_lines(engine.wrap(note, 21, False, INNER_W), INNER_X, y, 21, False, MUTED)
        y += 12

    # 页脚
    footer = (
        f"由 treehole_climber 生成 · 抓取时间 {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        " · 内容来自北大树洞"
    )
    y = add_lines(engine.wrap(footer, 18, False, INNER_W), INNER_X, y, 18, False, MUTED, align="center")

    card_bottom = round(y + PAD)
    H = card_bottom + MARGIN
    ops.insert(0, lambda d: d.rounded_rectangle(
        [CARD_X0, MARGIN, CARD_X1, card_bottom], radius=16, fill=CARD_BG, outline=BORDER, width=1))

    img = Image.new("RGB", (W, H), PAGE_BG)
    draw = ImageDraw.Draw(img)
    for op in ops:
        op(draw)
    for px, py, emb, mask in pastes:
        img.paste(emb, (px, py), mask)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def load_config() -> dict:
    for candidate in (Path.cwd() / "config.json", Path(__file__).resolve().parent / "config.json"):
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError) as e:
                print(f"[警告] 读取配置文件 {candidate} 失败: {e}", file=sys.stderr)
            return {}
    return {}


def resolve_credentials(args, config: dict) -> tuple[str | None, str | None, str | None]:
    token = args.token or os.getenv("PKU_TOKEN") or config.get("token")
    uuid_value = args.uuid or os.getenv("PKU_UUID") or config.get("uuid")
    cookie = args.cookie or os.getenv("PKU_COOKIE") or config.get("cookie")
    return token, uuid_value, cookie


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="爬取北大树洞指定洞号的内容与评论",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python treehole_climber.py 12345\n"
            "  python treehole_climber.py 12345 23456 '#23457'\n"
            "  python treehole_climber.py 12345 -o dump\n"
            "  python treehole_climber.py 12345 --no-comments --no-long-image --no-images --quiet\n"
            "  python treehole_climber.py --check\n"
        ),
    )
    parser.add_argument("hole_ids", nargs="*", help="洞号, 可多个; 支持 123 / #123 / 洞链接")
    parser.add_argument("--token", help="pku_token Cookie 的值 (或环境变量 PKU_TOKEN)")
    parser.add_argument("--uuid", help="pku-uuid localStorage 的值 (或环境变量 PKU_UUID)")
    parser.add_argument("--cookie", help="完整 Cookie 字符串 (或环境变量 PKU_COOKIE)")
    parser.add_argument("-o", "--output", default="output", help="输出目录 (默认 ./output)")
    parser.add_argument("--no-comments", action="store_true", help="不抓取评论")
    parser.add_argument("--no-long-image", action="store_true",
                        help="不生成结果长图 PNG (默认生成 <洞号>.png, 需要 Pillow)")
    parser.add_argument("--no-images", action="store_true",
                        help="不下载含图树洞的图片, 也不把图片嵌入长图 (默认下载并嵌入)")
    parser.add_argument("--delay", type=float, default=1.0, help="每次请求的间隔秒数 (默认 1.0)")
    parser.add_argument("--timeout", type=float, default=20.0, help="单次请求超时秒数 (默认 20)")
    parser.add_argument("--retries", type=int, default=3, help="网络异常/5xx 的重试次数 (默认 3)")
    parser.add_argument("--check", action="store_true", help="仅检查登录凭证是否有效")
    parser.add_argument("--quiet", action="store_true", help="不在终端打印 Markdown 正文")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.hole_ids and not args.check:
        parser.print_help()
        return 2

    config = load_config()
    token, uuid_value, cookie = resolve_credentials(args, config)
    token = (token or "").strip().strip('"')
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    uuid_value = (uuid_value or "").strip().strip('"')
    cookie = (cookie or "").strip().strip('"') or None
    if not token and cookie:
        token = token_from_cookie(cookie)

    if not token:
        print(f"错误: 未找到登录凭证 pku_token.\n{AUTH_HINT}", file=sys.stderr)
        return 2

    if not uuid_value:
        uuid_value = UUID_PREFIX + uuid.uuid4().hex
        print(
            "[提示] 未提供 Uuid, 已生成随机设备标识.\n"
            f"       {uuid_value}\n"
            "       若接口返回 401, 请改用浏览器 localStorage 中的 pku-uuid (需与登录时一致).",
            file=sys.stderr,
        )

    client = TreeholeClient(
        token=token,
        uuid_value=uuid_value,
        cookie=cookie,
        timeout=args.timeout,
        delay=args.delay,
        retries=args.retries,
    )

    if args.check:
        try:
            client._get_json("/pku_hole", {"page": 1, "limit": 1})
            print("凭证有效, 接口可以正常访问.")
            return 0
        except AuthError as e:
            print(f"凭证无效: {e}", file=sys.stderr)
            return 1
        except ApiError as e:
            print(f"凭证检查失败: {e}", file=sys.stderr)
            return 1

    pids: list[int] = []
    for raw in args.hole_ids:
        try:
            pid = parse_pid(raw)
        except ValueError as e:
            print(f"[警告] {e}, 已跳过.", file=sys.stderr)
            continue
        if pid not in pids:
            pids.append(pid)
    if not pids:
        print("错误: 没有可用的洞号.", file=sys.stderr)
        return 2

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = 0

    for pid in pids:
        try:
            hole = client.get_hole(pid)
            if not hole:
                print(f"[#{pid}] 洞不存在或已被删除.", file=sys.stderr)
                failed += 1
                continue

            comments = [] if args.no_comments else client.get_comments(pid)

            record = {
                "pid": pid,
                "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": WEB_REFERER,
                "hole": hole,
                "comments": comments,
                "comment_count": len(comments),
            }
            md_path = out_dir / f"{pid}.md"
            json_path = out_dir / f"{pid}.json"
            markdown = render_markdown(hole, comments, include_comments=not args.no_comments)
            md_path.write_text(markdown, encoding="utf-8")
            json_path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            if not args.quiet:
                print(markdown)

            summary = f"[#{pid}] 已保存 {md_path} 与 {json_path} (评论 {len(comments)} 条)"
            image_path = None
            image_note = None
            if hole.get("type") == "image":
                if args.no_images:
                    image_note = "（含图片，已用 --no-images 跳过下载与嵌入）"
                else:
                    image_path, err = client.save_image(pid, out_dir / "images")
                    if image_path:
                        summary += f", 图片 {image_path}"
                    else:
                        image_note = f"（含图片，下载失败：{err}）"
                        summary += f", 图片下载失败: {err}"
                        print(f"[#{pid}] 图片下载失败: {err}", file=sys.stderr)
            if not args.no_long_image:
                png_path = out_dir / f"{pid}.png"
                try:
                    render_long_image(hole, comments, png_path,
                                      include_comments=not args.no_comments,
                                      image_path=image_path, image_note=image_note)
                    summary += f", 长图 {png_path}"
                except RuntimeError as e:
                    print(f"[#{pid}] 长图生成失败: {e}", file=sys.stderr)
            print(summary, file=sys.stderr)
        except AuthError as e:
            print(f"错误: {e}", file=sys.stderr)
            return 1
        except ApiError as e:
            print(f"[#{pid}] 抓取失败: {e}", file=sys.stderr)
            failed += 1

    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已中断.", file=sys.stderr)
        sys.exit(130)
