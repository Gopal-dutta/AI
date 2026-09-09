import sys, os
try:
    import fitz
except Exception as e:
    print('MISSING_FITZ')
    raise

p = sys.argv[1]
doc = fitz.open(p)
print('PAGES:', len(doc))
for i in range(len(doc)):
    text = doc[i].get_text()
    print('--- PAGE', i+1, '---')
    print(text[:4000])
    print()
