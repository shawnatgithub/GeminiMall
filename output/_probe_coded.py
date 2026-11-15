import re, io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
for lvl in ['L1', 'B1']:
    p = rf'd:\Codex\ChoukaiManager\output\shop_codes\{lvl}\{lvl}_base_coded.svg'
    s = open(p, encoding='utf-8').read()
    print('===', lvl, 'len', len(s))
    print(s[:900])
    print('...groups:', re.findall(r'<g[^>]*id="([^"]+)"[^>]*>', s)[:24])
    m = re.search(r'<(?:path|polygon)[^>]*class="space"[^>]*>', s)
    print('sample space el:', (m.group(0)[:500] if m else None))
    print('space count:', s.count('class="space"'))
    print('inline styles:', s.count('style="'))
    print()