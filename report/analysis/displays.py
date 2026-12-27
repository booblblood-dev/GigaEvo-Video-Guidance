"""Build the manuscript's vector graphs and table rows using only Python."""
from pathlib import Path
import csv
from statistics import mean
ROOT: Path
SEEDS=(3107,5197,7901)
NAMES={'standard':'Standard search','startup':'Video before the first mutation','edit':'Editing a failed execution',
       'frame':'Video from the first frame','joint':'Revising the prompt and code'}
def put(path,text):
    (ROOT/path).write_text(text.strip()+'\n',encoding='utf-8',newline='\n')
def rows(name,arr):
    put('tables/'+name+'.tex','\n'.join(q if isinstance(q,str) else ' & '.join(map(str,q))+r' \\' for q in arr))
def n(x,y,t,k=''):
    return fr'\node[{k}] at ({x:.3f},{y:.3f}) '+'{'+str(t)+'};'
def edge(x1,y1,x2,y2,k):
    return fr'\draw[{k}] ({x1:.3f},{y1:.3f}) -- ({x2:.3f},{y2:.3f});'
def box(x1,y1,x2,y2,k):
    return fr'\path[draw=none,fill={k}] ({x1:.3f},{y1:.3f}) rectangle ({x2:.3f},{y2:.3f});'
def dot(x,y,r,k):
    return fr'\path[draw=white,fill={k},line width=.4bp] ({x:.3f},{y:.3f}) circle ({r}bp);'
def new(w,h):return [r'\begin{tikzpicture}[results]',fr'\path[use as bounding box] (0,0) rectangle ({w},{h});']
def end(art,name):put('figures/'+name+'.tex','\n'.join(art+[r'\end{tikzpicture}']))
def color(c):return 'slate' if c=='standard' else 'teal'
def plot_curve(curves,limit):
    a=new(232,137)
    fx=lambda e:26+170*(e-10)/(limit-10)
    fy=lambda p:24+1.55*p
    a.append(n(0,132,r'Best success rate on development scenes (\%)','heavy,anchor=west'))
    for i in [0,20,40,60]:
        a.extend([n(20,fy(i),i,'key,anchor=east,text=muted'),edge(26,fy(i),196,fy(i),'line width=.45bp,gridc')])
    for i in (10,30,50,70,90,limit):
        a.extend([edge(fx(i),23,fx(i),20,'muted'),n(fx(i),14,str(i),'key,text=muted')])
    a.append(n(111,3,'Simulator episodes per search','key'))
    segments={}
    for c in ('standard','startup'):
        group=[[r for r in curves if r['run']==f'kling-{c}-tool-{s}' and r['point']!='origin'] for s in SEEDS]
        budgets=sorted(set([limit]+[int(r['simulations']) for g in group for r in g if int(r['simulations'])<=limit]))
        pts=[]; changes=[]; last=None
        for b in budgets:
            p=100*mean(max(float(r['best_dev']) for r in g if int(r['simulations'])<=b) for g in group)
            if p==last and b!=limit:continue
            if last is not None:pts.append((fx(b),fy(last)))
            pts.append((fx(b),fy(p)))
            if last!=p or b==limit:changes.append((fx(b),fy(p)))
            last=p
        segments[c]=(pts,changes,last)
    for c in ('startup','standard'):
        pts,changes,p=segments[c]
        st='slate,dash pattern=on 3bp off 1.65bp' if c=='standard' else 'teal'
        a.append(fr'\draw[line width=1.5bp,{st}] '+' -- '.join(f'({x:.3f},{y:.3f})' for x,y in pts)+';')
        for x,y in changes[1:]:
            a.append(dot(x,y,2.1,'teal') if c=='startup' else box(x-1.6,y-1.6,x+1.6,y+1.6,'slate'))
        a.append(n(201,fy(p),f'{p:.1f}',f'heavy,text={color(c)},anchor=west'))
    a.extend([
        r'\draw[slate,line width=1.45bp,dash pattern=on 3bp off 1.65bp] (30,107) -- (44,107);',
        r'\path[draw=none,fill=slate] (35.3,105.3) rectangle (38.7,108.7);',
        r'\node[series,anchor=west,text=slate] at (48,107) {Standard search};',
        r'\draw[teal,line width=1.5bp] (30,95) -- (44,95);',
        r'\path[draw=white,fill=teal,line width=.4bp] (37,95) circle (2.2bp);',
        r'\node[series,anchor=west,text=teal] at (48,95) {With the module};',
    ])
    end(a,'curve')
