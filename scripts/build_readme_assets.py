import cairosvg, os
A="assets"; os.makedirs(A,exist_ok=True)
SANS="Inter,'Segoe UI',Helvetica,Arial,sans-serif"
MONO="'JetBrains Mono','SF Mono',Consolas,'DejaVu Sans Mono',monospace"
BG="#070B16"; PANEL="#0D1426"; PANEL2="#111A33"; BORDER="#22305A"
CY="#22D3EE"; BL="#3B82F6"; VI="#8B5CF6"; GR="#34D399"; AM="#FBBF24"; RD="#F87171"
TX="#E6EDF7"; MU="#8B98B5"

def defs():
    return f'''<defs>
<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{CY}"/><stop offset="1" stop-color="{VI}"/></linearGradient>
<linearGradient id="gt" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#A5F3FC"/><stop offset=".5" stop-color="{CY}"/><stop offset="1" stop-color="#818CF8"/></linearGradient>
<radialGradient id="glow1" cx=".18" cy=".5" r=".6"><stop offset="0" stop-color="{CY}" stop-opacity=".22"/><stop offset="1" stop-color="{CY}" stop-opacity="0"/></radialGradient>
<radialGradient id="glow2" cx=".95" cy=".1" r=".6"><stop offset="0" stop-color="{VI}" stop-opacity=".25"/><stop offset="1" stop-color="{VI}" stop-opacity="0"/></radialGradient>
<pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#1A2547" stroke-width="1" opacity=".55"/></pattern>
<filter id="blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="9"/></filter>
<marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{CY}"/></marker>
<marker id="arrm" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{MU}"/></marker>
</defs>'''

def svg(w,h,body,title):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{title}">
<title>{title}</title>{defs()}
<rect width="{w}" height="{h}" rx="18" fill="{BG}"/><rect width="{w}" height="{h}" rx="18" fill="url(#grid)"/>
<rect width="{w}" height="{h}" rx="18" fill="url(#glow1)"/><rect width="{w}" height="{h}" rx="18" fill="url(#glow2)"/>
<rect x=".5" y=".5" width="{w-1}" height="{h-1}" rx="18" fill="none" stroke="{BORDER}"/>
{body}</svg>'''

def logo(cx,cy,s=1.0,anim=True):
    shield="M0,-62 L54,-40 V8 C54,42 26,60 0,74 C-26,60 -54,42 -54,8 V-40 Z"
    bolt="9,-44 -24,6 -3,6 -12,46 26,-10 4,-10"
    a=f'<animate attributeName="opacity" values=".55;1;.55" dur="3.2s" repeatCount="indefinite"/>' if anim else ''
    return f'''<g transform="translate({cx},{cy}) scale({s})">
<path d="{shield}" fill="{CY}" opacity=".35" filter="url(#blur)"/>
<path d="{shield}" fill="{PANEL}" stroke="url(#g)" stroke-width="4" stroke-linejoin="round"/>
<path d="M0,-50 L44,-32 V8 C44,36 22,50 0,62 C-22,50 -44,36 -44,8 V-32 Z" fill="none" stroke="{BORDER}" stroke-width="1.5"/>
<polygon points="{bolt}" fill="{CY}" opacity=".5" filter="url(#blur)">{a}</polygon>
<polygon points="{bolt}" fill="url(#g)" stroke="#CFFAFE" stroke-width="1.2" stroke-linejoin="round"/></g>'''

def chip(x,y,t,c=CY,w=None):
    w=w or (len(t)*8.2+26)
    return f'<g><rect x="{x}" y="{y}" width="{w}" height="30" rx="15" fill="{c}" fill-opacity=".10" stroke="{c}" stroke-opacity=".55"/><text x="{x+w/2}" y="{y+20}" text-anchor="middle" font-family="{SANS}" font-size="13.5" font-weight="600" fill="{c}">{t}</text></g>', w

def banner(h=360):
    cy=h/2
    b=f'''<g opacity=".9">
