"""Check completed steady incompressible OpenFOAM cases using patch flux and pressure."""
import json,math,re,hashlib
from pathlib import Path

def evaluate(case,spec):
    case=Path(case)
    log=(case/'log').read_text()
    check=(case/'check').read_text()
    times=list(re.finditer(r'(?m)^Time = (\S+)\s*$',log))
    if not ('Mesh OK.' in check and check.strip().endswith('End') and log.strip().endswith('End')
            and times and float(times[-1][1])==spec['last'] and 'FOAM FATAL' not in log):
        raise ValueError('Incomplete solve or invalid mesh')
    inlet=spec['inlet']
    outlets=spec['outlets']
    if not outlets or len(set([inlet]+outlets))!=1+len(outlets):raise ValueError('Distinct patch names required')
    def samples(key):
        seq=[float(s) for s in re.findall(r'(?m)^\s*'+re.escape(key)+r' = (\S+)',log)]
        if key not in log[times[-1].start():] or len(seq)<5 or not all(map(math.isfinite,seq)):
            raise ValueError('Missing final or insufficient samples for '+key)
        return seq[-5:]
    flux={k:samples(f'sum({k}) of phi') for k in [inlet]+outlets}
    p={k:samples(f'areaAverage({k}) of p') for k in flux}
    err=[];dp=[]
    for i in range(5):
        q=-flux[inlet][i]
        total=sum(flux[k][i] for k in outlets)
        if q<=0 or any(flux[k][i]<=0 for k in outlets):raise ValueError('Check flow direction')
        err.append(abs(total-q)/q)
        dp.append(spec['rho']*(p[inlet][i]-sum(p[k][i]*flux[k][i] for k in outlets)/total))
    if not (0<spec['rho']<1e4 and max(err)<=spec['mass_tol']<1 and max(dp)-min(dp)<=spec['span_Pa']):raise ValueError('Flow balance, density or stability check failed')
    return dict(log_sha256=hashlib.sha256(log.encode()).hexdigest(),CFM=q/.00047194745,
        outlet_fraction={k:flux[k][-1]/total for k in outlets},static_Pa=dp[-1],
        last5_span_Pa=max(dp)-min(dp),max_mass_error=max(err),settings=spec)
