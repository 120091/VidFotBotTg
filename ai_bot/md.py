"""Markdown от модели → безопасный HTML для Telegram + разбиение на сообщения."""
import html
import re


def to_html(text):
    blocks = []

    def keep_code(m):
        blocks.append(f"<pre>{html.escape(m.group(2).strip(chr(10)))}</pre>")
        return f"\x00{len(blocks) - 1}\x00"

    text = re.sub(r"```(\w*)\n?(.*?)```", keep_code, text, flags=re.S)
    inline = []

    def keep_inline(m):
        inline.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x01{len(inline) - 1}\x01"

    text = re.sub(r"`([^`\n]+)`", keep_inline, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", text, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.M)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"\x01(\d+)\x01", lambda m: inline[int(m.group(1))], text)
    return re.sub(r"\x00(\d+)\x00", lambda m: blocks[int(m.group(1))], text)


def split(text, limit=3500):
    """Режет по абзацам/строкам, не ломая слова. Блоки кода режутся по строкам, теги закрываются в send."""
    parts, cur = [], ""
    for para in text.split("\n"):
        while len(para) > limit:
            cut = para.rfind(" ", 0, limit) or limit
            cut = cut if cut > 0 else limit
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(para[:cut])
            para = para[cut:].lstrip()
        if len(cur) + len(para) + 1 > limit:
            parts.append(cur)
            cur = para
        else:
            cur = f"{cur}\n{para}" if cur else para
    if cur.strip():
        parts.append(cur)
    return parts or [""]


def fix_fences(parts):
    """Если блок кода разрезан между сообщениями — закрываем и открываем заново."""
    out, open_ = [], False
    for p in parts:
        if open_:
            p = "```\n" + p
        open_ = p.count("```") % 2 == 1
        out.append(p + ("\n```" if open_ else ""))
    return out
