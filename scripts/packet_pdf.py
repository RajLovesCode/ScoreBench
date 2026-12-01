import csv, subprocess, sys, html
from pathlib import Path
src = Path(sys.argv[1]); out = Path(sys.argv[2])
body = subprocess.run(["pandoc", "-f", "markdown", "-t", "html", str(src)], capture_output=True, text=True, check=True).stdout
rows = list(csv.DictReader(open(src.parent / "answer_sheet.csv")))
sheet = "".join(f"<tr><td>{r['question']}</td><td><code>{html.escape(r['id'])}</code></td><td class='ans'></td></tr>" for r in rows)
page = f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: Letter; margin: 0.7in; }}
body {{ font: 11pt/1.45 Georgia, serif; color: #111; }}
h1 {{ font-size: 20pt; margin: 0 0 .3em; }} h2 {{ font-size: 13pt; margin: 1.4em 0 .4em; break-after: avoid; }}
pre {{ font: 9.5pt/1.35 'DejaVu Sans Mono', monospace; background: #f6f6f4; border: 1px solid #ddd; padding: 10px 12px; white-space: pre-wrap; break-inside: auto; }}
code {{ font-family: 'DejaVu Sans Mono', monospace; font-size: 9.5pt; }}
hr {{ border: 0; border-top: 1px solid #ccc; margin: 1.2em 0; }}
.sheet {{ break-before: page; }}
table {{ width: 100%; border-collapse: collapse; margin-top: .5em; }}
td, th {{ border: 1px solid #999; padding: 8px; vertical-align: top; text-align: left; }}
td.ans {{ height: 44px; width: 62%; }} .bg td {{ height: 30px; }} .bg td:first-child {{ width: 45%; }}
</style></head><body>{body}
<div class="sheet"><h1>Answer sheet</h1>
<p>Name or code: ____________________________ &nbsp; Minutes taken: ________</p>
<table><tr><th>#</th><th>Question id</th><th>Your answer (bar numbers / "none", or note names)</th></tr>{sheet}</table>
<h2>Your musical background (used only to describe the group)</h2>
<table class="bg"><tr><td>Years of music training</td><td></td></tr><tr><td>Main instrument</td><td></td></tr>
<tr><td>Theory courses taken (incl. species counterpoint?)</td><td></td></tr></table></div></body></html>"""
h = out.with_suffix(".html"); h.write_text(page)
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(); pg.goto(h.resolve().as_uri()); pg.pdf(path=str(out), format="Letter", print_background=True); b.close()
h.unlink()
print("wrote", out)