def scene_map(blocks,ids):
    # Descending count of successful startup programs. Original randomized
    # order within each count. No column omitted or duplicated.
    a=new(484,132)
    ords=sorted(range(len(ids)), key=lambda i:-sum(blocks['startup'][i]))
    x0=68; dx=2.2
    a.append(n(0,126,'(a) Results for the six selected programs','heavy,anchor=west'))
    a.append(n(329,126,'(b) Scenes solved per group','heavy,anchor=west'))
    a.append(edge(320,2,320,131,'gridc,line width=.6bp'))
    a.extend([r'\node[anchor=east,key,text=muted] at (62,111) {Seed};',
              n(178,111,'100 shared configurations','key,text=muted'),
              r'\node[key,text=muted] at (304,111.000) {Solved};'])
    with (ROOT/'analysis'/'scene_order.csv').open('w',encoding='utf-8',newline='') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(['position','scene']+[c+'_'+str(s) for c in ['standard','startup'] for s in (5197,7901,3107)])
        for k,i in enumerate(ords):
            w.writerow([k+1,ids[i]]+[blocks[c][i][j] for c in ['standard','startup'] for j in (1,2,0)])
    for c,y0,lab in [('standard',98,r'Standard\\search'),('startup',52,r'With the\\module')]:
        a.append(fr'\draw[{color(c)},line width=1.5bp] (1,{y0-31}) -- (1,{y0+5});')
        a.append(fr'\node[anchor=west,align=left,series,text={color(c)}] at (5,{y0-13}) '+'{'+lab+'};')
        for j,idx in enumerate((1,2,0)):
            y=y0-j*13
            a.append(n(62,y,str(SEEDS[idx]),'anchor=east,key'))
            a.append(n(304,y,str(sum(v[idx] for v in blocks[c])),'heavy,text='+color(c)).replace('304.000,','304,'))
            for k,si in enumerate(ords):
                xx=x0+k*dx; fill=color(c) if blocks[c][si][idx] else 'miss'
                a.append(box(xx,y-5.3,xx+dx-.12,y+5.3,fill))
    for k in range(1,len(ids)):
        if sum(blocks['startup'][ords[k-1]])!=sum(blocks['startup'][ords[k]]):
            a.append(edge(x0+k*dx-.05,20,x0+k*dx-.05,104,'white,line width=.68bp'))
    a.extend([box(68,4,75,11,'slate'),box(76.5,4,83.5,11,'teal'),n(88,7.5,'Success','anchor=west,key'),
              box(133,4,140,11,'miss'),n(145,7.5,'Failure','anchor=west,key')])
    scale=1.04
    for rank,y in [(1,93),(2,60),(3,27)]:
        a.append(n(326.5,y,'At least '+str(rank) if rank!=3 else 'All three','anchor=west,key'))
        for c,off in [('standard',5),('startup',-5)]:
            v=sum(sum(line)>=rank for line in blocks[c])
            a.append(box(366,y+off-3.5,366+v*scale,y+off+3.5,color(c)))
            a.append(n(371+v*scale,y+off,v,'anchor=west,key,text='+color(c)))
    for k in [0,50,100]:
        x=366+scale*k
        a.extend([edge(x,11,x,9,'muted'),n(x,4,k,'key,text=muted')])
    a.append(edge(366,11,470,11,'muted,line width=.45bp'))
    a.append(n(418,111,'Number of scenes','key,text=muted'))
    end(a,'scene-map')
