#!/usr/bin/env python3
"""CORDEX QC de una o dos frecuencias y selección de variables para reprocesar. Python 3.9+."""
import argparse
import calendar
import csv
import hashlib
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

FREQ = ('1hr', '6hr', 'day', 'mon', 'fx')
ALLOW_CONSTANT_ZERO = {
    "pr",
    "prc",
    "prsn",
    "snw",
    "snc",
    "snd",
    "snm",
    "siconca",
    "sftgif"
}
VERSION = '1.2.0'



def months(start, end):
    def index(s):
        if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', s):
            raise ValueError('Fecha requerida: YYYY-MM')
        return int(s[:4])*12 + int(s[5:])-1
    a, b = index(start), index(end)
    if a > b:
        raise ValueError('Fecha inicial posterior a la final')
    return [f'{i//12:04d}-{i%12+1:02d}' for i in range(a,b+1)]


def file_month(name):
    m = re.search(r'_(\d{6}(?:\d{2}){0,3})(?:-(\d{6}(?:\d{2}){0,3}))?\.nc$', name)
    if not m:
        return None
    a, b = m.groups()
    if b and a[:6] != b[:6]:
        return None
    if not 1 <= int(a[4:6]) <= 12:
        return None
    return a[:4]+'-'+a[4:6]


def load_config(path, freq):
    result = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not {'out_name','frequency'} <= set(reader.fieldnames or []):
            raise ValueError('CSV sin columnas out_name y frequency')
        for row in reader:
            name = (row.get('out_name') or '').strip()
            fr = (row.get('frequency') or '').strip()
            if fr not in FREQ or len(row.get(None, [])) or any(v is None for v in row.values()):
                print(f'AVISO CSV línea {reader.line_num}: revisar metadatos de {name}', file=sys.stderr)
            if fr == freq and name:
                if name in result:
                    raise ValueError(f'Variable duplicada: {name}/{freq}')
                if not re.fullmatch(r'[A-Za-z0-9_]+', name):
                    raise ValueError(f'Nombre inválido: {name}')
                result[name] = row
    if not result:
        raise ValueError('No hay variables para la frecuencia')
    return result