<path d="M760 {cy-110} H900 L930 {cy-70} H1100" fill="none" stroke="{CY}" stroke-width="2" stroke-dasharray="6 8" opacity=".55"><animate attributeName="stroke-dashoffset" from="0" to="-56" dur="3s" repeatCount="indefinite"/></path>
<path d="M1000 {h-60} H1100 L1130 {h-100} H1210" fill="none" stroke="{VI}" stroke-width="2" stroke-dasharray="6 8" opacity=".6"><animate attributeName="stroke-dashoffset" from="0" to="-56" dur="4s" repeatCount="indefinite"/></path>
<circle cx="1100" cy="{cy-70}" r="6" fill="{CY}"/><circle cx="1210" cy="{h-100}" r="6" fill="{VI}"/><circle cx="900" cy="{cy-110}" r="4" fill="{CY}" opacity=".7"/></g>'''
    b+=logo(190,cy,1.9)
    b+=f'<circle cx="190" cy="{cy}" r="150" fill="none" stroke="{BORDER}" stroke-dasharray="3 9"><animateTransform attributeName="transform" type="rotate" from="0 190 {cy}" to="360 190 {cy}" dur="40s" repeatCount="indefinite"/></circle>'
    b+=f'<text x="370" y="{cy+22}" font-family="{SANS}" font-size="118" font-weight="900" letter-spacing="10" fill="url(#gt)">VAJRA</text>'
    b+=f'<text x="376" y="{cy-76}" font-family="{MONO}" font-size="15" letter-spacing="5" fill="{MU}">PAYMENT RISK · EVIDENCE · POLICY</text>'
    b+=f'<text x="376" y="{cy+66}" font-family="{SANS}" font-size="28" font-weight="500" fill="{TX}">Evidence-Gated Payment Defense</text>'
    x=376; y=cy+92
    for t,c in [("Calibrated scoring",CY),("MCP investigation",BL),("Adversarial review",VI),("Deterministic policy",GR)]:
        s,w=chip(x,y,t,c); b+=s; x+=w+12
    b+=f'<text x="{1240}" y="{h-26}" text-anchor="end" font-family="{MONO}" font-size="13" fill="{MU}">by Shreyansh Srivastava · CODERUDRA-X</text>'
    return svg(1280,h,b,"VAJRA banner: Evidence-Gated Payment Defense")

def box(x,y,w,h,title,sub,c=CY,icon=""):
    return f'''<g><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{PANEL2}" stroke="{c}" stroke-opacity=".7"/>
