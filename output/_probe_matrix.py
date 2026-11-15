import io, sys, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
import openpyxl
wb = openpyxl.load_workbook(r'd:\Codex\ChoukaiManager\dont_read_this_fold\DPGCTJ.xlsx', data_only=True)
print('sheets:', wb.sheetnames)
for sn in wb.sheetnames:
    ws = wb[sn]
    print('---', sn, ws.max_row, 'x', ws.max_column)
    for row in ws.iter_rows(min_row=1, max_row=4, values_only=True):
        print([str(c)[:14] if c is not None else '' for c in row])

s = open(r'd:\Codex\ChoukaiManager\output\shop_codes\L1\L1_base_coded.svg', encoding='utf-8').read()
m = re.search(r'<g id="layer-labels".*?</g>', s, re.S)
print('=== labels layer head ===')
print(m.group(0)[:1500] if m else 'none')
m2 = re.search(r'<g id="layer-zones".*?</g>', s, re.S)
seg = m2.group(0)
print('=== zones layer: title sample ===')
t = re.search(r'<title>[^<]*</title>', seg)
print(t.group(0) if t else 'no title')
print('zones layer len:', len(seg))
for lid in ['layer-columns','layer-voids','layer-labels']:
    mm = re.search(r'<g id="%s".*?</g>' % lid, s, re.S)
    print(lid, 'len', len(mm.group(0)) if mm else 0)