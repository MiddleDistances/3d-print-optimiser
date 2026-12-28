"""Rank only explicitly reviewed trials. Save physical results separately."""
import json,csv,sys,math
from pathlib import Path
weights={'rapid':(.60,.25,.10,.05),'functional':(.40,.20,.30,.10),'engineering':(.25,.15,.40,.20)}
def rank(folder,mode):
    w=weights[mode]; review=json.loads((folder/'review.json').read_text())
    with (folder/'results.csv').open() as f:
        rows=[r for r in csv.DictReader(f) if r['status'] in ('review','sliced')]
    good=[]
    for r in rows:
        v=review.get(r['trial'],{})
        if v.get('approved') is not True or not v.get('basis') or v.get('sha256')!=r['sha256']:continue
        s,q=float(v['structure']),float(v['finish'])
        if not (0<=s<=1 and 0<=q<=1):raise ValueError('Ratings must be 0 to 1')
        good.append((r,s,q))
    if not good:raise SystemExit('No reviewed trials matching these project hashes')
    t=min(float(r['minutes']) for r,_,_ in good);g=min(float(r['grams']) for r,_,_ in good)
    for score,trial in sorted([(sum(a*b for a,b in zip(w,(t/float(r['minutes']),g/float(r['grams']),s,q))),r['trial']) for r,s,q in good],reverse=True):
        print(trial,round(score,4))
if __name__=='__main__':rank(Path(sys.argv[1]),sys.argv[2])
