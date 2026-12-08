import re,json
D={'monday':'Mo','tuesday':'Tu','wednesday':'We','thursday':'Th','friday':'Fr','saturday':'Sa','sunday':'Su'}
MON={m:i for i,m in enumerate(['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'])}
MN=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']
def t24(h,suf):
    h=int(h)
    if suf=='pm' and h!=12: h+=12
    if suf=='am' and h==12: h=0
    return h
def times(s):
    m=re.match(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*[–-]\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)',s.strip(),re.I)
    if not m: return None
    a,am_,asuf,b,bm,bsuf=m.groups(); bsuf=bsuf.lower()
    if not asuf:
        asuf='am' if (int(a)==12 or int(a)>int(b)) and bsuf=='pm' and int(a)!=12 else bsuf
        if int(a)==12: asuf='pm'
    A=t24(a,asuf.lower()); B=t24(b,bsuf)
    return f"{A:02d}:{am_ or '00'}-{B:02d}:{bm or '00'}"
def days(s):
    s=s.lower().strip()
    if s in('daily',): return 'Mo-Su'
    m=re.match(r'(monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s*[–-]\s*(monday|tuesday|wednesday|thursday|friday|saturday|sunday))?$',s)
    if not m: return None
    return D[m.group(1)]+('-'+D[m.group(2)] if m.group(2) else '')
DAYRX=r'(?:daily|(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s*[–-]\s*(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))?)'
TRX=r'\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*[–-]\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)'
def osm(h):
    h=(h or '').replace('Opening Hours:','').strip()
    rules=[]
    for m in re.finditer(rf'({DAYRX})\s+({TRX})',h,re.I):
        d=days(m.group(1)); t=times(m.group(2))
        if d and t: rules.append(f'{d} {t}')
    # winter breaks / closures in Dec-Jan
    dt=r'(?:(\d{1,2})\s+([A-Za-z]{3})[a-z]*,?\s*(?:20\d\d)?|([A-Za-z]{3})[a-z]*\s+(\d{1,2}),?\s*(?:20\d\d)?)'
    for m in re.finditer(rf'(?:closed|break)[^.]*?(?:from\s+)?{dt}\s*(?:until|–|-|to)\s*{dt}',h,re.I):
        g=m.groups()
        d1,m1=(g[0],g[1]) if g[0] else (g[3],g[2]); d2,m2=(g[4],g[5]) if g[4] else (g[7],g[6])
        if m1 and m2 and m1[:3].lower() in('dec','jan') and m2[:3].lower() in('dec','jan'):
            rules.append(f'{MN[MON[m1[:3].lower()]]} {int(d1):02d}-{MN[MON[m2[:3].lower()]]} {int(d2):02d} off')
    return '; '.join(rules)
if __name__=='__main__':
    v=json.load(open('index_venues.json'))
    for o in v: print(f"{o['name'][:38]:38} | {osm(o.get('hours'))}")
