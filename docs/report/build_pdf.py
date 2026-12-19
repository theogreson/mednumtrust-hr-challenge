"""docs/report/REPORT.md -> results/REPORT.pdf, and the page count (15 at most before the appendices).

  pip install markdown ; python docs/report/build_pdf.py        needs Google Chrome, and internet for the diagram (mermaid)
"""
import re,subprocess,os,html,tempfile
from pathlib import Path
R=Path(__file__).resolve().parent.as_posix(); W=Path(__file__).resolve().parents[2].joinpath("results").as_posix(); os.makedirs(W,exist_ok=True)
CHROME=os.getenv("CHROME","C:/Program Files/Google/Chrome/Application/chrome.exe")
import markdown
t=open(R+"/REPORT.md",encoding="utf-8").read()
t=re.sub(r"```mermaid\n(.*?)```",lambda m:'<pre class="mermaid">'+html.escape(m[1])+"</pre>",t,flags=re.S)
t=t.replace("# Appendices",'<h1 class="app">Appendices</h1>')
# python-markdown needs a blank line before a list
L=[];prev=""
for l in t.split("\n"):
    if re.match(r"\s*([-*]|\d+\.) ",l) and prev.strip() and not re.match(r"\s*([-*]|\d+\.) |  ",prev): L.append("")
    if re.match(r"   ?[-*] ",l): l="  "+l.lstrip().rjust(len(l.lstrip())+2)
    L.append(l);prev=l
body=markdown.markdown("\n".join(L),extensions=["tables","fenced_code","sane_lists"])
css="""@page{size:A4;margin:14mm 15mm}body{font:9.6pt/1.36 Calibri,'Segoe UI',Arial;color:#1a1a1a}h1{font-size:19pt;margin:0 0 4pt;color:#12324f}h2{font-size:13pt;margin:13pt 0 4pt;color:#12324f;border-bottom:1px solid #c9d3dd;break-after:avoid}h3{font-size:11pt;margin:8pt 0 3pt;break-after:avoid}
p{margin:4pt 0}ul,ol{margin:3pt 0;padding-left:15pt}li{margin:1.5pt 0}li p{margin:0}table{border-collapse:collapse;width:100%;margin:5pt 0;font-size:8.7pt}th,td{border:1px solid #c9d3dd;padding:2pt 5pt;text-align:left;vertical-align:top}th{background:#edf2f7}tr{break-inside:avoid}code{font:8.4pt Consolas,monospace;background:#f3f5f7}pre{font:8pt Consolas,monospace;white-space:pre-wrap;background:#f7f8fa;padding:6pt}pre code{background:none;font-size:8pt}pre.mermaid{background:none;text-align:center;padding:0}.mermaid svg{max-height:125mm}img{max-width:72%;display:block;margin:6pt auto}.app{break-before:page}"""
open(W+"/REPORT.html","w",encoding="utf-8").write(f'<!doctype html><meta charset="utf-8"><title>MNT-RH Assistant: technical report (2bsy)</title><base href="file:///{R}/"><style>{css}</style>{body}<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script><script>mermaid.initialize({{startOnLoad:true,theme:"neutral",flowchart:{{nodeSpacing:22,rankSpacing:24}}}})</script>')
subprocess.run([CHROME,"--headless=new","--disable-gpu","--user-data-dir="+tempfile.mkdtemp(),"--no-pdf-header-footer","--virtual-time-budget=15000","--print-to-pdf="+W+"/REPORT.pdf","file:///"+W+"/REPORT.html"],capture_output=True,timeout=90)
import fitz
d=fitz.open(W+"/REPORT.pdf"); a=next((i for i,p in enumerate(d) if "Appendices" in p.get_text()[:200]),len(d)); print("pages",len(d),"body",a)
