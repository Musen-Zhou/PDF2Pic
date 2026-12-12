"""Standalone, offline PPTX media index. Original media stays outside the HTML."""

from __future__ import annotations

import base64
import hashlib
import io
from collections import Counter
from html import escape
from pathlib import Path
from threading import Event
from urllib.parse import quote

from PIL import Image, ImageOps

from .artwork import logo
from .core import AUDIO_EXTENSIONS, MEDIA_LABELS, VIDEO_EXTENSIONS, MediaRecord, _check_cancelled


CONTACT_SHEET_NAME = "素材索引.html"
_RASTER = {".bmp", ".gif", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
_LINKABLE = {"image": _RASTER, "audio": AUDIO_EXTENSIONS, "video": VIDEO_EXTENSIONS}


def _size(value: int) -> str:
    if value < 1024:
        return f"{value} B"
    amount = value / 1024
    for unit in ("KB", "MB", "GB"):
        if amount < 1024:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TB"


def _image_url(image: Image.Image, fmt: str) -> str:
    data = io.BytesIO()
    image.save(data, format=fmt, quality=80)
    return f"data:image/{fmt.lower()};base64," + base64.b64encode(data.getvalue()).decode("ascii")


def _thumbnail(path: Path) -> str:
    # Restrict decoders and bound memory. Never inline original bytes, metadata,
    # active SVG, or formats that can delegate rendering to external programs.
    try:
        with Image.open(path, formats=("PNG", "JPEG", "BMP", "GIF", "TIFF", "WEBP")) as image:
            if image.width * image.height > 40_000_000:
                return ""
            image.thumbnail((400, 280), Image.Resampling.LANCZOS)
            with ImageOps.exif_transpose(image).convert("RGBA") as rgba:
                with Image.new("RGB", rgba.size, "#EDF1F8") as rgb:
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                    return _image_url(rgb, "JPEG")
    except Exception:
        # Decoder-specific failures affect this preview only. Errors writing
        # the actual contact sheet still propagate to staged_output.
        return ""


def _media_link(folder: Path, item: MediaRecord) -> tuple[str, str]:
    name = Path(item.extracted_path)
    # Only links to known media in our own two-level output structure are valid.
    if (
        name.parent != Path(MEDIA_LABELS[item.media_type])
        or name.suffix.lower() not in _LINKABLE.get(item.media_type, ())
        or ":" in name.name or "\\" in name.name
    ):
        return "", ""
    path = folder / name
    if not path.is_file() or not path.resolve().is_relative_to(folder):
        return "", ""
    thumb = ""
    if item.media_type == "image":
        thumb = _thumbnail(path)
        if not thumb:
            return "", ""
    return "./" + quote(name.as_posix()), thumb


_GLYPHS = {
    "audio": "M3 12v1m4-6v11m5-15v19m5-15v11m4-7v3",
    "video": "M5 3.5 20 12 5 20.5Z",
    "image": "M3 3h18v18H3zM3 17l5-5 3 3 5-6 5 6M8 8h.1",
    "other": "M5 2h9l5 5v15H5zM14 2v6h5M9 13h6m-6 4h4",
}


def _card(folder: Path, item: MediaRecord) -> str:
    kind = item.media_type
    label = MEDIA_LABELS[kind]
    name = escape(Path(item.extracted_path).name)
    pages = ",".join(map(str, item.slide_numbers))
    reference = f"第 {pages.replace(',', '、')} 页" if pages else "未直接引用"
    group = escape(item.duplicate_group)
    badge = f'<span class="badge">{group}</span>' if group else ""
    ext = escape(item.extension.lstrip(".").upper())
    details = [ext or label, _size(item.byte_size)]
    if item.width and item.height:
        details.insert(1, f"{item.width} × {item.height} px")
    href, thumb = _media_link(folder, item)
    if thumb:
        visual = f'<img alt="" loading="lazy" src="{thumb}">'
    else:
        caption = label if href else f"{label} · 无预览"
        visual = (
            f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{_GLYPHS[kind]}"/></svg>'
            f'<span>{caption}</span>'
        )
    content = (
        f'<div class="visual">{visual}</div>'
        f'<div class="info"><strong><bdi>{name}</bdi></strong>'
        f'<div class="spec">{" · ".join(details)}</div>'
        f'<div class="ref"><span>{reference}</span>{badge}</div></div>'
    )
    if href:
        content = (
            f'<a href="{href}" target="_blank" rel="noopener noreferrer" '
            f'title="打开原文件 · {name}">{content}</a>'
        )
    return (
        f'<article data-type="{kind}" data-pages="{pages}" data-group="{group}">'
        f'{content}</article>\n'
    )


_STYLE = """
*{box-sizing:border-box}
:root{--blue:#315ef3;--sub:#586a86;--ink:#18243a}
body{margin:0;background:#f3f5fa;color:var(--ink);font:14px/1.55 "Segoe UI Variable","Microsoft YaHei UI",sans-serif}
main{width:min(1344px,92%);margin:0 auto;padding:30px 0 60px}
header,.brand,.filters,.actions,.ref,.heading,.types,.search{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.ref,.heading,.filters{justify-content:space-between}
.brand{font-size:17px;gap:10px}.brand span{color:var(--sub);font-size:14px;border-left:1px solid #c9d4e7;padding-left:12px}
a{color:inherit;text-decoration:none}
header a{color:#214acd;font-weight:600}header a:hover{text-decoration:underline}
.heading{margin:32px 0 22px;align-items:baseline}
h1{font-size:clamp(22px,3vw,32px);letter-spacing:-.02em;line-height:1.27;margin:0;overflow-wrap:anywhere}
.summary,.spec,output,footer{color:var(--sub)}
.filters{margin:0 0 16px}.types,.actions{gap:6px}
input,button{font:inherit;color:inherit;accent-color:var(--blue)}
button,.search,input[type=number]{border:0;border-radius:10px;padding:8px 14px;background:white;box-shadow:0 2px 5px #243d6b09}
button{cursor:pointer;transition:background .15s,color .15s}
button:hover{background:#e5edff}button[aria-pressed=true]{background:var(--blue);color:white}
button span{margin-left:6px;font-variant-numeric:tabular-nums}
input[type=search]{border:0;width:178px;padding:0;outline:0}
input[type=number]{width:90px}
.search{gap:8px;color:var(--sub);flex-wrap:nowrap}.search svg{width:17px;height:17px;flex:none}
.actions label{cursor:pointer;white-space:nowrap}
.actions input[type=checkbox]{vertical-align:-2px;width:15px;height:15px}
.search:focus-within,:focus-visible{outline:3px solid #819ff5;outline-offset:2px}
.search input:focus-visible{outline:0}
output{display:block;margin-bottom:14px;font-size:13px}
section{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,246px),1fr));gap:18px}
article{min-width:0;background:white;border-radius:17px;box-shadow:0 3px 14px #263d730b;transition:box-shadow .2s}
article a{display:block;border-radius:inherit;height:100%}
article:has(a:hover){box-shadow:0 5px 22px #1d4baf23}
article a:hover strong{color:var(--blue)}
.visual{margin:0 9px;position:relative;top:9px;border-radius:11px;aspect-ratio:1.65;background:#edf1f8;color:#536984;
  display:flex;flex-direction:column;justify-content:center;align-items:center;gap:10px;overflow:hidden}
.visual img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}
svg{width:34px;height:34px;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;fill:none}
[data-type=audio] .visual{background:#e4f5f0;color:#14715d}
[data-type=video] .visual{background:#edeaff;color:#5743b2}
.info{padding:22px 16px 15px;overflow-wrap:anywhere}
strong{display:flex;align-items:baseline;gap:6px;font-size:15px;font-weight:600}
article a strong:after{content:"↗";font-size:13px;color:var(--blue)}
.spec{margin:3px 0 12px;font-size:12px;font-variant-numeric:tabular-nums}
.ref{font-size:13px;gap:6px;min-height:23px;color:#38537e}
.badge{font-size:11px;font-weight:600;border-radius:6px;color:#864309;background:#fff0d8;padding:3px 8px}
#empty{text-align:center;padding:50px 0}footer{margin-top:28px;font-size:12px}
[hidden]{display:none!important}
@media(max-width:620px){.actions{width:100%}.search{flex:1}.search input[type=search]{width:100%;min-width:108px;font-size:13px}
  .heading{margin:24px 0 16px}main{padding-top:18px}button{padding:7px 10px}.brand{font-size:15px}}
@media(max-width:385px){.search{flex-basis:100%}}
@media print{.filters,header a,footer,#empty{display:none}article{break-inside:avoid}main{width:100%;padding:0}
  section{grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}}
"""

_SCRIPT = """
const $ = id => document.getElementById(id);
const cards = Array.from(document.querySelectorAll("article"));
const buttons = document.querySelectorAll("button[data-kind]");
let type = "";
function update() {
    const query = $("query").value.trim().toLowerCase();
    const page = $("slide").value;
    let visible = 0;
    for (const card of cards) {
        const data = card.dataset;
        card.hidden = Boolean((type && data.type !== type) ||
            ($("duplicates").checked && !data.group) ||
            (page && !data.pages.split(",").includes(page)) ||
            (query && !card.textContent.toLowerCase().includes(query)));
        if (!card.hidden) visible++;
    }
    $("count").textContent = "显示 " + visible + " / " + cards.length + " 项";
    $("empty").hidden = visible !== 0;
}
for (const button of buttons) {
    button.addEventListener("click", () => {
        type = button.dataset.kind;
        for (const option of buttons) option.setAttribute("aria-pressed", String(option === button));
        update();
    });
}
$("filters").addEventListener("input", update);
$("filters").hidden = false;
update();
"""


def _hash(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode("ascii")


def write_contact_sheet(folder: Path, records: list[MediaRecord], cancel_event: Event | None = None) -> None:
    """Write cards sequentially so only one decoded preview needs to fit in memory."""
    _check_cancelled(cancel_event)
    folder = folder.resolve()
    types = Counter(item.media_type for item in records)
    groups = len({item.duplicate_group for item in records if item.duplicate_group})
    title = escape(records[0].source_pptx)
    buttons = f'<button data-kind="" aria-pressed="true">全部<span>{len(records)}</span></button>'
    for kind, label in MEDIA_LABELS.items():
        if types[kind]:
            buttons += f'<button data-kind="{kind}" aria-pressed="false">{label}<span>{types[kind]}</span></button>'

    with (folder / CONTACT_SHEET_NAME).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none';
img-src data:; style-src 'sha256-{_hash(_STYLE)}'; script-src 'sha256-{_hash(_SCRIPT)}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · 素材索引</title><style>{_STYLE}</style></head>
<body><main>
<header><div class="brand"><img src="{_image_url(logo(68), 'PNG')}" alt="" width="34" height="34">
<b>PDF2Pic</b><span>素材索引</span></div>
<a href="./{quote('媒体清单.csv')}" download>下载 CSV 清单 ↓</a></header>
<div class="heading"><h1><bdi>{title}</bdi></h1>
<span class="summary">共 {len(records)} 项　·　{_size(sum(item.byte_size for item in records))}　·　重复 {groups} 组</span></div>
<div class="filters" id="filters" hidden>
<div class="types" role="group" aria-label="素材类型">{buttons}</div>
<div class="actions"><label class="search">
<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M15 15l6 6"/></svg>
<input id="query" type="search" aria-label="搜索文件名或重复组" placeholder="搜索文件名或重复组"></label>
<input id="slide" type="number" min="1" step="1" aria-label="幻灯片页码" placeholder="页码">
<label><input id="duplicates" type="checkbox"> 仅重复</label></div></div>
<output id="count" aria-live="polite"></output>
<section aria-label="素材列表">
""")
        for item in records:
            _check_cancelled(cancel_event)
            stream.write(_card(folder, item))
        stream.write(f"""</section>
<p id="empty" hidden>没有匹配的素材，请调整筛选条件。</p>
<footer>点击带 ↗ 的素材打开原文件。移动索引时，请保留同级素材文件夹和清单。</footer>
</main><script>{_SCRIPT}</script></body></html>
""")
