import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
import openpyxl
wb = openpyxl.load_workbook(r'd:\Codex\ChoukaiManager\dont_read_this_fold\DPGCTJ.xlsx', data_only=True)
ws = wb['Config']
for row in ws.iter_rows(min_row=2, values_only=True):
    print('|'.join(str(c) if c is not None else '' for c in row[:9]))