<rect x="{x}" y="{y}" width="6" height="{h}" rx="3" fill="{c}"/>
<text x="{x+20}" y="{y+h/2-3}" font-family="{SANS}" font-size="16" font-weight="700" fill="{TX}">{title}</text>
<text x="{x+20}" y="{y+h/2+18}" font-family="{SANS}" font-size="12.5" fill="{MU}">{sub}</text></g>'''
def arrow(d,c=CY,dash=False,marker="arr",label=None,lx=0,ly=0):
    s=f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2" marker-end="url(#{marker})"'+(' stroke-dasharray="6 6"' if dash else '')+'/>'
    if label: s+=f'<text x="{lx}" y="{ly}" font-family="{MONO}" font-size="12" fill="{c}">{label}</text>'
    return s

def architecture():
    W,H=1280,660
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">One request, five accountable stages</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">Models explain and challenge. Only the deterministic gate decides.</text>'
    b+=box(40,100,240,70,"Merchant transaction","POST /v1/evaluate-transaction",CY)
    b+=box(330,100,240,70,"Auth + validation","X-API-Key · schema checks",BL)
    b+=box(620,100,240,70,"Idempotency ledger","per-merchant · SQLite + file locks",VI)
    b+=box(910,100,240,70,"Replay committed bytes","cache hit → identical response",GR)
    b+=arrow("M280 135H328",CY)+arrow("M570 135H618",CY)+arrow("M860 135H908",GR,label="hit",lx=872,ly=126)
    b+=arrow("M740 170V208H160V246",MU,True,"arrm","miss → evaluate",lx=380,ly=200)
    b+=box(40,250,240,84,"Classifier + calibration","logistic · validation-fit sigmoid",CY)
    b+=box(330,250,240,84,"Detector","explains score with signal refs",BL)
    b+=box(620,250,240,84,"Investigator","retrieves evidence, event-time safe",VI)
    b+=box(910,250,240,84,"Critic","challenges or confirms, cites evidence",AM)
    b+=arrow("M280 292H328")+arrow("M570 292H618")
    b+=arrow("M860 292H908")
    # MCP pool
    b+=f'<rect x="560" y="388" width="320" height="130" rx="14" fill="{PANEL}" stroke="{VI}" stroke-dasharray="5 5"/><text x="580" y="412" font-family="{MONO}" font-size="12.5" fill="{VI}">PERSISTENT MCP STDIO POOL</text>'
    for i,t in enumerate(["customer","device","velocity","history"]):
        x=578+(i%2)*148; y=428+(i//2)*40
        b+=f'<rect x="{x}" y="{y}" width="136" height="30" rx="8" fill="{VI}" fill-opacity=".14" stroke="{VI}" stroke-opacity=".5"/><text x="{x+68}" y="{y+20}" text-anchor="middle" font-family="{MONO}" font-size="13" fill="#C4B5FD">{t}</text>'
    b+=arrow("M720 334V386",VI)+f'<path d="M740 386V336" fill="none" stroke="{VI}" stroke-width="2" marker-end="url(#arr)"/>'
    b+=f'<text x="756" y="366" font-family="{MONO}" font-size="12" fill="{VI}">evidence + status</text>'
    b+=box(910,410,240,84,"Policy gate · R1–R9","deterministic · closed action type",GR)
    b+=arrow("M1030 334V408",AM)
    # actions
    acts=[("ALLOW",GR),("STEP_UP",CY),("REVIEW",AM),("BLOCK",RD)]
    b+=arrow("M1030 494V540",GR)
    x=640
    for t,c in acts:
        s,w=chip(x,544,t,c,128); b+=s; x+=140
    b+=box(40,528,320,70,"Store response · return audit","score · evidence · critic · rule · timings",CY)
    b+=arrow("M630 560H362",MU,True,"arrm")
    b+=f'<text x="40" y="628" font-family="{MONO}" font-size="12" fill="{MU}">Shadow mode (default): recommendation returned, enforcement_action = null. Gateway execution stays with the caller.</text>'
    return svg(W,H,b,"VAJRA architecture diagram")

def stats():
    W,H=1280,170
    items=[("40","backend tests passing",CY),("0 / 115","legit payments hard-blocked",GR),("+26.3%","Brier skill vs prevalence",VI),("10.65 ms","pipeline p50 (sequential replay)",AM)]
    b=""
    for i,(v,l,c) in enumerate(items):
        x=30+i*305
        b+=f'<rect x="{x}" y="28" width="285" height="114" rx="16" fill="{PANEL2}" stroke="{c}" stroke-opacity=".6"/><rect x="{x}" y="28" width="285" height="4" rx="2" fill="{c}"/>'
        b+=f'<text x="{x+24}" y="88" font-family="{SANS}" font-size="40" font-weight="900" fill="{c}">{v}</text><text x="{x+24}" y="118" font-family="{SANS}" font-size="14" fill="{MU}">{l}</text>'
    return svg(W,H,b,"Key VAJRA numbers")

def calibration():
    W,H=1280,470
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">Calibration made the scores honest</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">135 held-out synthetic transactions (20 fraud, 115 legitimate). Ranking is unchanged; probability quality and friction improve.</text>'
    # left: Brier
    b+=f'<text x="40" y="110" font-family="{MONO}" font-size="13" fill="{MU}">BRIER SCORE  (lower is better)</text>'
    rows=[("Raw scores",0.157483745,RD),("Prevalence reference",0.12621,MU),("Calibrated",0.093032977,GR)]
    x0,wmax=40,520; scale=wmax/0.17
    for i,(n,v,c) in enumerate(rows):
        y=135+i*62
        b+=f'<text x="{x0}" y="{y+14}" font-family="{SANS}" font-size="14" fill="{TX}">{n}</text>'
        b+=f'<rect x="{x0+170}" y="{y}" width="{v*scale*0.62:.1f}" height="26" rx="6" fill="{c}" fill-opacity=".85"><animate attributeName="width" from="0" to="{v*scale*0.62:.1f}" dur="1.2s" fill="freeze"/></rect>'
        b+=f'<text x="{x0+170+v*scale*0.62+10:.1f}" y="{y+19}" font-family="{MONO}" font-size="14" font-weight="700" fill="{c}">{v:.4f}</text>'
    b+=f'<rect x="40" y="330" width="570" height="104" rx="14" fill="{PANEL2}" stroke="{BORDER}"/>'
    b+=f'<text x="62" y="366" font-family="{MONO}" font-size="12.5" fill="{MU}">BRIER SKILL vs TRAINING PREVALENCE</text>'
    b+=f'<text x="62" y="412" font-family="{SANS}" font-size="34" font-weight="900" fill="{RD}">−24.78%</text><text x="236" y="410" font-family="{SANS}" font-size="26" fill="{MU}">→</text><text x="282" y="412" font-family="{SANS}" font-size="34" font-weight="900" fill="{GR}">+26.29%</text>'
    b+=f'<text x="448" y="410" font-family="{SANS}" font-size="13" fill="{MU}">40.93% relative cut</text>'
    # right: hard blocks
    b+=f'<text x="680" y="110" font-family="{MONO}" font-size="13" fill="{MU}">HARD BLOCKS ON HELD-OUT SET</text>'
    def pair(y,label,a,b2,tot,ca,cb):
        s=f'<text x="680" y="{y}" font-family="{SANS}" font-size="14" fill="{TX}">{label}</text>'
        bw=480
        for j,(v,c,tag) in enumerate([(a,ca,"before"),(b2,cb,"calibrated")]):
            yy=y+12+j*34
            s+=f'<rect x="680" y="{yy}" width="{bw}" height="22" rx="6" fill="{PANEL2}" stroke="{BORDER}"/>'
            if v>0: s+=f'<rect x="680" y="{yy}" width="{max(bw*v/tot,6):.1f}" height="22" rx="6" fill="{c}" fill-opacity=".9"/>'
            s+=f'<text x="{680+bw+12}" y="{yy+17}" font-family="{MONO}" font-size="13.5" font-weight="700" fill="{c}">{v} of {tot}</text><text x="690" y="{yy+16}" font-family="{MONO}" font-size="11" fill="#fff" fill-opacity=".85">{tag}</text>'
        return s
    b+=pair(140,"Fraud blocked (recall)",8,5,20,AM,AM)
    b+=pair(250,"Legitimate payments blocked",2,0,115,RD,GR)
    b+=f'<rect x="680" y="340" width="570" height="94" rx="14" fill="{PANEL2}" stroke="{BORDER}"/>'
    b+=f'<text x="702" y="372" font-family="{MONO}" font-size="12.5" fill="{MU}">LEGITIMATE GMV HARD-BLOCKED</text>'
    b+=f'<text x="702" y="414" font-family="{SANS}" font-size="30" font-weight="900" fill="{RD}">₹4,079.80</text><text x="866" y="412" font-family="{SANS}" font-size="26" fill="{MU}">→</text><text x="912" y="414" font-family="{SANS}" font-size="30" font-weight="900" fill="{GR}">₹0</text>'
    b+=f'<text x="1010" y="412" font-family="{SANS}" font-size="13" fill="{MU}">trade-off: recall 40% → 25%</text>'
    return svg(W,H,b,"Calibration results: Brier score and hard blocks")

def decisions():
    W,H=1280,380
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">Where 135 held-out payments landed</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">Same fixed gate cutoffs. Calibrated probabilities moved most traffic out of friction.</text>'
    cols={"ALLOW":GR,"STEP_UP":CY,"REVIEW":AM,"BLOCK":RD}
    data=[("Before calibration",[92,29,4,10]),("Calibrated release",[127,3,0,5])]
    bw=1100
    for i,(n,v) in enumerate(data):
        y=120+i*110
        b+=f'<text x="40" y="{y-14}" font-family="{SANS}" font-size="15" font-weight="700" fill="{TX}">{n}</text>'
        x=40
        for (k,c),val in zip(cols.items(),v):
            w=bw*val/135
            if val>0:
                b+=f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="48" fill="{c}" fill-opacity=".9"/>'
                if w>34: b+=f'<text x="{x+w/2:.1f}" y="{y+31}" text-anchor="middle" font-family="{MONO}" font-size="15" font-weight="800" fill="#06101F">{val}</text>'
                else: b+=f'<text x="{x+w/2:.1f}" y="{y+68}" text-anchor="middle" font-family="{MONO}" font-size="13" font-weight="700" fill="{c}">{val}</text>'
            x+=w
        b+=f'<rect x="40" y="{y}" width="{bw}" height="48" rx="6" fill="none" stroke="{BORDER}"/>'
    lx=40
    for k,c in cols.items():
        s,w=chip(lx,310,k,c,120); b+=s; lx+=134
    b+=f'<text x="1240" y="330" text-anchor="end" font-family="{MONO}" font-size="12.5" fill="{MU}">ALLOW / STEP_UP / REVIEW / BLOCK</text>'
    return svg(W,H,b,"Decision distribution before and after calibration")

def latency():
    W,H=1280,470
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">Stage latency (ms)</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">Sequential synthetic replay, real MCP stdio, deterministic agents. Excludes training, child startup, HTTP ingress and payment execution.</text>'
    rows=[("pipeline",10.649,15.055,18.097),("baseline",4.275,8.767,11.301),("investigator",6.184,7.678,9.684),("detector",0.028,0.053,0.113),("critic",0.012,0.015,0.066),("policy",0.009,0.011,0.022)]
    cs=[(CY,"p50"),(VI,"p95"),(AM,"p99")]
    x0=190; sc=800/19
    for i,(n,*v) in enumerate(rows):
        y=100+i*58
        b+=f'<text x="40" y="{y+32}" font-family="{MONO}" font-size="14" fill="{TX}">{n}</text>'
        for j,(val,(c,_)) in enumerate(zip(v,cs)):
            yy=y+j*14
            b+=f'<rect x="{x0}" y="{yy}" width="{max(val*sc,2):.1f}" height="11" rx="3" fill="{c}" fill-opacity=".9"/><text x="{x0+max(val*sc,2)+8:.1f}" y="{yy+10}" font-family="{MONO}" font-size="11" fill="{c}">{val}</text>'
    lx=1030
    for c,t in cs:
        b+=f'<rect x="{lx}" y="104" width="14" height="14" rx="3" fill="{c}"/><text x="{lx+22}" y="116" font-family="{MONO}" font-size="13" fill="{TX}">{t}</text>'; lx+=70
    b+=f'<text x="1240" y="440" text-anchor="end" font-family="{SANS}" font-size="12.5" fill="{MU}">Host load affects these percentiles.</text>'
    return svg(W,H,b,"Stage latency percentiles")

def split():
    W,H=1280,300
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">Evaluation design: no peeking</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">900 synthetic payments. Preprocessing and classifier see only train. Calibration sees only validation. Metrics come from test.</text>'
    parts=[("TRAIN",630,CY,"classifier + preprocessing"),("VALIDATION",135,VI,"sigmoid calibration"),("TEST",135,GR,"20 fraud · 115 legit")]
    x=40; bw=1200
    for n,v,c,sub in parts:
        w=bw*v/900
        b+=f'<rect x="{x:.1f}" y="110" width="{w-6:.1f}" height="74" rx="12" fill="{c}" fill-opacity=".16" stroke="{c}"/>'
        b+=f'<text x="{x+16:.1f}" y="142" font-family="{MONO}" font-size="13" fill="{c}">{n}</text><text x="{x+16:.1f}" y="172" font-family="{SANS}" font-size="26" font-weight="900" fill="{TX}">{v}</text>'
        b+=f'<text x="{x+16:.1f}" y="214" font-family="{SANS}" font-size="13" fill="{MU}">{sub}</text>'
        x+=w
    b+=f'<text x="40" y="262" font-family="{SANS}" font-size="13" fill="{AM}">Caveat: 122 of 135 test transactions belong to customers also present in training. A fresh time-separated cohort with mature labels is the real test.</text>'
    return svg(W,H,b,"Train, validation and test split")

def trust():
    W,H=1280,420
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">Trust boundary: proven vs. not claimed</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">The release says what it did not verify.</text>'
    L=["40 backend tests, incl. real MCP stdio + child replacement","8 concurrent retries → 1 pipeline call, byte-identical replies","2 OS processes, 1 merchant key → computed once","Tenant isolation of evidence snapshots","Generated TS contracts match Pydantic (drift check)","Next.js build, lint, tsc + headless Chromium vs FastAPI"]
    R=["Live payment processor","Live Gemini service","Cloud container image","Merchant savings","Prospective multi-merchant evaluation","Cross-host (multi-volume) retry coordination"]
    for (x,t,c,items,mark) in [(40,"VERIFIED",GR,L,"✓"),(660,"NOT CLAIMED / OUT OF SCOPE",AM,R,"○")]:
        b+=f'<rect x="{x}" y="96" width="580" height="296" rx="16" fill="{PANEL2}" stroke="{c}" stroke-opacity=".6"/><text x="{x+24}" y="130" font-family="{MONO}" font-size="14" font-weight="700" fill="{c}">{t}</text>'
        for i,it in enumerate(items):
            y=166+i*36
            b+=f'<text x="{x+24}" y="{y}" font-family="{SANS}" font-size="15" font-weight="800" fill="{c}">{mark}</text><text x="{x+50}" y="{y}" font-family="{SANS}" font-size="14.5" fill="{TX}">{it}</text>'
    return svg(W,H,b,"Verified versus not claimed")

def lineage():
    W,H=1280,492
    b=f'<text x="40" y="44" font-family="{SANS}" font-size="22" font-weight="800" fill="{TX}">From crowd safety to payment risk: same DNA</text><text x="40" y="66" font-family="{SANS}" font-size="13.5" fill="{MU}">VAJRA is the fintech sibling of AEGIS-SWARM. The pattern carries over; the domain, evidence and evaluation do not.</text>'
    # headers
    b+=f'<rect x="40" y="94" width="500" height="54" rx="12" fill="{VI}" fill-opacity=".14" stroke="{VI}"/><text x="290" y="118" text-anchor="middle" font-family="{SANS}" font-size="18" font-weight="800" fill="#C4B5FD">AEGIS-SWARM</text><text x="290" y="137" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{MU}">consensus multi-agent crowd safety</text>'
    b+=f'<rect x="740" y="94" width="500" height="54" rx="12" fill="{CY}" fill-opacity=".12" stroke="{CY}"/><text x="990" y="118" text-anchor="middle" font-family="{SANS}" font-size="18" font-weight="800" fill="{CY}">VAJRA</text><text x="990" y="137" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{MU}">evidence-gated payment defense</text>'
    rows=[("Scout","senses the situation","Detector + Investigator","explains score, retrieves evidence",BL),
          ("Risk","assesses threat level","Classifier + calibration","calibrated fraud probability",CY),
          ("Critic","challenges the assessment","Critic","challenges or confirms, cites evidence",AM),
          ("Commander","issues the final tier","Policy gate (R1–R9)","deterministic, closed action type",GR),
          ("Pydantic Literal tiers","blocks hallucinated labels","Closed action type","ALLOW · STEP_UP · REVIEW · BLOCK",VI),
          ("MCP + Next.js","tools and console","MCP stdio pool + Next.js","event-time tools, audit console",CY)]
    for i,(a,asub,v,vsub,c) in enumerate(rows):
        y=170+i*47
        b+=f'<rect x="40" y="{y}" width="500" height="38" rx="9" fill="{PANEL2}" stroke="{BORDER}"/><text x="58" y="{y+24}" font-family="{SANS}" font-size="14.5" font-weight="700" fill="{TX}">{a}</text><text x="528" y="{y+24}" text-anchor="end" font-family="{SANS}" font-size="12" fill="{MU}">{asub}</text>'
        b+=f'<rect x="740" y="{y}" width="500" height="38" rx="9" fill="{PANEL2}" stroke="{c}" stroke-opacity=".6"/><text x="758" y="{y+24}" font-family="{SANS}" font-size="14.5" font-weight="700" fill="{TX}">{v}</text><text x="1228" y="{y+24}" text-anchor="end" font-family="{SANS}" font-size="12" fill="{MU}">{vsub}</text>'
        b+=f'<path d="M546 {y+19} H730" stroke="{c}" stroke-width="2" stroke-dasharray="5 6" marker-end="url(#arr)"><animate attributeName="stroke-dashoffset" from="0" to="-44" dur="3s" repeatCount="indefinite"/></path>'
    b+=f'<text x="640" y="{H-14}" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{MU}">Conceptual mapping of roles. Not a code port: VAJRA has its own models, evidence and evaluation scope.</text>'
    return svg(W,H,b,"AEGIS-SWARM to VAJRA lineage")

def divider():
    W,H=1280,24
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}"><defs><linearGradient id="d" x1="0" x2="1"><stop offset="0" stop-color="{CY}" stop-opacity="0"/><stop offset=".5" stop-color="{CY}"/><stop offset="1" stop-color="{VI}" stop-opacity="0"/></linearGradient></defs><rect x="0" y="11" width="{W}" height="2" fill="url(#d)"/><polygon points="640,2 650,12 640,22 630,12" fill="{CY}"/></svg>'

def logo_svg():
    return svg(240,240,logo(120,118,1.35),"VAJRA logo").replace('rx="18"','rx="48"')

files={"vajra-banner.svg":banner(360),"vajra-social-preview.svg":banner(640),"architecture.svg":architecture(),"stats.svg":stats(),
"calibration.svg":calibration(),"decisions.svg":decisions(),"latency.svg":latency(),"data-split.svg":split(),"trust-boundary.svg":trust(),"lineage.svg":lineage(),"divider.svg":divider(),"vajra-logo.svg":logo_svg()}
for n,c in files.items():
    open(f"{A}/{n}","w",encoding="utf-8").write(c)
pngs={"vajra-banner":(2560,None),"vajra-social-preview":(2560,None),"architecture":(2560,None),"stats":(2560,None),"calibration":(2560,None),"decisions":(2560,None),"latency":(2560,None),"data-split":(2560,None),"trust-boundary":(2560,None),"lineage":(2560,None),"vajra-logo":(960,None)}
for n,(w,_) in pngs.items():
    cairosvg.svg2png(url=f"{A}/{n}.svg",write_to=f"{A}/{n}.png",output_width=w)
print(os.listdir(A))
