"""Builds Alfred's splash into ui/index.html (between splash markers) and a standalone effect.html for export."""
import base64, re, sys
L, UI = sys.argv[1], sys.argv[2]
exec(open(f"{L}/mk.py").read().split("def svg")[0].replace("L=sys.argv[1]", ""))   # DEFS, DOME
defs = DEFS.replace('id="', 'id="sp-').replace("url(#", "url(#sp-").replace("<defs>", "<defs><clipPath id=\"sp-clip\"><path d=\"" + DOME + "\"/></clipPath>")
LEGS = "M124 340h62v52a31 31 0 0 1-62 0zM326 340h62v52a31 31 0 0 1-62 0z"
CSS = """#splash{position:fixed;inset:0;z-index:9999;overflow:hidden;background:radial-gradient(75% 60% at 50% 46%,#14314F 0,#0D1726 52%,#050A14 100%);transition:opacity .5s ease}
#splash svg{position:absolute;inset:0;width:100%;height:100%;transition:transform .5s ease}
#splash .sp-word{position:absolute;left:0;right:0;display:flex;justify-content:center;font-family:"Unbounded","Vazirmatn",system-ui,sans-serif;font-weight:600;letter-spacing:-.02em;color:#EAF3FC;line-height:1}
#splash .sp-word span{display:inline-block;opacity:0}
#splash.out{opacity:0;pointer-events:none}#splash.out svg{transform:scale(1.06)}"""
MARKUP = f"""<div id="splash" aria-hidden="true"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">{defs}
<path class="sp-ghost" d="{DOME}{LEGS}" fill="none" stroke="#4FD8FF" stroke-width="2" stroke-dasharray="7 8" opacity="0"/>
<ellipse class="sp-spill" cx="256" cy="320" rx="230" ry="115" fill="url(#sp-spill)" opacity="0"/>
<g class="sp-dust"></g>
<path class="sp-legs" d="{LEGS}" fill="url(#sp-leg)" opacity="0"/>
<g class="sp-beam" opacity="0"><rect x="92" y="316" width="328" height="16" rx="8" fill="url(#sp-beam)" filter="url(#sp-blur)"/><rect x="92" y="319" width="328" height="10" rx="5" fill="url(#sp-beam)"/></g>
<g class="sp-motes"></g>
<g class="sp-dome" opacity="0"><path d="{DOME}" fill="url(#sp-metal)"/><path d="M150 262A110 110 0 0 1 214 186" fill="none" stroke="#fff" stroke-opacity=".75" stroke-width="7" stroke-linecap="round"/><rect x="250" y="160" width="12" height="14" rx="3" fill="#C9DCEE"/>
<g clip-path="url(#sp-clip)"><rect class="sp-glint" x="0" y="150" width="56" height="170" fill="url(#sp-shine)" opacity="0"/></g></g>
<circle class="sp-halo" cx="256" cy="148" r="64" fill="url(#sp-halo)" opacity="0"/>
<circle class="sp-knob" cx="256" cy="148" r="25" fill="url(#sp-knob)" transform="scale(0.001)"/>
</svg><div class="sp-word">{''.join(f'<span>{c}</span>' for c in 'Alfred')}</div></div>"""
JS = open(f"{L}/splash.js").read()

idx = open(f"{UI}/index.html").read()
# take out the previous splash (style in head, block after <body>) and put the new one between markers
idx = re.sub(r"  <style>\n    /\* Launch splash.*?</style>\n", "", idx, flags=re.S)
idx = re.sub(r"<!-- splash:css -->.*?<!-- /splash:css -->\n", "", idx, flags=re.S)
idx = re.sub(r"  <div id=\"splash\".*?</script>\n", "", idx, count=1, flags=re.S)
idx = re.sub(r"<!-- splash -->.*?<!-- /splash -->\n", "", idx, flags=re.S)
assert "sp-arch" not in idx and 'id="splash"' not in idx
head = ('<!-- splash:css -->\n  <link rel="preload" href="fonts/unbounded-latin.woff2" as="font" type="font/woff2" crossorigin>\n'
        f"  <style>/* Launch splash: inline so it paints before anything else loads */\n{CSS}</style>\n<!-- /splash:css -->\n")
idx = idx.replace("</head>", head + "</head>", 1)
body = f"<!-- splash -->\n{MARKUP}\n<script>\n{JS}</script>\n<!-- /splash -->\n"
idx = idx.replace('<body class="is-empty">\n', '<body class="is-empty">\n' + body, 1)
open(f"{UI}/index.html", "w").write(idx)

font = base64.b64encode(open(f"{UI}/fonts/unbounded-latin.woff2", "rb").read()).decode()
open(f"{L}/effect.html", "w").write(f"""<!doctype html><html><head><meta charset="utf-8"><title>Alfred splash</title>
<style>@font-face{{font-family:"Unbounded";src:url(data:font/woff2;base64,{font}) format("woff2");font-weight:200 900}}html,body{{margin:0}}
{CSS}</style></head><body>{MARKUP}<script>document.fonts.load('600 40px "Unbounded"').then(function(){{{JS}}});</script></body></html>""")
print("built", len(idx), "bytes index.html")