def inspect(task):
    path, name, freq, month, meta, limits, level, samples, budget, escalate = task
    import numpy as np
    from netCDF4 import Dataset, num2date, date2num
    issues = []
    stats = {}
    def flag(code, detail, severity='WARNING'):
        issues.append(dict(code=code, detail=str(detail), severity=severity))
    def physical(var, full):
        shape = var.shape
        if any(n == 0 for n in shape):
            flag('EMPTY', shape, 'ERROR'); return
        ti = next((i for i,d in enumerate(var.dimensions) if d in ('time','time1')), None)
        chunk = var.chunking()
        if not full and freq not in ('mon','fx') and ti is not None:
            n = shape[ti]
            # one randomly chosen record per temporal stratum; reproducible per file
            rng = np.random.default_rng(int(hashlib.sha256(str(path).encode()).hexdigest()[:16],16))
            edges = np.linspace(0,n,min(samples,n)+1,dtype=int)
            indices = [int(rng.integers(a,b)) for a,b in zip(edges[:-1],edges[1:])]
            stats['sample_indices'] = indices
        else:
            indices = None
        # bounded rectangular tiles, respecting chunk boundaries when feasible
        import itertools
        steps = list(shape)
        if isinstance(chunk,(list,tuple)):
            steps = [min(a,b) for a,b in zip(shape,chunk)]
        if indices is not None:
            steps[ti] = 1
        while np.prod(steps,dtype=np.float64)*32 > budget*1024**2:
            i = max(range(len(steps)),key=lambda i:steps[i]); steps[i] = max(1,steps[i]//2)
        ranges = [range(0,n,s) for n,s in zip(shape,steps)]
        if indices is not None: ranges[ti] = indices
        count=masked=nan=inf=outside=total=0; mean=m2=0.; lo=float('inf'); hi=-lo
        lower = limits.get('min'); upper = limits.get('max')
        for starts in itertools.product(*ranges):
            key=tuple(slice(a,min(a+s,n)) for a,s,n in zip(starts,steps,shape))
            arr=np.ma.asarray(var[key]); total+=arr.size
            masked+=int(np.ma.getmaskarray(arr).sum())
            x=np.asarray(arr.compressed(),dtype=np.float64)
            nan+=int(np.isnan(x).sum()); inf+=int(np.isinf(x).sum()); x=x[np.isfinite(x)]
            if not x.size: continue
            n=x.size; avg=float(x.mean()); delta=avg-mean
            m2+=float(np.sum((x-avg)**2))+delta**2*count*n/(count+n)
            mean+=delta*n/(count+n); count+=n
            lo=min(lo,float(x.min())); hi=max(hi,float(x.max()))
            bad=np.zeros(n,dtype=bool)
            if lower is not None: bad |= x < lower
            if upper is not None: bad |= x > upper
            outside+=int(bad.sum())
        stats.update(total=total,valid=count,masked=masked,nan=nan,inf=inf,outside=outside,
                     min=lo if count else None,max=hi if count else None,mean=mean if count else None,
                     std=(m2/count)**0.5 if count else None,coverage=total/int(np.prod(shape)),
                     missing_pct=100*(masked+nan)/total if total else None,chunking=chunk,
                     physical_mode='full' if indices is None else 'sample')
        if nan or inf: flag('NONFINITE', f'NaN={nan}, Inf={inf}', 'ERROR')
        if not count: flag('NO_VALID_VALUES','Sin datos válidos en lo analizado')
        if outside: flag('RANGE',f'{outside}/{count} fuera de [{lower}, {upper}]')
        if count and lo==hi: 
            if not (name in ALLOW_CONSTANT_ZERO and lo == 0):
                flag(
                    'CONSTANT',
                    f'Campo analizado constante: valor = {lo}'
                )
##JC            flag('CONSTANT','Campo analizado constante')
        if count:
            for k,op in [('ok_min_mean_abs',lambda a,b:a<b),('ok_max_mean_abs',lambda a,b:a>b)]:
                try: bound=float(meta.get(k) or '')
                except ValueError: continue
                if op(abs(mean),bound): flag('MEAN_RANGE',f'{k}: {abs(mean)} vs {bound}')
    try:
        with Dataset(path,'r') as nc:
            if name not in nc.variables:
                flag('VARIABLE_MISSING',name,'ERROR'); return issues,stats
            var=nc.variables[name]
            for attr in ('units',):  # Solo units (según la configuración de JC).
                expected=(meta.get(attr) or '').strip()
                if expected and ' /disk/' not in expected and '/disk/' not in expected:
                    actual=str(getattr(var,attr,''))
                    if ' '.join(actual.split()) != ' '.join(expected.split()):
                        flag('ATTRIBUTE',f'{attr}: {actual!r} != {expected!r}')
            if not getattr(var,'grid_mapping',None): flag('GRID_MAPPING','No definido')
            for attr in ('domain_id','driving_source_id','driving_experiment_id','source_id','institution_id','frequency'):
                if attr not in nc.ncattrs(): flag('GLOBAL_ATTR',attr)
            if 'frequency' in nc.ncattrs() and nc.frequency!=freq: flag('FREQUENCY',nc.frequency,'ERROR')
            tdim=next((d for d in var.dimensions if d in ('time','time1')),None)
            if freq=='fx':
                if tdim: flag('FX_TIME','Variable estática con tiempo','ERROR')
            elif not tdim or tdim not in nc.variables:
                flag('TIME_MISSING','No hay coordenada temporal reconocida','ERROR')
            else:
                t=nc.variables[tdim]; vals=np.ma.asarray(t[:]); cal=getattr(t,'calendar','standard')
                stats['calendar']=cal; stats['time_count']=int(vals.size)
                if np.ma.getmaskarray(vals).any() or not np.isfinite(vals.compressed()).all():
                    flag('TIME_INVALID','Tiempo ausente/no finito','ERROR')
                else:
                    dates=num2date(vals,t.units,calendar=cal)
                    y,m=map(int,month.split('-'))
                    days=30 if cal=='360_day' else (29 if m==2 and cal in ('all_leap','366_day') else 28 if m==2 and cal in ('noleap','365_day') else 29 if m==2 and cal=='julian' and y%4==0 else calendar.monthrange(y,m)[1])
                    expected={'1hr':days*24,'6hr':days*4,'day':days,'mon':1}[freq]
                    if len(dates)!=expected: flag('TIME_COUNT',f'{len(dates)} != {expected}','ERROR')
                    if any(d.year!=y or d.month!=m for d in dates): flag('TIME_MONTH','Fechas fuera del mes nominal; revisar convención')
                    if vals.size>1:
                        hours=date2num(dates,'hours since 1900-01-01',calendar=cal)
                        dif=np.diff(hours); step={'1hr':1,'6hr':6,'day':24}.get(freq)
                        if (dif<=0).any() or (step and not np.allclose(dif,step,atol=1e-5,rtol=0)):
                            flag('TIME_STEP','Duplicados, discontinuidad o paso incorrecto','ERROR')
                bounds=getattr(t,'bounds',None)
                if bounds and bounds not in nc.variables: flag('TIME_BOUNDS','Referencia a bounds inexistente','ERROR')
                elif not bounds and 'time: point' not in (meta.get('cell_methods') or ''): flag('TIME_BOUNDS','Sin bounds para agregado')
            stats['shape']=list(var.shape); stats['dimensions']=list(var.dimensions)
            expected_dims=(meta.get('dimensions') or '').split()
            # if expected_dims:
            #     # CORDEX CSV describes coordinates, not necessarily literal array dimensions.
            #     for coord in expected_dims:
            #         if coord in ('time','time1'): continue
            #         aliases={'longitude':('longitude','lon','rlon','x'),'latitude':('latitude','lat','rlat','y')}.get(coord,(coord,))
            #         if not any(c in nc.variables or c in var.dimensions for c in aliases):
            #             flag('COORDINATE',f'No se reconoce {coord}; revisar nombre/representación escalar')
            if not any(a in var.ncattrs() for a in ('_FillValue','missing_value')):
                flag('FILL_VALUE','Sin atributo explícito de valor ausente')
            if level >= 2:
                actual_units = str(getattr(var, 'units', '')).strip()
                expected_units = (meta.get('units') or '').strip()

                if actual_units != expected_units:
                    limits = {}
                    flag(
                        'LIMITS_SKIPPED',
                        f"NetCDF units: '{actual_units}'; "
                        f"CSV units: '{expected_units}'"
                    )
###JC 
            # if level>=2:
            #     if str(getattr(var,'units','')).strip() != (meta.get('units') or '').strip():
            #         limits = {}; flag('LIMITS_SKIPPED','Unidades distintas: no se aplican límites físicos configurados')

### JC
                # escalate on physical warnings only, not metadata differences
                before=len(issues); physical(var,level==3)
                if escalate and level==2 and stats.get('physical_mode')=='sample' and len(issues)>before:
                    stats['sample_result']=dict(stats); stats['sample_issues']=issues[before:]; del issues[before:]
                    physical(var,True); stats['escalated']=True
    except Exception as exc:
        flag('READ_ERROR',repr(exc),'ERROR')
    return issues,stats


def run_frequency(a, freq, config, expected, limits):
    results=[]; pending=[]
    def record(var,month,path,status,issues=None,stats=None):
        results.append(dict(variable=var,frequency=freq,month=month,path=str(path),status=status,issues=issues or [],stats=stats or {}))
    print(f'[{freq}] Comprobando {len(config)} variables, {len(expected)} periodos por variable', flush=True)
    for i,(name,meta) in enumerate(sorted(config.items()),1):
        print(f'[{i}/{len(config)}] {name}: explorando directorio', flush=True)
        folder=a.base/freq/name/a.version; found=defaultdict(list)
        if folder.is_dir():
            for path in sorted(folder.glob('*.nc')):
                month='fx' if freq=='fx' else file_month(path.name)
                if not path.name.startswith(name+'_') and path.name!=name+'.nc': month=None
                if month is None: record(name,None,path,'WARNING',[{'code':'FILENAME','detail':'Nombre o rango mensual no reconocido','severity':'WARNING'}]); continue
                if month in expected: found[month].append(path)
        for month in expected:
            paths=found[month]
            if not paths: record(name,month,folder,'MISSING'); continue
            if len(paths)>1: record(name,month,folder,'DUPLICATE',[{'code':'DUPLICATE','detail':[str(x) for x in paths],'severity':'ERROR'}]); continue
            path=paths[0]
            if a.level: path=path.resolve()
            st=path.stat()
            if time.time()-st.st_mtime<a.min_age: record(name,month,path,'PENDING'); continue
            if not st.st_size: record(name,month,path,'ERROR',[{'code':'ZERO_SIZE','severity':'ERROR'}]); continue
            if not a.level: record(name,month,path,'OK'); continue
            lim={}; fallback=limits.get(name,{})
            for k,c in [('min','valid_min'),('max','valid_max')]:
                value=meta.get(c) or (fallback.get(k) if fallback.get('units')==meta.get('units') else None)
                try: lim[k]=float(value)
                except (TypeError,ValueError): pass
            task=(str(path),name,freq,month,meta,lim,a.level,a.samples or {'1hr':8,'6hr':5,'day':3,'mon':1,'fx':1}[freq],a.block_mb,not a.no_escalate)
            pending.append((task,st.st_size,st.st_mtime_ns))
    def consume(outputs):
        for (task,size,mtime),(issues,stats) in zip(pending,outputs):
            path,name,_,month,*_=task
            try: st=Path(path).stat(); stable=(st.st_size,st.st_mtime_ns)==(size,mtime)
            except OSError: stable=False
            if not stable: record(name,month,path,'PENDING'); continue
            status='ERROR' if any(i['severity']=='ERROR' for i in issues) else 'WARNING' if issues else 'OK'
            record(name,month,path,status,issues,stats)
    if a.workers==1: consume(map(inspect,(x[0] for x in pending)))
    elif pending:
        with ProcessPoolExecutor(max_workers=a.workers) as pool: consume(pool.map(inspect,(x[0] for x in pending),chunksize=1))

    results.sort(key=lambda r:(r['variable'],r['month'] or '',r['path']))
    summary=dict(Counter(r['status'] for r in results))
    counts = defaultdict(Counter)
    for result in results:
        counts[result['variable']][result['status']] += 1
    for name in sorted(config):
        print(f'{name:20s} {dict(counts[name])}')
    print(f'[{freq}] Total: {summary}', flush=True)
    return dict(frequency=freq, summary=summary, results=results)


def read_reprocess_source(path):
    """Read the original CSV without changing columns, row order or metadata."""
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header:
            raise ValueError(f'CSV original vacío: {path}')
        columns = [c.strip() for c in header]
        name_col = next((columns.index(c) for c in ('out_name', 'output variable name')
                         if c in columns), None)
        if name_col is None:
            raise ValueError(f'{path}: falta out_name u output variable name')
        rows = [r for r in reader if r and len(r) > name_col]
    return header, name_col, rows


def write_reprocess_csv(path, source, results):
    """Union of variable names with final ERROR or MISSING in either frequency."""
    header, name_col, rows = source
    selected = defaultdict(lambda: defaultdict(set))
    for result in results:
        if result['status'] in {'ERROR', 'MISSING'}:
            selected[result['variable']][result['frequency']].add(result['status'])
    kept = [row for row in rows if row[name_col].strip() in selected]
    found = {row[name_col].strip() for row in kept}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(kept)
    print(f'Variables con ERROR o MISSING: {len(selected)}')
    print(f'Variables incluidas: {len(found)}; filas CSV: {len(kept)}')
    for name in sorted(selected):
        details = '; '.join(f'{freq}: {", ".join(sorted(states))}'
                            for freq, states in sorted(selected[name].items()))
        print(f'  {name}: {details}')
    missing = set(selected) - found
    if missing:
        print('AVISO: variables no encontradas en el CSV original: '
              + ', '.join(sorted(missing)), file=sys.stderr)
    print(f'CSV para reprocesar: {path}')
    return dict(path=str(path), selected_variables=sorted(selected),
                included_variables=sorted(found), missing_in_csv=sorted(missing),
                rows=len(kept))


def same_path(a, b):
    return a.resolve() == b.resolve() or (
        a.exists() and b.exists() and a.samefile(b)
    )


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', required=True, type=Path)
    p.add_argument('--frequency', '--frequencies', required=True, nargs='+',
                   choices=FREQ, help='Una frecuencia o las dos: 1hr day')
    p.add_argument('--csv', type=Path, default=Path(__file__).parent/'config/variables.csv',
                   help='CSV de metadatos QC (out_name, frequency)')
    p.add_argument('--limits', type=Path, default=Path(__file__).parent/'config/qc_limits.csv')
    p.add_argument('--start'); p.add_argument('--end'); p.add_argument('--version', default='v20240806')
    p.add_argument('--level', type=int, choices=range(4), default=2)
    p.add_argument('--workers', type=int, default=1)
    p.add_argument('--samples', type=int); p.add_argument('--block-mb', type=int, default=32)
    p.add_argument('--min-age', type=int, default=300, help='segundos desde última modificación')
    p.add_argument('--report', type=Path, default=Path('qc_report.json'))
    p.add_argument('--no-escalate', action='store_true', help='No repetir lectura completa ante anomalías')
    p.add_argument('--reprocess-csv', type=Path, nargs='?',
                   const=Path('variables_to_reprocess.csv'),
                   help='Generar CSV de variables ERROR/MISSING de 1hr y day')
    p.add_argument('--original-csv', type=Path,
                   help='CSV a filtrar; por defecto se utiliza --csv. También admite el CSV de WRF.')
    a=p.parse_args()
    try:
        frequencies = list(dict.fromkeys(a.frequency))
        if len(frequencies) > 1 and set(frequencies) != {'1hr', 'day'}:
            raise ValueError('Para una ejecución conjunta especifique --frequency 1hr day')
        if a.reprocess_csv is not None and set(frequencies) != {'1hr', 'day'}:
            raise ValueError('--reprocess-csv requiere --frequency 1hr day')
        if a.original_csv is not None and a.reprocess_csv is None:
            raise ValueError('--original-csv requiere --reprocess-csv')
        if min(a.workers, a.block_mb, a.samples if a.samples is not None else 1)<1 or a.min_age<0:
            raise ValueError('Parámetros numéricos inválidos')
        expected = {freq: ['fx'] if freq=='fx' else months(a.start or '',a.end or '')
                    for freq in frequencies}
        configs = {freq: load_config(a.csv, freq) for freq in frequencies}
        print(f'Comprobando directorio base: {a.base}', flush=True)
        if not a.base.is_dir():
            raise ValueError('Directorio base inexistente')
        original = a.original_csv or a.csv
        inputs = [a.csv, a.limits, original]
        outputs = [a.report] + (
            [a.reprocess_csv] if a.reprocess_csv is not None else [])
        for i, out in enumerate(outputs):
            if any(same_path(out, other) for other in inputs + outputs[:i]):
                raise ValueError(f'Fichero de salida coincide con otro fichero de entrada o salida: {out}')
        source = read_reprocess_source(original) if a.reprocess_csv is not None else None
        limits={}
        if a.limits.exists():
            with a.limits.open(newline='') as f:
                for r in csv.DictReader(f):
                    limits[r['variable']]=r
        if a.level:
            import netCDF4, numpy
    except (ValueError, OSError, ImportError, csv.Error, KeyError) as e:
        p.error(str(e))

    reports=[]
    try:
        a.report.parent.mkdir(parents=True,exist_ok=True)
        # Sequential frequencies; --workers controls parallel files, not frequency count.
        for freq in frequencies:
            reports.append(run_frequency(a, freq, configs[freq], expected[freq],
                                         limits))
        results = [r for report in reports for r in report['results']]
        summary = dict(Counter(r['status'] for r in results))
        report = dict(frequency=frequencies[0] if len(frequencies)==1 else '1hr+day',
                      frequencies=frequencies, level=a.level, summary=summary,
                      summary_by_frequency={r['frequency']: r['summary'] for r in reports},
                      results=results)
        # Write the report even if the following CSV export fails.
        a.report.write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False), encoding='utf-8')
        if source is not None:
            report['reprocess_csv'] = write_reprocess_csv(a.reprocess_csv, source, results)
            a.report.write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False), encoding='utf-8')
        print(f'Total: {summary}; informe: {a.report}')
        return 1 if any(summary.get(x) for x in ('ERROR','MISSING','DUPLICATE','PENDING')) else 0
    except (OSError, ValueError, csv.Error) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
