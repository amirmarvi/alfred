import sys
L=sys.argv[1]
DEFS='''<defs>
<linearGradient id="bg" x1="0" y1="0" x2="0" y2="512" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#1B3556"/><stop offset=".55" stop-color="#0D1726"/><stop offset="1" stop-color="#060C17"/></linearGradient>
<linearGradient id="metal" x1="0" y1="168" x2="0" y2="300" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".55" stop-color="#D3E4F3"/><stop offset="1" stop-color="#8FB4D6"/></linearGradient>
<linearGradient id="leg" x1="0" y1="336" x2="0" y2="404" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#B8E6F7"/><stop offset=".35" stop-color="#86ADD0"/><stop offset="1" stop-color="#4A6E93"/></linearGradient>
<linearGradient id="beam" x1="92" y1="0" x2="420" y2="0" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#4FD8FF" stop-opacity="0"/><stop offset=".18" stop-color="#4FD8FF"/><stop offset=".5" stop-color="#E8FBFF"/><stop offset=".82" stop-color="#4FD8FF"/><stop offset="1" stop-color="#4FD8FF" stop-opacity="0"/></linearGradient>
<radialGradient id="spill" cx="256" cy="318" r="230" gradientTransform="translate(0 318) scale(1 .5) translate(0 -318)" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#4FD8FF" stop-opacity=".55"/><stop offset=".45" stop-color="#4FD8FF" stop-opacity=".14"/><stop offset="1" stop-color="#4FD8FF" stop-opacity="0"/></radialGradient>
<radialGradient id="halo" cx="256" cy="152" r="64" gradientUnits="userSpaceOnUse"><stop offset=".25" stop-color="#F4C430" stop-opacity=".6"/><stop offset="1" stop-color="#F4C430" stop-opacity="0"/></radialGradient>
<radialGradient id="knob" cx="248" cy="144" r="30" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#FFE58A"/><stop offset=".6" stop-color="#F4C430"/><stop offset="1" stop-color="#D99E12"/></radialGradient>
<linearGradient id="shine" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".9"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
<filter id="blur" x="-20%" y="-300%" width="140%" height="700%"><feGaussianBlur stdDeviation="7"/></filter>
</defs>'''
DOME='M124 300A132 132 0 0 1 388 300L388 304Q388 310 382 310L332 310Q326 310 326 304L326 300A70 70 0 0 0 186 300L186 304Q186 310 180 310L130 310Q124 310 124 304Z'
MARK=f'''<ellipse cx="256" cy="320" rx="230" ry="115" fill="url(#spill)"/>
<path d="M124 340h62v52a31 31 0 0 1-62 0zM326 340h62v52a31 31 0 0 1-62 0z" fill="url(#leg)"/>
<rect x="92" y="316" width="328" height="16" rx="8" fill="url(#beam)" filter="url(#blur)"/>
<rect x="92" y="319" width="328" height="10" rx="5" fill="url(#beam)"/>
<path d="{DOME}" fill="url(#metal)"/>
<path d="M150 262A110 110 0 0 1 214 186" fill="none" stroke="#fff" stroke-opacity=".75" stroke-width="7" stroke-linecap="round"/>
<rect x="250" y="160" width="12" height="14" rx="3" fill="#C9DCEE"/>
<circle cx="256" cy="148" r="64" fill="url(#halo)"/>
<circle cx="256" cy="148" r="25" fill="url(#knob)"/>'''
def svg(tile=True, scale=1, rx=114):
    g=f'<g transform="translate(256 262) scale({scale}) translate(-256 -262)">' if scale!=1 else '<g>'
    t=f'<rect width="512" height="512" rx="{rx}" fill="url(#bg)"/>' if tile else ''
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">{DEFS}{t}{g}{MARK}</g></svg>'
open(f"{L}/icon.svg","w").write(svg())
open(f"{L}/icon-square.svg","w").write(svg(scale=.8,rx=0))
open(f"{L}/apple.svg","w").write(svg(scale=.9,rx=0))
open(f"{L}/mark.svg","w").write(svg(tile=False).replace('<ellipse cx="256" cy="320" rx="230" ry="115" fill="url(#spill)"/>','').replace('viewBox="0 0 512 512"','viewBox="60 76 392 348"'))
