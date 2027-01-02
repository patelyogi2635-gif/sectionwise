LEFT = 72.0
RIGHT = 523.0
WIDTH = 595.0


def text_chars(text, x0=LEFT, top=100.0, size=10.0, bold=False, x1=None, upright=True, order=0):
    step = (x1 - x0) / len(text) if x1 else size * 0.5
    return [
        {
            "text": letter,
            "x0": x0 + step * index,
            "x1": x0 + step * (index + 1),
            "top": top,
            "bottom": top + size,
            "size": size,
            "bold": bold,
            "upright": upright,
            "order": order + index,
        }
        for index, letter in enumerate(text)
    ]


def make_page(lines, number=1, notes=(), extra=(), rules=()):
    chars = []
    top = 80.0
    for item in lines:
        text, options = item if isinstance(item, tuple) else (item, {})
        full = options.get("full", len(text) > 70)
        chars += text_chars(
            text,
            x0=options.get("x0", LEFT),
            top=top,
            bold=options.get("bold", False),
            x1=RIGHT if full else None,
            order=len(chars),
        )
        top += 14
    drawn = list(rules)
    if notes:
        drawn.append({"x0": LEFT, "x1": LEFT + 144.0, "top": 700.0, "bottom": 700.6})
        for index, note in enumerate(notes):
            place = 704.0 + index * 11
            chars += text_chars(note, top=place, size=8.0, order=len(chars))
    chars += list(extra)
    return {"number": number, "width": WIDTH, "chars": chars, "rules": drawn}


def table_page(rows, number=1, edges=(60, 110, 210, 310, 390, 460, 540), heading=()):
    chars = []
    rules = [
        {"x0": left, "x1": right, "top": 70.0, "bottom": 70.5}
        for left, right in zip(edges, edges[1:], strict=False)
    ]
    top = 74.0
    for text in heading:
        chars += text_chars(text, x0=150, top=top, order=len(chars))
        top += 12
    for cells in rows:
        for left, cell in zip(edges, cells, strict=False):
            chars += text_chars(cell, x0=left + 3, top=top, size=8.0, order=len(chars) + 5)
        top += 12
    return {"number": number, "width": WIDTH, "chars": chars, "rules": rules}


def pdf_bytes(content, image=False):
    resources = b"/Font << /F1 5 0 R >>"
    if image:
        resources += b" /XObject << /Im1 6 0 R >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << " + resources + b" >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length 1 >>\nstream\n0\nendstream",
    ]
    data = b"%PDF-1.4\n"
    places = []
    for index, body in enumerate(objects, start=1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (index, body)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % place for place in places)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    return data + b"startxref\n%d\n%%%%EOF\n" % start
