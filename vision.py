"""Тооллого: зурагнаас агуулахын зүйлсийг Claude-аар тоолох."""
import base64
import json
import os
import re

MODEL = "claude-haiku-5-5"   # ponytail: хямд; буруу тоолбол claude-sonnet-5-5
MAX_BYTES = 5 * 1024 * 1024   # Claude API: нэг зураг 5MB хүртэл

PROMPT = """Энэ бол агуулахын зураг. Зураг дээрх зүйлсийг тоол.
Агуулахад бүртгэлтэй зүйлс: {names}

Зөвхөн JSON буцаа, өөр юу ч бичихгүй:
{{"counts": {{"<бүртгэлтэй нэр яг тэр чигээр>": <тоо>}}, "new": [{{"name": "<бүртгэлд байхгүй зүйл>", "count": <тоо>, "cat": "<ангилал>"}}]}}
- Зураг дээр харагдаж байгаа бүртгэлтэй зүйлийг л counts-д оруул (харагдахгүй бол бүү оруул).
- Бүртгэлд байхгүй боловч тодорхой харагдаж буй зүйлийг new-д оруул.
- Хайрцаг/багцын доторхыг тоолж чадахгүй бол харагдаж буй ширхэгийг тоол.
- Цаасан дээр нэр, тоо бичсэн бол түүнийг уншиж ав (нэрийн алдааг зөв болгож бич).
- new-ийн cat нь эдгээрийн нэг: {cats}"""


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def parse(text: str, names: list) -> tuple[dict, list]:
    """Claude-ийн хариу → ({бүртгэлтэй нэр: тоо}, [(шинэ нэр, тоо, ангилал)]). Нэрийг том/жижиг үсэг үл хамааран тааруулна."""
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0)) if m else {}
    lower = {n.strip().lower(): n for n in names}
    counts = {}
    for k, v in (data.get("counts") or {}).items():
        name = lower.get(str(k).strip().lower())
        if name and isinstance(v, (int, float)) and v >= 0:
            counts[name] = int(v)
    new = [(str(x.get("name", "")).strip(), int(x.get("count", 0)), str(x.get("cat") or "Бусад")) for x in (data.get("new") or [])
           if isinstance(x, dict) and str(x.get("name", "")).strip() and isinstance(x.get("count"), (int, float))]
    return counts, new


async def count_photo(img: bytes, media_type: str, names: list, cats: list = ()) -> tuple[dict, list]:
    import anthropic
    resp = await anthropic.AsyncAnthropic().messages.create(
        model=MODEL, max_tokens=4000,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.standard_b64encode(img).decode()}},
            {"type": "text", "text": PROMPT.format(names=", ".join(names) or "(хоосон)", cats=", ".join(cats) or "Бусад")},
        ]}])
    text = "".join(b.text for b in resp.content if b.type == "text")
    return parse(text, names)


if __name__ == "__main__":
    c, n = parse('ok {"counts": {"Mouse": 4, "аяга": 2, "байхгүй": 1}, "new": [{"name": "халбага", "count": 6, "cat": "Гал тогоо"}, {"name": "x", "count": 1}]}',
                 ["mouse", "аяга"])
    assert c == {"mouse": 4, "аяга": 2} and n == [("халбага", 6, "Гал тогоо"), ("x", 1, "Бусад")], (c, n)
    assert parse("уучлаарай", ["a"]) == ({}, [])
    print("ok")
