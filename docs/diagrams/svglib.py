from html import escape as esc

STY = {
 "built": ("#EAF1FD", "#2F6FDB", None),
 "agent": ("#F3ECFF", "#7C3AED", None),
 "sim":   ("#FFF5E3", "#D98A00", "6 4"),
 "hw":    ("#EAF6EE", "#2E8B57", None),
 "dock":  ("#EAF6EE", "#2E8B57", None),
 "gate":  ("#FFFFFF", "#111827", None),
 "note":  ("#F8FAFC", "#94A3B8", "4 4"),
 "end":   ("#1F2937", "#1F2937", None),
 "dec":   ("#FFFFFF", "#475569", None),
}
FONT = "Inter, 'Segoe UI', Helvetica, Arial, sans-serif"

class SVG:
    def __init__(s, w, h):
        s.w, s.h, s.el, s.top = w, h, [], []
    def add(s, x): s.el.append(x)
    def panel(s, x, y, w, h, title, color="#94A3B8", fill="#F8FAFC", dash=None, tcolor="#334155"):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        s.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="{fill}" stroke="{color}" stroke-width="1.5"{d}/>')
        tw = len(title) * 15 * 0.6 + 14
        s.top.insert(0, f'<rect x="{x+9}" y="{y+10}" width="{tw:.0f}" height="22" rx="4" fill="{fill}"/><text x="{x+16}" y="{y+26}" font-size="15" font-weight="700" fill="{tcolor}" letter-spacing="0.4">{esc(title)}</text>')
    def text(s, x, y, t, size=14, weight=400, fill="#334155", anchor="start", italic=False):
        st = ' font-style="italic"' if italic else ""
        s.top.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"{st}>{esc(t)}</text>')
    def _lines(s, cx, cy, lines, dark=False, tsize=17, bsize=14):
        n = len(lines); lh = [tsize + 6] + [bsize + 5] * (n - 1)
        tot = sum(lh); y = cy - tot / 2
        out = []
        for i, ln in enumerate(lines):
            y += lh[i]
            sz = tsize if i == 0 else bsize
            fw = 700 if i == 0 else 400
            col = ("#FFFFFF" if dark else "#111827") if i == 0 else ("#E5E7EB" if dark else "#374151")
            out.append(f'<text x="{cx}" y="{y-5:.1f}" font-size="{sz}" font-weight="{fw}" fill="{col}" text-anchor="middle">{esc(ln)}</text>')
        s.top.extend(out)
    def box(s, x, y, w, h, lines, kind="built", rx=10, tsize=17, bsize=14):
        f, c, d = STY[kind]
        dd = f' stroke-dasharray="{d}"' if d else ""
        sw = 2.2 if kind == "gate" else 1.8
        s.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{f}" stroke="{c}" stroke-width="{sw}"{dd}/>')
        s._lines(x + w / 2, y + h / 2, lines, dark=(kind == "end"), tsize=tsize, bsize=bsize)
        return (x, y, w, h)
    def pill(s, x, y, w, h, lines, kind="gate"):
        return s.box(x, y, w, h, lines, kind, rx=h / 2)
    def hexa(s, x, y, w, h, lines, kind="built"):
        f, c, d = STY[kind]; k = 18
        pts = f"{x+k},{y} {x+w-k},{y} {x+w},{y+h/2} {x+w-k},{y+h} {x+k},{y+h} {x},{y+h/2}"
        s.add(f'<polygon points="{pts}" fill="{f}" stroke="{c}" stroke-width="2"/>')
        s._lines(x + w / 2, y + h / 2, lines)
    def diamond(s, cx, cy, hw, hh, lines, kind="dec", tsize=16, bsize=13):
        f, c, d = STY[kind]
        s.add(f'<polygon points="{cx},{cy-hh} {cx+hw},{cy} {cx},{cy+hh} {cx-hw},{cy}" fill="{f}" stroke="{c}" stroke-width="2"/>')
        s._lines(cx, cy, lines, tsize=tsize, bsize=bsize)
    def edge(s, pts, label=None, color="#475569", dash=None, width=2, lpos=None, both=False, lsize=13, lcolor="#334155", lanchor="middle"):
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        mid = {"#475569": "a", "#2E8B57": "g", "#D98A00": "o", "#7C3AED": "p", "#2F6FDB": "b"}[color]
        dd = f' stroke-dasharray="{dash}"' if dash else ""
        ms = f' marker-start="url(#s{mid})"' if both else ""
        s.add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dd} marker-end="url(#e{mid})"{ms} stroke-linejoin="round"/>')
        if label:
            if lpos is None:
                (x1, y1), (x2, y2) = pts[len(pts) // 2 - 1], pts[len(pts) // 2]
                lpos = ((x1 + x2) / 2, (y1 + y2) / 2)
            lines = label.split("\n")
            w = max(len(l) for l in lines) * lsize * 0.56 + 12
            h = len(lines) * (lsize + 4) + 6
            lx, ly = lpos
            rx = lx - w / 2 if lanchor == "middle" else lx - 6 if lanchor == "start" else lx - w + 6
            s.top.append(f'<rect x="{rx:.1f}" y="{ly-h/2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="4" fill="#FFFFFF" fill-opacity="0.95"/>')
            tx = lx if lanchor == "middle" else rx + 6 if lanchor == "start" else rx + w - 6
            for i, l in enumerate(lines):
                s.top.append(f'<text x="{tx:.1f}" y="{ly - h/2 + 3 + (i+1)*(lsize+4) - 3:.1f}" font-size="{lsize}" fill="{lcolor}" text-anchor="{lanchor}">{esc(l)}</text>')
    def render(s, bg="#FFFFFF"):
        marks = []
        for k, c in {"a": "#475569", "g": "#2E8B57", "o": "#D98A00", "p": "#7C3AED", "b": "#2F6FDB"}.items():
            marks.append(f'<marker id="e{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>')
            marks.append(f'<marker id="s{k}" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{c}"/></marker>')
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{s.w}" height="{s.h}" viewBox="0 0 {s.w} {s.h}" font-family="{FONT}">'
                f'<defs>{"".join(marks)}</defs><rect width="100%" height="100%" fill="{bg}"/>' + "".join(s.el) + "".join(s.top) + "</svg>")