def render(report,search,curves,edits,blocks,ids,target):
    global ROOT
    ROOT=target
    plot_curve(curves,report['primary']['simulator_budget'])
    scene_map(blocks,ids)
    p=report['by_series']['kling']
    a,b=[p[c]['tool'] for c in ('standard','startup')]
    tx=report['transfer']
    d=lambda v: '$'+f'{v:+.2f}'+'$' if v else '0.00'
    t1=[]
    for j,key,denom in [('First edit','first_edit',30),('Best at 108','observed_at_108',30),
                     ('Selected','chosen_dev',30),('Validation','validation',30),('Held out','heldout',60)]:
        m=sum(a[key] if key in a else p['standard'][key])
        k=sum(b[key] if key in b else p['startup'][key])
        t1.append([j, f'{m}/{denom}', f'{k}/{denom}',d(100*(k-m)/denom)])
    rows('kling',t1)
    local=[]
    ref=report['by_series']['minimax']['standard']['tool']['total']
    for k,v in NAMES.items():
        r=report['by_series']['minimax'][k];g=r['tool'];n=g['total']
        local.append([v,*g['heldout'],str(n)+'/60',f'{n*100/60:.2f}',d((n-ref)*100/60) if k!='standard' else '---',
                       str(g['strict'])+'/60',r['n_clips'],r['n_displays'],format(r['wall_min_all'],'.2f')])
    rows('local',local)
    pairs=[]
    for i,s in enumerate(SEEDS):
        q=tx['original']['seed_pairs'][i]; t=tx['fresh']['seed_pairs'][i]
        pairs.append([s,q['standard'],q['startup'],t['standard'],t['startup'],d(t['startup']-t['standard'])])
    rows('pairs',pairs)
    diag=[]
    for c in ['standard','startup']:
        for s in list(SEEDS)+['total']:
            r=tx['contact'][c+'-'+str(s)]
            diag.append([('Standard search' if c=='standard' else 'With the module') if s==3107 else '',
                         str(s).capitalize(),r['n'],r['grips'],r['held_contact'],r['direct'],r['wins'],r['strict'],r['falls']])
        if c=='standard':diag.append(r'\midrule')
    rows('diagnostic',diag)
    hist=[]
    for k in [f'kling-{u}-tool-5197' for u in ['startup','standard']]:
        for e in [x for x in edits if x['run']==k]:
            ver=e['step'];x=(('With the module' if '-startup-' in k else 'Standard search') if ver=='1' else '')
            adm=e['island'].capitalize() or '---'
            hist.append([x,ver,e['parent_step'],str(round(10*float(e['rate'])))+'/10',
                         e['won_n'],e['lost_n'],e['gate'].capitalize(),adm,'Yes' if search[k]['selected_step']==ver else ''])
        if '-startup-' in k:hist.append(r'\midrule')
    rows('case',hist)
    allrows=[]
    for c in ['kling','minimax']:
        labels={'standard':'Standard search','startup':'With the module'} if c=='kling' else NAMES
        for arm,label in labels.items():
            for i,s in enumerate(SEEDS):
                cells=[label if i==0 else '',s]
                for t in ['tool','peg']:
                    k=f'{c}-{arm}-{t}-{s}';q=search[k]
                    last=next(int(r['simulations']) for r in curves if r['run']==k and r['point']=='closed')
                    cells.extend([q['selected_step'],round(10*float(q['best_dev'])),round(10*float(q['selected_dev'])),
                          round(10*float(q['validation'])),q['heldout_wins'],last])
                allrows.append(cells)
            allrows.append(r'\midrule')
        if c=='kling':
            allrows.append(r'\multicolumn{14}{@{}l}{\textit{MiniMax H3 series}}\\')
    rows('per-run',allrows[:-1])

    rr=[]
    for r in report['resources']:
        m=r['condition']
        g=r['series']
        group={'kling':'Kling 4.5, all','uninterrupted':'Kling 4.5, uninterrupted','minimax':'MiniMax H3'}[g]
        if m=='standard' and rr:rr.append(r'\midrule')
        if m!='standard':group=''
        label=NAMES[m] if g=='minimax' else ('Standard search' if m=='standard' else 'With the module')
        vals=[f"{r[q]:.2f}" if r[q] is not None else '---' for q in ['search_episodes','search_min','end_to_end_min','board_Wh']]
        rr.append([group,label,r['runs']]+vals)
    rows('resources',rr)
